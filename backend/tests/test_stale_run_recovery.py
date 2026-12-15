"""Regression tests for the stuck active-mission lock.

A run left in `running` with no engine task attached used to hold the
single-active-mission lock forever: the UI disabled Run Mission, Refresh did
nothing, and no endpoint could release the run. These tests pin down stale
detection, the recovery endpoint and the lock being released without ever
faking a Completed state.
"""

from datetime import datetime, timedelta, timezone
import time

import pytest
from fastapi.testclient import TestClient

from backend.app.database import mission_store
from backend.app.main import app, autonomy, geniffy, ollama
from backend.app.services.autonomy_service import (
    ACTIVE_STATUS,
    STALE_RUN_AFTER_SECONDS,
    AutonomyService,
)
from backend.app.services.mission_engine import geniffy_canonical
from backend.app.services.ollama_service import MissionPlan, PlanStep


def age_run(
    run: dict,
    seconds: int = STALE_RUN_AFTER_SECONDS + 60,
    persist: bool = False,
) -> None:
    """Backdate a run so it is older than the staleness window."""
    stamp = (datetime.now(timezone.utc) - timedelta(seconds=seconds)).isoformat()
    run["last_progress_at"] = stamp
    run["started_at"] = stamp
    run["created_at"] = stamp
    if persist:
        mission_store.save_mission({
            "id": run["run_id"],
            "task": run["task"],
            "status": run["status"],
            "plan_json": "",
            "created_at": run["created_at"],
            **run,
        })


def make_stale_running_run(
    service: AutonomyService,
    task: str = "Stuck mission",
    **kwargs,
) -> dict:
    run = service.create_run(task=task, **kwargs)
    service.log_event(run["run_id"], "Progress recorded before the crash.")
    service.set_status(run["run_id"], ACTIVE_STATUS)
    age_run(service.get_run(run["run_id"]))
    return service.get_run(run["run_id"])


# ---------------------------------------------------------------------------
# Staleness detection
# ---------------------------------------------------------------------------


def test_fresh_running_run_is_not_stale():
    service = AutonomyService()
    run = service.create_run(task="Healthy mission")
    service.set_status(run["run_id"], ACTIVE_STATUS)

    assert service.is_stale(run["run_id"]) is False
    assert run["run_id"] in service.blocking_run_ids()
    described = service.describe_run(service.get_run(run["run_id"]))
    assert described["stale"] is False
    assert described["executing"] is True
    assert described["stale_reason"] is None


def test_leased_running_run_is_never_stale():
    service = AutonomyService()
    run = service.create_run(task="Leased mission")
    service.begin_execution(run["run_id"])
    assert service.holds_execution(run["run_id"]) is True

    # Even an absurdly old progress timestamp cannot make a run stale while
    # an engine task in this process still owns it.
    age_run(service.get_run(run["run_id"]), STALE_RUN_AFTER_SECONDS * 100)

    assert service.is_stale(run["run_id"]) is False
    assert run["run_id"] in service.blocking_run_ids()


def test_unleased_running_run_becomes_stale_after_the_window():
    service = AutonomyService()
    run = service.create_run(task="Orphan mission")
    service.set_status(run["run_id"], ACTIVE_STATUS)

    # Inside the grace window it still counts as executing.
    assert service.is_stale(run["run_id"]) is False
    assert run["run_id"] in service.blocking_run_ids()

    age_run(service.get_run(run["run_id"]), STALE_RUN_AFTER_SECONDS + 1)

    assert service.is_stale(run["run_id"]) is True
    assert run["run_id"] not in service.blocking_run_ids()
    described = service.describe_run(service.get_run(run["run_id"]))
    assert described["stale"] is True
    assert described["executing"] is False
    assert "stale after" in described["stale_reason"]


def test_terminal_runs_are_never_stale_or_blocking():
    service = AutonomyService()
    for status in (
        "planned",
        "awaiting_approval",
        "completed",
        "recovery_required",
        "verification_failed",
        "handed_off",
    ):
        run = service.create_run(task=f"Run {status}")
        service.set_status(run["run_id"], status)
        age_run(service.get_run(run["run_id"]), STALE_RUN_AFTER_SECONDS * 10)

        assert service.is_stale(run["run_id"]) is False
        assert run["run_id"] not in service.blocking_run_ids()
        assert service.describe_run(service.get_run(run["run_id"]))[
            "executing"
        ] is False


# ---------------------------------------------------------------------------
# Safe recovery
# ---------------------------------------------------------------------------


