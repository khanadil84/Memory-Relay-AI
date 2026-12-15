import asyncio
import time
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.database import mission_store
from backend.app.main import app, autonomy as runtime_autonomy, geniffy, ollama
from backend.app.services.autonomy_service import AutonomyService
from backend.app.services.mission_engine import (
    MissionConflictError,
    MissionEngine,
    geniffy_canonical,
)
from backend.app.services.ollama_service import MissionPlan, PlanStep

TERMINAL = {
    "awaiting_approval",
    "completed",
    "recovery_required",
    "verification_failed",
    "handed_off",
}


class FakeGeniffy:
    """Geniffy MCP stand-in using the live response shapes.

    ``search`` -> ``{"results": [...]}``
    ``remember`` -> ``{"source": {"id", "title", "status"}, "message"}`
    ``fetch`` -> ``{"id", "title", "text", "url", "metadata"}`
    """

    def __init__(self, fail: bool = False, fail_search_after: int | None = None):
        self.fail = fail
        self.fail_search_after = fail_search_after
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.written: list[str] = []
        self.notes: dict[str, str] = {}
        self.titles: dict[str, str] = {}
        self.searches = 0
        self.seq = 0

    async def call_tool(self, name: str, arguments: dict[str, Any]):
        if self.fail:
            raise RuntimeError("Geniffy unavailable.")

        if name == "search":
            self.searches += 1
            if (
                self.fail_search_after is not None
                and self.searches > self.fail_search_after
            ):
                raise RuntimeError("Geniffy went offline.")
            self.calls.append((name, dict(arguments)))
            results: list[dict[str, Any]] = [{
                "id": "memory:10272",
                "title": "prior mission memory",
                "url": "https://geniffy.com/app/memories?focus=10272",
                "text": "prior mission memory",
                "about": "prior",
                "kind": "detail",
                "status": "current",
                "source": {
                    "id": "source:prior",
                    "kind": "note",
                    "title": "prior",
                    "url": None,
                },
            }]
            for sid, text in self.notes.items():
                results.append({
                    "id": sid,
                    "title": self.titles[sid],
                    "url": "https://geniffy.com/app/sources",
                    "text": text,
                    "about": None,
                    "kind": None,
                    "status": "saved",
                    "source": {
                        "id": sid,
                        "kind": "note",
                        "title": self.titles[sid],
                        "url": None,
                    },
                })
            return {"results": results}

        if name == "remember":
            text = arguments.get("text", "")
            self.written.append(text)
            self.seq += 1
            sid = f"source:fake{self.seq:04d}"
            self.notes[sid] = geniffy_canonical(text)
            self.titles[sid] = arguments.get("title") or f"note {self.seq}"
            self.calls.append((name, dict(arguments)))
            return {
                "source": {
                    "id": sid,
                    "title": self.titles[sid],
                    "status": "reading",
                },
                "message": (
                    "Saved. Geniffy is reading it now, and its facts can be "
                    "found as soon as they are learned."
                ),
            }

        if name == "fetch":
            sid = str(arguments.get("id") or "")
            if sid not in self.notes:
                raise RuntimeError(f"Geniffy source not found: {sid}")
            self.calls.append((name, dict(arguments)))
            body = self.notes[sid]
            return {
                "id": sid,
                "title": self.titles[sid],
                "text": (
                    f'A note added to Geniffy, "{self.titles[sid]}": '
                    f"0 memories learned from it.\n\nWhat it said:\n\n{body}"
                ),
                "url": "https://geniffy.com/app/sources",
                "metadata": {
                    "kind": "note",
                    "status": "learned",
                    "facts": 0,
                    "added_at": "2026-12-14T00:00:00+00:00",
                    "added_by": "mcp",
                    "file_name": None,
                    "error": None,
                    "chars": len(body),
                    "offset": 0,
                    "next": None,
                },
            }

        raise RuntimeError(f"Unsupported Geniffy tool '{name}'.")


