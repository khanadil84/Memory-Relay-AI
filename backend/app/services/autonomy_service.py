from datetime import datetime, timezone
from uuid import uuid4
from typing import Any

from backend.app.database.mission_store import (
    initialize_database,
    list_missions,
    save_mission,
)

MAX_EVENTS = 200
MAX_TOOL_CALLS = 60

# Status that means "the engine claims to be executing this mission".
ACTIVE_STATUS = "running"

# A run only stays locked for this long after its last recorded progress when
# no engine task in this process holds its execution lease.
STALE_RUN_AFTER_SECONDS = 120

# Terminal statuses never hold the active-mission lock.
TERMINAL_STATUSES = {
    "awaiting_approval",
    "completed",
    "handed_off",
    "recovery_required",
    "verification_failed",
}

CANONICAL_PLAN = [
    "Retrieve relevant shared memory",
    "Analyze task and create execution plan",
    "Execute task steps",
    "Verify execution results",
    "Reflect on outcomes and record learning",
    "Prepare continuation handoff",
]

STEP_STATUSES = {"pending", "running", "completed", "failed", "blocked"}

RUN_STATUSES = {
    "planned",
    "running",
    "awaiting_approval",
    "completed",
    "recovery_required",
    "verification_required",
    "verification_failed",
    "handed_off",
}

MANUAL_STEP_BLOCKED = {
    "running": "Mission is executing; manual step updates are disabled.",
    "awaiting_approval": "Run requires approval before step execution.",
    "completed": "Run is completed; mission records are locked.",
}


def _now_dt() -> datetime:
    return datetime.now(timezone.utc)


def _now() -> str:
    return _now_dt().isoformat()


def _parse_timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _age_seconds(run: dict[str, Any]) -> float | None:
    """Seconds since the run last made progress, or None if unknown."""
    for key in ("last_progress_at", "started_at", "created_at"):
        stamp = _parse_timestamp(run.get(key))
        if stamp is not None:
            return (_now_dt() - stamp).total_seconds()
    return None


