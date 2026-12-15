from fastapi.testclient import TestClient

from backend.app.main import app, autonomy, geniffy

client = TestClient(app)


def test_root():
    response = client.get("/")
    assert response.status_code == 200
    assert response.json()["status"] == "online"


def test_health():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "healthy"


def test_geniffy_config():
    response = client.get("/api/geniffy/config")
    assert response.status_code == 200
    assert response.json()["provider"] == "Geniffy"


def test_save_memory_requires_api_key(monkeypatch):
    monkeypatch.setattr(geniffy, 'api_key', None)
    response = client.post(
        "/api/memories",
        json={"content": "Test memory"},
    )
    assert response.status_code == 401


def test_search_memories_requires_api_key(monkeypatch):
    monkeypatch.setattr(geniffy, 'api_key', None)
    response = client.post(
        "/api/memories/search",
        json={"query": "Test query"},
    )
    assert response.status_code == 401


def test_list_memories_requires_api_key(monkeypatch):
    monkeypatch.setattr(geniffy, 'api_key', None)
    response = client.get("/api/memories")
    assert response.status_code == 401


def test_memory_validation():
    response = client.post(
        "/api/memories",
        json={"content": ""},
    )
    assert response.status_code == 422

def test_create_handoff_requires_api_key(monkeypatch):
    monkeypatch.setattr(geniffy, 'api_key', None)
    response = client.post(
        "/api/handoffs",
        json={
            "agent": "OpenCode",
            "task": "Continue backend development",
            "decisions": ["FastAPI"],
            "completed": ["Memory routes"],
            "pending": ["Frontend"],
            "errors": [],
        },
    )
    assert response.status_code == 401


def test_retrieve_handoff_requires_api_key(monkeypatch):
    monkeypatch.setattr(geniffy, 'api_key', None)
    response = client.get(
        "/api/handoffs/retrieve",
        params={"query": "backend"},
    )
    assert response.status_code == 401


def test_retrieve_handoff_rejects_empty_query():
    response = client.get(
        "/api/handoffs/retrieve",
        params={"query": "   "},
    )
    assert response.status_code == 422


def test_retrieve_handoff_rejects_oversized_query_before_geniffy(monkeypatch):
    """A query that would push the prefixed search past Geniffy's 2000-char
    cap is rejected before any MCP call is attempted."""
    from backend.app.main import HANDOFF_QUERY_MAX_CHARS

    monkeypatch.setattr(geniffy, "api_key", None)
    response = client.get(
        "/api/handoffs/retrieve",
        params={"query": "x" * (HANDOFF_QUERY_MAX_CHARS + 1)},
    )
    assert response.status_code == 422
    assert "at most" in response.json()["detail"]


def test_search_memories_mirrors_geniffy_2000_char_cap(monkeypatch):
    from backend.app.main import GENIFFY_QUERY_MAX_CHARS

    monkeypatch.setattr(geniffy, "api_key", None)
    # exactly at the MCP limit: passes validation and reaches the call
    ok = client.post(
        "/api/memories/search",
        json={"query": "x" * GENIFFY_QUERY_MAX_CHARS},
    )
    assert ok.status_code == 401
    # one character over the MCP limit: rejected before any call
    too_long = client.post(
        "/api/memories/search",
        json={"query": "x" * (GENIFFY_QUERY_MAX_CHARS + 1)},
    )
    assert too_long.status_code == 422

# Autonomy lifecycle tests