class FakeOllama:
    def __init__(
        self,
        steps: list[PlanStep] | None = None,
        plan_error: str | None = None,
        complete_error: str | None = None,
    ):
        self.steps = steps
        self.plan_error = plan_error
        self.complete_error = complete_error
        self.complete_calls: list[str] = []
        self.plan_calls: list[str] = []

    async def create_plan(self, task: str, requirements: list[str] | None = None):
        if self.plan_error:
            raise RuntimeError(self.plan_error)
        self.plan_calls.append(task)
        steps = self.steps or [
            PlanStep(
                id="step_1",
                agent="Analyst",
                action="Analyse the mission context",
                tool="ai_reason",
            ),
            PlanStep(
                id="step_2",
                agent="Librarian",
                action="Record mission summary",
                tool="memory_remember",
            ),
        ]
        return MissionPlan(mission="Demo mission", steps=steps)

    async def complete(
        self,
        action: str,
        context: str | None = None,
        num_predict: int = 512,
    ) -> str:
        if self.complete_error:
            raise RuntimeError(self.complete_error)
        self.complete_calls.append(action)
        return f"Verified output for: {action}"


def build_engine(tmp_path, monkeypatch, geniffy_service=None, ollama_service=None):
    monkeypatch.setattr(mission_store, "DB_PATH", tmp_path / "missions.db")
    service = AutonomyService()
    engine = MissionEngine(
        autonomy=service,
        geniffy=geniffy_service or FakeGeniffy(),
        ollama=ollama_service or FakeOllama(),
    )
    return service, engine


def start_and_run(service, engine, task: str = "Demo mission", **kwargs):
    run = service.create_run(task=task, requires_approval=True, **kwargs)
    service.begin_execution(run["run_id"])
    asyncio.run(engine.execute(run["run_id"]))
    return service.get_run(run["run_id"])


# ---------------------------------------------------------------------------
# Autonomous execution
# ---------------------------------------------------------------------------


def test_autonomous_execution_reaches_awaiting_approval(tmp_path, monkeypatch):
    service, engine = build_engine(tmp_path, monkeypatch)
    run = start_and_run(service, engine, task="Summarise relay notes")

    assert run["status"] == "awaiting_approval"
    assert run["approval"] == "pending"
    assert run["requires_approval"] is True
    assert [step["status"] for step in run["plan"]] == ["completed"] * 6
    assert run["progress"]["percent"] == 100

    assert run["memory_context"] is not None
    # The executor hardened the planner output with real memory tools:
    # a memory read for the mission plus a persistence round trip.
    assert len(run["task_plan"]) == 4
    assert run["task_plan"][0]["tool"] == "memory_search"
    assert run["task_plan"][-1]["tool"] == "memory_round_trip"
    assert all(step["status"] == "completed" for step in run["task_plan"])
    assert all(step["result"]["output"] for step in run["task_plan"])

    trip = run["task_plan"][-1]["result"]["round_trip"]
    assert trip["save_ok"] is True
    assert trip["retrieve_ok"] is True
    assert trip["token_found"] is True
    assert trip["content_match"] is True
    assert trip["match"] is True
    assert trip["query"] == "Summarise relay notes"

    assert run["verification"]["verified"] is True
    verified = {
        check["name"]
        for check in run["verification"]["checks"]
        if check["severity"] == "critical" and check["passed"]
    }
    assert "memory_round_trip_verified" in verified
    assert "memory_store_reachable" in verified
    assert run["reflection"]["verified"] is True
    assert "Summarise relay notes" in run["reflection"]["summary"]
    assert run["handoff"]["next_agent"] == "Next Relay Agent"
    assert "MEMORY RELAY HANDOFF" in run["handoff"]["context"]

    assert run["events"], "mission must emit live progress events"
    assert run["event_seq"] == len(run["events"])
    assert any(event["level"] == "success" for event in run["events"])