class AutonomyService:
    """Track autonomy lifecycle with SQLite persistence and safety gates."""

    def __init__(self) -> None:
        initialize_database()
        self.runs: dict[str, dict[str, Any]] = {}
        # Run ids whose execution is owned by an engine task in *this* process.
        # A persisted `running` row outside this set has no live executor and
        # therefore cannot make progress on its own.
        self.active_runs: set[str] = set()

        for mission in list_missions():
            run_id = mission.get("run_id")
            if run_id:
                self.runs[run_id] = mission

    def _persist(self, run: dict[str, Any]) -> None:
        run["last_progress_at"] = _now()
        plan = run.get("plan") or []
        total = len(plan)
        completed = sum(1 for item in plan if item["status"] == "completed")
        current = next(
            (item["step_id"] for item in plan if item["status"] != "completed"),
            None,
        )
        run["progress"] = {
            "phase": run.get("phase") or run["status"],
            "current_step": current,
            "completed_steps": completed,
            "total_steps": total,
            "percent": int(completed * 100 / total) if total else 0,
            "updated_at": _now(),
        }

        save_mission({
            "id": run["run_id"],
            "task": run["task"],
            "status": run["status"],
            "plan_json": "",
            "created_at": run["created_at"],
            **run,
        })

    def create_run(
        self,
        task: str,
        agent: str = "Memory Relay Orchestrator",
        steps: list[str] | None = None,
        requires_approval: bool = False,
        next_agent: str | None = None,
    ) -> dict[str, Any]:
        run_id = str(uuid4())

        plan = steps or CANONICAL_PLAN

        run = {
            "run_id": run_id,
            "task": task,
            "agent": agent,
            "status": "planned",
            "autonomy_target": "level_5",
            "created_at": _now(),
            "plan": [
                {
                    "step_id": index + 1,
                    "description": description,
                    "status": "pending",
                }
                for index, description in enumerate(plan)
            ],
            "requires_approval": requires_approval,
            "approval": "pending" if requires_approval else "not_required",
            "next_agent": next_agent or "Next Relay Agent",
            "reflection": None,
            "handoff": None,
            "verification": None,
            "task_plan": None,
            "memory_context": None,
            "phase": "planned",
            "events": [],
            "event_seq": 0,
            "tool_calls": [],
        }

        self.runs[run_id] = run
        self._persist(run)
        return run

    def list_runs(self) -> list[dict[str, Any]]:
        return list(self.runs.values())

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        return self.runs.get(run_id)

    # ------------------------------------------------------------------
    # Active-run lock: leases, staleness and safe recovery
    # ------------------------------------------------------------------

    def release_execution(self, run_id: str) -> None:
        """Drop the in-process execution lease held by a mission."""
        self.active_runs.discard(run_id)

    def holds_execution(self, run_id: str) -> bool:
        return run_id in self.active_runs

    @staticmethod
    def stale_after_seconds() -> int:
        return STALE_RUN_AFTER_SECONDS

    def _is_stale(self, run: dict[str, Any]) -> bool:
        if run.get("status") != ACTIVE_STATUS:
            return False
        if run.get("run_id") in self.active_runs:
            return False
        age = _age_seconds(run)
        if age is None:
            return True
        return age > STALE_RUN_AFTER_SECONDS

    def is_stale(self, run_id: str) -> bool:
        run = self.runs.get(run_id)
        return run is not None and self._is_stale(run)

    def _stale_reason(self, run: dict[str, Any]) -> str:
        age = _age_seconds(run)
        if age is None:
            return (
                "No execution timestamp was recorded for this run, so no "
                "executor can be attached to it."
            )
        return (
            f"No engine task holds this run and it has not progressed for "
            f"{int(age)}s (stale after {STALE_RUN_AFTER_SECONDS}s)."
        )

    def describe_run(self, run: dict[str, Any]) -> dict[str, Any]:
        """API view of a run plus live lock metadata."""
        described = dict(run)
        stale = self._is_stale(run)
        described["stale"] = stale
        described["stale_after_seconds"] = STALE_RUN_AFTER_SECONDS
        described["stale_reason"] = self._stale_reason(run) if stale else None
        described["executing"] = (
            run.get("status") == ACTIVE_STATUS and not stale
        )
        return described

    def describe_runs(self) -> list[dict[str, Any]]:
        return [self.describe_run(run) for run in self.runs.values()]

    def blocking_run_ids(self) -> list[str]:
        """Runs that legitimately hold the single-active-mission lock."""
        return [
            run_id
            for run_id, run in self.runs.items()
            if run.get("status") == ACTIVE_STATUS and not self._is_stale(run)
        ]

    def recover_run(self, run_id: str) -> dict[str, Any] | None:
        """Release a confirmed-stale run without faking a Completed state.

        The SQLite record, plan, events and approval field are preserved; the
        run is moved to `recovery_required` so the operator can see exactly
        what happened and approval stays enforced.
        """
        run = self.runs.get(run_id)
        if run is None:
            return None

        if run.get("status") != ACTIVE_STATUS:
            raise ValueError("Only a running mission can be recovered.")

        if self.holds_execution(run_id):
            raise ValueError(
                "Mission is executing in this process; recovery is not allowed."
            )

        if not self._is_stale(run):
            raise ValueError(
                "Mission is still making progress; recovery is only allowed "
                "for confirmed stale runs."
            )

        reason = self._stale_reason(run)
        self.release_execution(run_id)
        run["status"] = "recovery_required"
        run["phase"] = "recovery_required"
        run["finished_at"] = _now()
        run["recovered_at"] = _now()
        run["recovery_reason"] = reason
        self._persist(run)
        self.log_event(
            run_id,
            f"Stale mission released by operator recovery. {reason} "
            "The mission was not completed; it needs operator attention.",
            level="warning",
        )
        return run

    # ------------------------------------------------------------------
    # Manual (legacy) lifecycle API
    # ------------------------------------------------------------------

    def update_step(
        self,
        run_id: str,
        step_id: int,
        status: str,
    ) -> dict[str, Any] | None:
        run = self.runs.get(run_id)
        if not run:
            return None

        if run.get("approval") == "approved":
            raise ValueError("Run is approved; mission records are locked.")

        blocked = MANUAL_STEP_BLOCKED.get(run["status"])
        if blocked:
            raise ValueError(blocked)

        if status not in STEP_STATUSES:
            raise ValueError("Invalid step status.")

        step = next(
            (item for item in run["plan"] if item["step_id"] == step_id),
            None,
        )
        if not step:
            raise ValueError("Step not found.")

        step["status"] = status

        if status == "failed":
            run["status"] = "recovery_required"
        elif all(item["status"] == "completed" for item in run["plan"]):
            run["status"] = "verification_required"

        self._persist(run)
        return run

    def approve_run(self, run_id: str) -> dict[str, Any] | None:
        run = self.runs.get(run_id)
        if not run:
            return None

        if run["status"] != "awaiting_approval":
            raise ValueError("Run is not awaiting approval.")

        if not all(item["status"] == "completed" for item in run["plan"]):
            raise ValueError(
                "Run cannot be approved before every mission step completes."
            )

        # Critical verification is a hard prerequisite for approval. Runs that
        # were executed by the engine always carry a verification record.
        if run.get("task_plan") is not None and not (
            run.get("verification") or {}
        ).get("verified"):
            raise ValueError(
                "Run cannot be approved before critical verification passes."
            )

        run["approval"] = "approved"
        run["status"] = "completed"
        run["approved_at"] = _now()
        self._persist(run)
        self.log_event(
            run_id,
            "Operator approved the mission. Mission is now completed.",
            level="success",
        )
        return run

    def reflect(
        self,
        run_id: str,
        reflection: str,
        verified: bool,
    ) -> dict[str, Any] | None:
        run = self.runs.get(run_id)
        if not run:
            return None

        if run.get("approval") == "approved":
            raise ValueError("Run is approved; mission records are locked.")

        if run["status"] in {"awaiting_approval", "running"}:
            raise ValueError("Run requires approval before reflection.")

        if not all(item["status"] == "completed" for item in run["plan"]):
            raise ValueError(
                "All plan steps must be completed before reflection."
            )

        run["reflection"] = {
            "summary": reflection,
            "verified": verified,
            "recorded_at": _now(),
        }
        run["status"] = "completed" if verified else "verification_failed"

        self._persist(run)
        return run

    def create_handoff(
        self,
        run_id: str,
        next_agent: str,
        context: str,
    ) -> dict[str, Any] | None:
        run = self.runs.get(run_id)
        if not run:
            return None

        if run.get("approval") == "approved":
            raise ValueError("Run is approved; mission records are locked.")

        allowed_states = {"verification_required", "completed"}
        if run["status"] not in allowed_states:
            raise ValueError(
                "Handoff requires a verified or verification-required mission."
            )

        run["handoff"] = {
            "next_agent": next_agent,
            "context": context,
            "created_at": _now(),
        }
        run["status"] = "handed_off"

        self._persist(run)
        return run

    # ------------------------------------------------------------------
    # Autonomous execution API (used by MissionEngine only)
    # ------------------------------------------------------------------

    def begin_execution(self, run_id: str) -> dict[str, Any] | None:
        run = self.runs.get(run_id)
        if not run:
            return None

        if run["status"] != "planned":
            raise ValueError(
                f"Mission cannot start from status '{run['status']}'."
            )

        descriptions = [item["description"] for item in run["plan"]]
        if descriptions != CANONICAL_PLAN:
            raise ValueError(
                "Autonomous execution requires the standard mission plan. "
                "Create the mission with POST /api/missions/run."
            )

        run["status"] = "running"
        run["requires_approval"] = True
        run["approval"] = "pending"
        run["phase"] = "starting"
        run["started_at"] = _now()
        run["finished_at"] = None
        run.setdefault("events", [])
        run.setdefault("event_seq", 0)
        # Claim the in-process execution lease before anything can observe the
        # run as `running`, so it is never mistaken for a stale run.
        self.active_runs.add(run_id)

        self.log_event(
            run_id,
            "Mission execution started. Final human approval will be required.",
        )
        return run

    def mark_step(
        self,
        run_id: str,
        step_id: int,
        status: str,
    ) -> dict[str, Any] | None:
        """Engine-only step transition. Bypasses manual lifecycle guards."""
        run = self.runs.get(run_id)
        if not run:
            return None

        if status not in STEP_STATUSES:
            raise ValueError("Invalid step status.")

        step = next(
            (item for item in run["plan"] if item["step_id"] == step_id),
            None,
        )
        if not step:
            raise ValueError("Step not found.")

        step["status"] = status
        self._persist(run)
        return run

    def set_status(self, run_id: str, status: str) -> dict[str, Any] | None:
        run = self.runs.get(run_id)
        if not run:
            return None

        if status not in RUN_STATUSES:
            raise ValueError("Invalid mission status.")

        run["status"] = status
        self._persist(run)
        return run

    def set_field(
        self,
        run_id: str,
        key: str,
        value: Any,
    ) -> dict[str, Any] | None:
        run = self.runs.get(run_id)
        if not run:
            return None

        run[key] = value
        self._persist(run)
        return run

    def log_event(
        self,
        run_id: str,
        message: str,
        level: str = "info",
        step_id: int | None = None,
    ) -> dict[str, Any] | None:
        run = self.runs.get(run_id)
        if not run:
            return None

        sequence = int(run.get("event_seq", 0)) + 1
        run["event_seq"] = sequence

        events = list(run.get("events") or [])
        events.append({
            "seq": sequence,
            "at": _now(),
            "level": level,
            "step_id": step_id,
            "message": message,
        })
        run["events"] = events[-MAX_EVENTS:]

        self._persist(run)
        return run

    def record_tool_call(
        self,
        run_id: str,
        record: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Persist one real tool execution as verifiable evidence.

        Every record carries the tool name, a redacted input summary, the
        execution status, the actual output (or the real error) and a
        timestamp. Nothing is recorded unless the integration actually ran.
        """
        run = self.runs.get(run_id)
        if run is None:
            return None

        calls = list(run.get("tool_calls") or [])
        entry = dict(record)
        entry["seq"] = len(calls) + 1
        entry["at"] = _now()
        entry.setdefault("task_id", None)
        entry.setdefault("error", None)
        if entry.get("status") not in {"ok", "failed"}:
            raise ValueError("Invalid tool call status.")

        calls.append(entry)
        run["tool_calls"] = calls[-MAX_TOOL_CALLS:]
        self._persist(run)
        return run

    def update_task_step(
        self,
        run_id: str,
        task_id: int,
        status: str | None = None,
        result: Any = None,
        error: str | None = None,
    ) -> dict[str, Any] | None:
        run = self.runs.get(run_id)
        if not run:
            return None

        task_plan = run.get("task_plan") or []
        step = next(
            (item for item in task_plan if item.get("task_id") == task_id),
            None,
        )
        if not step:
            raise ValueError("Task step not found.")

        if status is not None:
            if status not in STEP_STATUSES:
                raise ValueError("Invalid task step status.")
            step["status"] = status
        if result is not None:
            step["result"] = result
        if error is not None:
            step["error"] = error

        run["task_plan"] = task_plan
        self._persist(run)
        return run