def test_create_autonomy_run():
    response = client.post(
        "/api/autonomy/runs",
        json={"task": "Build backend", "agent": "Test Agent"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["task"] == "Build backend"
    assert data["agent"] == "Test Agent"
    assert data["status"] == "planned"
    assert data["autonomy_target"] == "level_5"
    assert len(data["plan"]) == 6


def test_autonomy_run_requires_final_approval():
    response = client.post(
        "/api/autonomy/runs",
        json={"task": "Deploy application", "requires_approval": True},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "planned"
    assert data["approval"] == "pending"

    run_id = data["run_id"]

    premature = client.post(f"/api/autonomy/runs/{run_id}/approve")
    assert premature.status_code == 422
    assert "approval" in premature.json()["detail"].lower()

    for step in data["plan"]:
        done = client.patch(
            f"/api/autonomy/runs/{run_id}/steps/{step['step_id']}",
            json={"status": "completed"},
        )
        assert done.status_code == 200

    incomplete = client.post(f"/api/autonomy/runs/{run_id}/approve")
    assert incomplete.status_code == 422

    autonomy.set_status(run_id, "awaiting_approval")

    approval = client.post(f"/api/autonomy/runs/{run_id}/approve")
    assert approval.status_code == 200
    assert approval.json()["status"] == "completed"
    assert approval.json()["approval"] == "approved"
    assert approval.json()["approved_at"]


def test_autonomy_step_updates():
    response = client.post(
        "/api/autonomy/runs",
        json={"task": "Test step updates", "steps": ["Step A", "Step B"]},
    )
    run_id = response.json()["run_id"]

    first = client.patch(
        f"/api/autonomy/runs/{run_id}/steps/1",
        json={"status": "completed"},
    )
    assert first.status_code == 200
    assert first.json()["plan"][0]["status"] == "completed"

    second = client.patch(
        f"/api/autonomy/runs/{run_id}/steps/2",
        json={"status": "completed"},
    )
    assert second.status_code == 200
    assert second.json()["status"] == "verification_required"


def test_autonomy_invalid_step_status():
    response = client.post(
        "/api/autonomy/runs",
        json={"task": "Test invalid status", "steps": ["Step A"]},
    )
    run_id = response.json()["run_id"]

    update = client.patch(
        f"/api/autonomy/runs/{run_id}/steps/1",
        json={"status": "unknown"},
    )
    assert update.status_code == 422


def test_autonomy_run_not_found():
    response = client.get("/api/autonomy/runs/nonexistent-run")
    assert response.status_code == 404


def test_autonomy_reflection():
    response = client.post(
        "/api/autonomy/runs",
        json={"task": "Test reflection"},
    )
    assert response.status_code == 200
    run_id = response.json()["run_id"]

    for step in response.json()["plan"]:
        update = client.patch(
            f"/api/autonomy/runs/{run_id}/steps/{step['step_id']}",
            json={"status": "completed"},
        )
        assert update.status_code == 200

    reflection = client.post(
        f"/api/autonomy/runs/{run_id}/reflect",
        json={"summary": "All checks passed", "verified": True},
    )
    assert reflection.status_code == 200
    assert reflection.json()["status"] == "completed"
    assert reflection.json()["reflection"]["verified"] is True

def test_autonomy_handoff():
    response = client.post(
        "/api/autonomy/runs",
        json={"task": "Prepare next agent"},
    )
    assert response.status_code == 200
    run_id = response.json()["run_id"]

    for step in response.json()["plan"]:
        update = client.patch(
            f"/api/autonomy/runs/{run_id}/steps/{step['step_id']}",
            json={"status": "completed"},
        )
        assert update.status_code == 200

    handoff = client.post(
        f"/api/autonomy/runs/{run_id}/handoff",
        json={
            "next_agent": "Frontend Agent",
            "context": "Backend routes are ready",
        },
    )
    assert handoff.status_code == 200
    assert handoff.json()["status"] == "handed_off"
    assert handoff.json()["handoff"]["next_agent"] == "Frontend Agent"

def test_autonomy_step_blocked_while_executing():
    response = client.post(
        "/api/autonomy/runs",
        json={"task": "Executing mission", "steps": ["Step A"]},
    )
    assert response.status_code == 200

    run_id = response.json()["run_id"]
    step_id = response.json()["plan"][0]["step_id"]

    autonomy.set_status(run_id, "running")

    update = client.patch(
        f"/api/autonomy/runs/{run_id}/steps/{step_id}",
        json={"status": "completed"},
    )

    assert update.status_code == 422
    assert "executing" in update.json()["detail"].lower()

    # Leave no phantom `running` row behind: an unleased running run would
    # otherwise be rehydrated as a stale mission on the next boot.
    autonomy.set_status(run_id, "planned")


def test_autonomy_step_blocked_awaiting_final_approval():
    response = client.post(
        "/api/autonomy/runs",
        json={"task": "Awaiting approval mission", "steps": ["Step A"]},
    )
    assert response.status_code == 200

    run_id = response.json()["run_id"]
    step_id = response.json()["plan"][0]["step_id"]

    autonomy.set_status(run_id, "awaiting_approval")

    update = client.patch(
        f"/api/autonomy/runs/{run_id}/steps/{step_id}",
        json={"status": "completed"},
    )

    assert update.status_code == 422
    assert "approval" in update.json()["detail"].lower()


def test_autonomy_reflection_blocked_before_steps_completed():
    response = client.post(
        "/api/autonomy/runs",
        json={"task": "Test premature reflection"},
    )
    assert response.status_code == 200
    run_id = response.json()["run_id"]

    reflection = client.post(
        f"/api/autonomy/runs/{run_id}/reflect",
        json={"summary": "Premature reflection", "verified": True},
    )

    assert reflection.status_code == 422


def test_autonomy_handoff_blocked_before_verification():
    response = client.post(
        "/api/autonomy/runs",
        json={"task": "Test premature handoff"},
    )
    assert response.status_code == 200
    run_id = response.json()["run_id"]

    handoff = client.post(
        f"/api/autonomy/runs/{run_id}/handoff",
        json={
            "next_agent": "Frontend Agent",
            "context": "Attempting handoff before verification",
        },
    )

    assert handoff.status_code == 422