def test_memory_retrieval_failure_marks_step_failed(tmp_path, monkeypatch):
    service, engine = build_engine(
        tmp_path,
        monkeypatch,
        geniffy_service=FakeGeniffy(fail=True),
    )
    run = start_and_run(service, engine)

    assert run["status"] == "recovery_required"
    assert run["plan"][0]["status"] == "failed"
    assert all(step["status"] == "pending" for step in run["plan"][1:])
    assert run["reflection"] is None
    assert run["handoff"] is None
    assert run["verification"] is None
    assert run["approval"] == "pending"
    assert any(
        event["level"] == "error" and event["step_id"] == 1
        for event in run["events"]
    )


def test_planner_failure_marks_step_failed(tmp_path, monkeypatch):
    service, engine = build_engine(
        tmp_path,
        monkeypatch,
        ollama_service=FakeOllama(plan_error="Ollama is not running."),
    )
    run = start_and_run(service, engine)

    assert run["status"] == "recovery_required"
    assert run["plan"][0]["status"] == "completed"
    assert run["plan"][1]["status"] == "failed"
    assert all(step["status"] == "pending" for step in run["plan"][2:])
    assert run["task_plan"] is None


def test_task_step_failure_marks_step_failed(tmp_path, monkeypatch):
    service, engine = build_engine(
        tmp_path,
        monkeypatch,
        ollama_service=FakeOllama(complete_error="Ollama response timed out."),
    )
    run = start_and_run(service, engine)

    assert run["status"] == "recovery_required"
    assert run["plan"][2]["status"] == "failed"
    assert run["plan"][3]["status"] == "pending"
    assert run["task_plan"][0]["status"] == "failed"
    assert "timed out" in run["task_plan"][0]["error"]
    assert run["task_plan"][1]["status"] == "pending"
    assert run["reflection"] is None


def test_external_action_is_reported_as_unsupported(tmp_path, monkeypatch):
    steps = [
        PlanStep(
            id="deploy",
            agent="Ops",
            action="Deploy the application to the production server",
            tool="ai_reason",
        )
    ]
    service, engine = build_engine(
        tmp_path,
        monkeypatch,
        ollama_service=FakeOllama(steps=steps),
    )
    run = start_and_run(service, engine)

    assert run["status"] == "recovery_required"
    assert run["plan"][2]["status"] == "failed"
    assert run["task_plan"][0]["status"] == "failed"
    assert "not integrated" in run["task_plan"][0]["error"]
    assert run["task_plan"][0]["result"] is None


def test_unknown_tool_is_reported_as_unsupported(tmp_path, monkeypatch):
    steps = [
        PlanStep(
            id="browse",
            agent="Browser",
            action="Open the dashboard",
            tool="browser_automation",
        )
    ]
    service, engine = build_engine(
        tmp_path,
        monkeypatch,
        ollama_service=FakeOllama(steps=steps),
    )
    run = start_and_run(service, engine)

    assert run["status"] == "recovery_required"
    assert run["task_plan"][0]["status"] == "failed"
    assert "browser_automation" in run["task_plan"][0]["error"]


def test_memory_search_task_step_uses_geniffy(tmp_path, monkeypatch):
    steps = [
        PlanStep(
            id="recall",
            agent="Librarian",
            action="recall previous relay decisions",
            tool="memory_search",
        )
    ]
    fake_geniffy = FakeGeniffy()
    service, engine = build_engine(
        tmp_path,
        monkeypatch,
        geniffy_service=fake_geniffy,
        ollama_service=FakeOllama(steps=steps),
    )
    run = start_and_run(service, engine)

    assert run["status"] == "awaiting_approval"
    assert run["task_plan"][0]["status"] == "completed"
    searched = [args for name, args in fake_geniffy.calls if name == "search"]
    assert any(
        args["query"] == "recall previous relay decisions" for args in searched
    )


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------