def test_recover_releases_lock_without_faking_completed():
    service = AutonomyService()
    run = make_stale_running_run(service, task="Recover me")
    run_id = run["run_id"]
    original_events = list(run["events"])
    original_plan = [dict(step) for step in run["plan"]]
    original_approval = run["approval"]

    recovered = service.recover_run(run_id)

    assert recovered["status"] == "recovery_required"
    assert recovered["status"] != "completed"
    assert recovered["phase"] == "recovery_required"
    assert recovered["recovery_reason"]
    assert recovered["recovered_at"]
    assert recovered["approval"] == original_approval
    assert recovered["plan"] == original_plan
    assert recovered["events"][: len(original_events)] == original_events
    assert any(
        "Stale mission released" in event["message"]
        for event in recovered["events"]
    )

    assert service.is_stale(run_id) is False
    assert run_id not in service.blocking_run_ids()

    persisted = mission_store.get_mission(run_id)
    assert persisted is not None
    assert persisted["status"] == "recovery_required"
    assert persisted["task"] == "Recover me"
    assert len(persisted["plan"]) == len(original_plan)
    assert persisted["events"], "event history must survive recovery"


def test_recover_rejects_healthy_running_run():
    service = AutonomyService()
    run = service.create_run(task="Healthy mission")
    service.begin_execution(run["run_id"])

    with pytest.raises(ValueError, match="executing in this process"):
        service.recover_run(run["run_id"])

    assert service.get_run(run["run_id"])["status"] == ACTIVE_STATUS
    assert run["run_id"] in service.blocking_run_ids()


def test_recover_rejects_fresh_unleased_running_run():
    service = AutonomyService()
    run = service.create_run(task="Just started")
    service.set_status(run["run_id"], ACTIVE_STATUS)

    with pytest.raises(ValueError, match="still making progress"):
        service.recover_run(run["run_id"])


def test_recover_rejects_non_running_run():
    service = AutonomyService()
    run = service.create_run(task="Planned mission")

    with pytest.raises(ValueError, match="Only a running mission"):
        service.recover_run(run["run_id"])

    assert service.get_run(run["run_id"])["status"] == "planned"


def test_recover_keeps_approval_enforced():
    service = AutonomyService()
    run = service.create_run(task="Approval gate", requires_approval=True)
    service.log_event(run["run_id"], "Executed.")
    service.set_status(run["run_id"], ACTIVE_STATUS)
    age_run(service.get_run(run["run_id"]))

    recovered = service.recover_run(run["run_id"])
    assert recovered["approval"] == "pending"

    with pytest.raises(ValueError, match="not awaiting approval"):
        service.approve_run(run["run_id"])


def test_recovered_run_allows_manual_step_updates():
    service = AutonomyService()
    run = service.create_run(task="Fixable mission", steps=["Step A"])
    service.set_status(run["run_id"], ACTIVE_STATUS)
    age_run(service.get_run(run["run_id"]))

    service.recover_run(run["run_id"])
    updated = service.update_step(run["run_id"], 1, "completed")

    assert updated["plan"][0]["status"] == "completed"


# ---------------------------------------------------------------------------
# HTTP API: recovery endpoint and lock release
# ---------------------------------------------------------------------------


def test_recover_endpoint_releases_the_active_run_lock():
    with TestClient(app) as client:
        created = client.post(
            "/api/autonomy/runs",
            json={"task": "Stuck mission", "steps": ["Step A"]},
        ).json()
        run_id = created["run_id"]
        autonomy.set_status(run_id, ACTIVE_STATUS)
        age_run(autonomy.get_run(run_id))

        listed = client.get("/api/autonomy/runs").json()["runs"]
        stuck = next(item for item in listed if item["run_id"] == run_id)
        assert stuck["stale"] is True
        assert stuck["executing"] is False
        assert stuck["status"] == ACTIVE_STATUS
        assert run_id not in autonomy.blocking_run_ids()

        response = client.post(f"/api/autonomy/runs/{run_id}/recover")
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "recovery_required"
        assert body["status"] != "completed"
        assert body["stale"] is False
        assert body["executing"] is False

        # Recovering twice is rejected: the run is no longer running.
        again = client.post(f"/api/autonomy/runs/{run_id}/recover")
        assert again.status_code == 422
        assert "running mission" in again.json()["detail"]


def test_recover_endpoint_rejects_a_live_mission():
    with TestClient(app) as client:
        created = client.post(
            "/api/autonomy/runs",
            json={"task": "Live mission"},
        ).json()
        run_id = created["run_id"]
        autonomy.begin_execution(run_id)

        response = client.post(f"/api/autonomy/runs/{run_id}/recover")
        assert response.status_code == 422
        assert "executing in this process" in response.json()["detail"]
        assert autonomy.get_run(run_id)["status"] == ACTIVE_STATUS
        assert run_id in autonomy.blocking_run_ids()

        autonomy.release_execution(run_id)
        autonomy.set_status(run_id, "planned")