def test_verification_requires_real_evidence(tmp_path, monkeypatch):
    service, engine = build_engine(tmp_path, monkeypatch)
    run = service.create_run(task="Evidence check", requires_approval=True)
    run_id = run["run_id"]
    service.begin_execution(run_id)

    service.set_field(run_id, "task_plan", [{
        "task_id": 1,
        "id": "step_1",
        "agent": "Analyst",
        "action": "Analyse",
        "tool": "ai_reason",
        "status": "completed",
        "result": None,
        "error": None,
    }])
    for step_id in (1, 2, 3):
        service.mark_step(run_id, step_id, "completed")

    with pytest.raises(RuntimeError, match="Verification failed"):
        asyncio.run(engine._phase_verify(run_id))

    verification = service.get_run(run_id)["verification"]
    assert verification["verified"] is False
    failed = {
        check["name"]
        for check in verification["checks"]
        if check["severity"] == "critical" and not check["passed"]
    }
    assert "all_task_steps_have_evidence" in failed


def test_verification_failure_ends_mission_as_verification_failed(
    tmp_path, monkeypatch
):
    # Search sequence for the hardened plan: memory phase (1), round-trip
    # pre-search (2), round-trip read-back (3), verification probe (4).
    # Failing after 3 keeps execution green and breaks the verification probe.
    service, engine = build_engine(
        tmp_path,
        monkeypatch,
        geniffy_service=FakeGeniffy(fail_search_after=3),
    )
    run = start_and_run(service, engine)

    assert run["status"] == "verification_failed"
    assert run["plan"][3]["status"] == "failed"
    assert run["plan"][4]["status"] == "pending"
    assert run["reflection"] is None
    assert run["handoff"] is None
    assert run["verification"]["verified"] is False
    failed = {
        check["name"]
        for check in run["verification"]["checks"]
        if check["severity"] == "critical" and not check["passed"]
    }
    assert "memory_store_reachable" in failed


def test_verification_reports_advisory_round_trip(tmp_path, monkeypatch):
    class RoundTripOllama(FakeOllama):
        async def create_plan(self, task, requirements=None):
            steps = [
                PlanStep(
                    id="remember",
                    agent="Librarian",
                    action="record the relay checkpoint marker XYZ",
                    tool="memory_remember",
                )
            ]
            return MissionPlan(mission="Round trip", steps=steps)

    service, engine = build_engine(
        tmp_path,
        monkeypatch,
        ollama_service=RoundTripOllama(),
    )
    run = start_and_run(service, engine)

    assert run["status"] == "awaiting_approval"
    advisory = next(
        check
        for check in run["verification"]["checks"]
        if check["name"] == "memory_round_trip_match"
    )
    assert advisory["severity"] == "advisory"
    assert advisory["passed"] is True
    assert "found again" in advisory["detail"]


# ---------------------------------------------------------------------------
# Reflection and handoff
# ---------------------------------------------------------------------------


def test_reflection_is_persisted_to_geniffy(tmp_path, monkeypatch):
    fake_geniffy = FakeGeniffy()
    service, engine = build_engine(
        tmp_path,
        monkeypatch,
        geniffy_service=fake_geniffy,
    )
    run = start_and_run(service, engine, task="Record learning")

    reflections = [
        args
        for name, args in fake_geniffy.calls
        if name == "remember" and args.get("title") == "Memory Relay reflection"
    ]
    assert len(reflections) == 1
    assert "Record learning" in reflections[0]["text"]
    assert run["reflection"]["verified"] is True
    assert run["reflection"]["memory_ref"]["source"]["id"].startswith("source:")


def test_handoff_is_persisted_to_geniffy(tmp_path, monkeypatch):
    fake_geniffy = FakeGeniffy()
    service, engine = build_engine(
        tmp_path,
        monkeypatch,
        geniffy_service=fake_geniffy,
    )
    run = start_and_run(
        service,
        engine,
        task="Prepare handoff",
        next_agent="Frontend Agent",
    )

    handoffs = [
        args
        for name, args in fake_geniffy.calls
        if name == "remember" and args.get("title") == "Memory Relay handoff"
    ]
    assert len(handoffs) == 1
    assert "Frontend Agent" in run["handoff"]["next_agent"]
    assert run["handoff"]["next_agent"] == "Frontend Agent"
    assert "MEMORY RELAY HANDOFF" in handoffs[0]["text"]
    assert run["status"] == "awaiting_approval"


# ---------------------------------------------------------------------------
# Lifecycle enforcement
# ---------------------------------------------------------------------------


def test_engine_rejects_custom_step_plan(tmp_path, monkeypatch):
    service, engine = build_engine(tmp_path, monkeypatch)
    run = service.create_run(task="Custom plan", steps=["Step A", "Step B"])

    with pytest.raises(ValueError, match="standard mission plan"):
        service.begin_execution(run["run_id"])

    async def scenario():
        with pytest.raises(ValueError, match="standard mission plan"):
            engine.start(run["run_id"])

    asyncio.run(scenario())
    assert service.get_run(run["run_id"])["status"] == "planned"


def test_engine_rejects_second_start(tmp_path, monkeypatch):
    service, engine = build_engine(tmp_path, monkeypatch)
    run = service.create_run(task="Already running")
    service.set_status(run["run_id"], "running")

    with pytest.raises(MissionConflictError):
        engine.start(run["run_id"])


def test_engine_rejects_finished_mission(tmp_path, monkeypatch):
    service, engine = build_engine(tmp_path, monkeypatch)
    run = service.create_run(task="Finished mission")
    service.set_status(run["run_id"], "awaiting_approval")

    with pytest.raises(ValueError, match="cannot start"):
        engine.start(run["run_id"])


def test_approval_is_final_gate(tmp_path, monkeypatch):
    service, engine = build_engine(tmp_path, monkeypatch)
    run = start_and_run(service, engine)

    service.mark_step(run["run_id"], 6, "pending")
    with pytest.raises(ValueError, match="cannot be approved"):
        service.approve_run(run["run_id"])

    service.mark_step(run["run_id"], 6, "completed")
    approved = service.approve_run(run["run_id"])

    assert approved["status"] == "completed"
    assert approved["approval"] == "approved"
    assert approved["approved_at"]

    with pytest.raises(ValueError, match="approved"):
        service.update_step(run["run_id"], 1, "pending")
    with pytest.raises(ValueError, match="approved"):
        service.reflect(run["run_id"], "overwrite", True)


def test_approval_rejected_before_execution(tmp_path, monkeypatch):
    service, engine = build_engine(tmp_path, monkeypatch)
    run = service.create_run(task="Not executed", requires_approval=True)

    with pytest.raises(ValueError, match="not awaiting approval"):
        service.approve_run(run["run_id"])

    assert service.get_run(run["run_id"])["status"] == "planned"
    assert service.get_run(run["run_id"])["approval"] == "pending"


# ---------------------------------------------------------------------------
# HTTP API: one-button run + live progress
# ---------------------------------------------------------------------------


def install_service_stubs(monkeypatch, geniffy_service=None, ollama_service=None):
    fake_geniffy = geniffy_service or FakeGeniffy()
    fake_ollama = ollama_service or FakeOllama()

    async def call_tool(name, arguments):
        return await fake_geniffy.call_tool(name, arguments)

    async def create_plan(task, requirements=None):
        return await fake_ollama.create_plan(task, requirements)

    async def complete(action, context=None, num_predict=512):
        return await fake_ollama.complete(action, context, num_predict)

    monkeypatch.setattr(geniffy, "call_tool", call_tool)
    monkeypatch.setattr(ollama, "create_plan", create_plan)
    monkeypatch.setattr(ollama, "complete", complete)
    return fake_geniffy, fake_ollama


def wait_for_status(client, run_id, statuses=TERMINAL, timeout=20.0):
    deadline = time.time() + timeout
    payload = None
    while time.time() < deadline:
        response = client.get(f"/api/autonomy/runs/{run_id}")
        assert response.status_code == 200
        payload = response.json()
        if payload["status"] in statuses:
            return payload
        time.sleep(0.05)
    raise AssertionError(
        f"mission {run_id} never reached {statuses}; last status="
        f"{payload and payload['status']}"
    )