def test_recover_endpoint_404s_for_unknown_run():
    with TestClient(app) as client:
        response = client.post("/api/autonomy/runs/does-not-exist/recover")
        assert response.status_code == 404


def test_new_mission_starts_while_a_stale_run_exists(monkeypatch):
    class StubGeniffy:
        def __init__(self):
            self.notes: dict[str, str] = {}
            self.titles: dict[str, str] = {}
            self.seq = 0

        async def call_tool(self, name, arguments):
            if name == "search":
                results = [
                    {
                        "id": sid,
                        "title": self.titles[sid],
                        "text": text,
                        "status": "saved",
                        "source": {"id": sid, "kind": "note", "title": self.titles[sid]},
                    }
                    for sid, text in self.notes.items()
                ]
                return {"results": results}
            if name == "remember":
                text = arguments.get("text", "")
                self.seq += 1
                sid = f"source:stub{self.seq:04d}"
                self.notes[sid] = geniffy_canonical(text)
                self.titles[sid] = arguments.get("title") or f"note {self.seq}"
                return {
                    "source": {"id": sid, "title": self.titles[sid], "status": "reading"},
                    "message": "Saved.",
                }
            if name == "fetch":
                sid = str(arguments.get("id") or "")
                if sid not in self.notes:
                    raise RuntimeError(f"Geniffy source not found: {sid}")
                body = self.notes[sid]
                return {
                    "id": sid,
                    "title": self.titles[sid],
                    "text": f"What it said:\n\n{body}",
                    "url": "https://geniffy.com/app/sources",
                    "metadata": {"kind": "note", "next": None, "chars": len(body)},
                }
            raise RuntimeError(f"Unsupported tool {name}")

    class StubOllama:
        async def create_plan(self, task, requirements=None):
            return MissionPlan(
                mission=task,
                steps=[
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
                ],
            )

        async def complete(self, action, context=None, num_predict=512):
            return f"Verified output for: {action}"

    stub_geniffy = StubGeniffy()
    stub_ollama = StubOllama()
    monkeypatch.setattr(geniffy, "call_tool", stub_geniffy.call_tool)
    monkeypatch.setattr(ollama, "create_plan", stub_ollama.create_plan)
    monkeypatch.setattr(ollama, "complete", stub_ollama.complete)

    with TestClient(app) as client:
        stuck = client.post(
            "/api/autonomy/runs",
            json={"task": "Abandoned mission", "steps": ["Step A"]},
        ).json()
        autonomy.set_status(stuck["run_id"], ACTIVE_STATUS)
        age_run(autonomy.get_run(stuck["run_id"]))

        assert stuck["run_id"] not in autonomy.blocking_run_ids()

        started = client.post(
            "/api/missions/run",
            json={"task": "Fresh mission after stale lock"},
        )
        assert started.status_code == 200
        new_run = started.json()
        assert new_run["status"] == ACTIVE_STATUS
        assert new_run["run_id"] != stuck["run_id"]

        # The stale run keeps its history untouched until an operator recovers.
        assert autonomy.get_run(stuck["run_id"])["status"] == ACTIVE_STATUS

        payload = new_run
        deadline = time.time() + 20
        while time.time() < deadline:
            payload = client.get(f"/api/autonomy/runs/{new_run['run_id']}").json()
            if payload["status"] != ACTIVE_STATUS:
                break
            time.sleep(0.05)
        assert payload["status"] == "awaiting_approval"

        assert stuck["run_id"] not in autonomy.blocking_run_ids()
        recovered = client.post(f"/api/autonomy/runs/{stuck['run_id']}/recover")
        assert recovered.status_code == 200
        assert recovered.json()["status"] == "recovery_required"


def test_restart_rehydrates_stale_rows_without_touching_them(tmp_path, monkeypatch):
    """A crashed process must surface its orphaned runs as stale, not healthy."""
    monkeypatch.setattr(mission_store, "DB_PATH", tmp_path / "restart.db")

    first = AutonomyService()
    run = first.create_run(task="Crashed mission")
    first.log_event(run["run_id"], "Working...")
    first.set_status(run["run_id"], ACTIVE_STATUS)
    age_run(first.get_run(run["run_id"]), persist=True)

    # Simulate a fresh boot against the same database.
    rebooted = AutonomyService()
    loaded = rebooted.get_run(run["run_id"])

    assert loaded is not None
    assert loaded["status"] == ACTIVE_STATUS
    assert rebooted.holds_execution(run["run_id"]) is False
    assert rebooted.is_stale(run["run_id"]) is True
    assert run["run_id"] not in rebooted.blocking_run_ids()
    assert loaded["events"], "mission history must survive the restart"
    assert loaded["task"] == "Crashed mission"

    recovered = rebooted.recover_run(run["run_id"])
    assert recovered["status"] == "recovery_required"
    assert recovered["status"] != "completed"