def test_one_button_run_mission_reaches_awaiting_approval(monkeypatch):
    fake_geniffy, _ = install_service_stubs(monkeypatch)

    with TestClient(app) as client:
        response = client.post(
            "/api/missions/run",
            json={
                "task": "Summarise the relay backlog",
                "next_agent": "Frontend Agent",
            },
        )
        assert response.status_code == 200
        created = response.json()
        assert created["status"] == "running"
        assert created["requires_approval"] is True

        run = wait_for_status(client, created["run_id"])

    assert run["status"] == "awaiting_approval"
    assert [step["status"] for step in run["plan"]] == ["completed"] * 6
    assert run["verification"]["verified"] is True
    assert run["reflection"]["verified"] is True
    assert run["handoff"]["next_agent"] == "Frontend Agent"
    assert run["task_plan"] and all(
        step["status"] == "completed" for step in run["task_plan"]
    )
    assert run["progress"]["percent"] == 100

    reflections = [
        args
        for name, args in fake_geniffy.calls
        if name == "remember" and args.get("title") == "Memory Relay reflection"
    ]
    assert reflections


def test_approve_completes_autonomous_mission(monkeypatch):
    install_service_stubs(monkeypatch)

    with TestClient(app) as client:
        created = client.post(
            "/api/missions/run",
            json={"task": "Approve autonomous mission"},
        ).json()
        run = wait_for_status(client, created["run_id"])
        assert run["status"] == "awaiting_approval"

        approved = client.post(
            f"/api/autonomy/runs/{created['run_id']}/approve"
        )
        assert approved.status_code == 200
        body = approved.json()
        assert body["status"] == "completed"
        assert body["approval"] == "approved"


def test_run_endpoint_rejects_non_canonical_plan():
    with TestClient(app) as client:
        created = client.post(
            "/api/autonomy/runs",
            json={"task": "Custom steps mission", "steps": ["Only step"]},
        ).json()

        response = client.post(f"/api/autonomy/runs/{created['run_id']}/run")

        assert response.status_code == 422
        assert "standard mission plan" in response.json()["detail"]
        assert client.get(
            f"/api/autonomy/runs/{created['run_id']}"
        ).json()["status"] == "planned"


def test_events_endpoint_exposes_live_progress(monkeypatch):
    install_service_stubs(monkeypatch)

    with TestClient(app) as client:
        created = client.post(
            "/api/missions/run",
            json={"task": "Stream mission progress"},
        ).json()
        run = wait_for_status(client, created["run_id"])

        events = client.get(
            f"/api/autonomy/runs/{created['run_id']}/events"
        ).json()
        assert events["status"] in TERMINAL
        assert events["next_seq"] == run["event_seq"]
        assert events["events"]
        assert events["progress"]["percent"] == 100
        assert any("Step 6" in event["message"] for event in events["events"])

        delta = client.get(
            f"/api/autonomy/runs/{created['run_id']}/events",
            params={"since": events["next_seq"]},
        ).json()
        assert delta["events"] == []


def test_mission_failure_is_exposed_through_api(monkeypatch):
    install_service_stubs(
        monkeypatch,
        geniffy_service=FakeGeniffy(fail=True),
    )

    with TestClient(app) as client:
        created = client.post(
            "/api/missions/run",
            json={"task": "Mission with broken memory"},
        ).json()
        run = wait_for_status(client, created["run_id"])

    assert run["status"] == "recovery_required"
    assert run["plan"][0]["status"] == "failed"
    assert run["reflection"] is None
    assert run["handoff"] is None
    assert all(step["status"] == "pending" for step in run["plan"][1:])

    with TestClient(app) as client:
        approved = client.post(f"/api/autonomy/runs/{created['run_id']}/approve")
        assert approved.status_code == 422
        assert "approval" in approved.json()["detail"].lower()


def test_second_start_returns_conflict():
    with TestClient(app) as client:
        created = client.post(
            "/api/autonomy/runs",
            json={"task": "Conflict mission"},
        ).json()

        runtime_autonomy.set_status(created["run_id"], "running")
        response = client.post(f"/api/autonomy/runs/{created['run_id']}/run")

        assert response.status_code == 409
        assert "already executing" in response.json()["detail"]
        runtime_autonomy.set_status(created["run_id"], "planned")
