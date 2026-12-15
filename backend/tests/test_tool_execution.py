"""Real Geniffy tool execution and verifiable evidence.

These tests pin the contract the buildathon demo depends on: the mission
actually calls Geniffy (search / save / read-back), records every tool
execution as evidence, refuses unknown tools, and only claims a memory round
trip succeeded when the Geniffy API really returned the saved content.
"""

import asyncio
from typing import Any

import pytest

from backend.app.database import mission_store
from backend.app.services.autonomy_service import AutonomyService
from backend.app.services.mission_engine import (
    MissionEngine,
    UnsupportedToolError,
    geniffy_canonical,
)
from backend.app.services.ollama_service import MissionPlan, PlanStep
from backend.app.services.tool_registry import (
    SUPPORTED_TOOLS,
    UnknownToolError,
    require_supported,
    summarize_input,
)


class FakeGeniffy:
    """Geniffy stand-in with controllable save/read behaviour.

    Response shapes mirror the live MCP contract: ``search`` returns
    ``{"results": [...]}``, ``remember`` returns a ``source`` id and
    ``fetch`` returns the note word for word.
    """

    def __init__(
        self,
        save_fails: bool = False,
        search_fails_after: int | None = None,
        drop_writes: bool = False,
    ):
        self.save_fails = save_fails
        self.search_fails_after = search_fails_after
        self.drop_writes = drop_writes
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.written: list[str] = []
        self.notes: dict[str, str] = {}
        self.titles: dict[str, str] = {}
        self.searches = 0
        self.seq = 0

    async def call_tool(self, name: str, arguments: dict[str, Any]):
        if name == "remember":
            self.calls.append(("remember", dict(arguments)))
            if self.save_fails:
                raise RuntimeError("Geniffy save failed.")
            text = arguments.get("text", "")
            # drop_writes: the write is accepted but the storage layer does
            # not hand the original note back on read. Otherwise Geniffy
            # canonicalises the note on write, like the live service.
            stored = (
                "unrelated memory" if self.drop_writes
                else geniffy_canonical(text)
            )
            self.written.append(text)
            self.seq += 1
            sid = f"source:fake{self.seq:04d}"
            self.notes[sid] = stored
            self.titles[sid] = arguments.get("title") or f"note {self.seq}"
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

        if name == "search":
            self.searches += 1
            self.calls.append(("search", dict(arguments)))
            if (
                self.search_fails_after is not None
                and self.searches > self.search_fails_after
            ):
                raise RuntimeError("Geniffy read failed.")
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

        if name == "fetch":
            sid = str(arguments.get("id") or "")
            if sid not in self.notes:
                raise RuntimeError(f"Geniffy source not found: {sid}")
            self.calls.append(("fetch", dict(arguments)))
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
    def __init__(self, steps: list[PlanStep] | None = None):
        self.steps = steps
        self.complete_calls: list[str] = []

    async def create_plan(self, task: str, requirements: list[str] | None = None):
        return MissionPlan(
            mission=task,
            steps=self.steps
            or [
                PlanStep(
                    id="step_1",
                    agent="Analyst",
                    action="Analyse the mission context",
                    tool="ai_reason",
                )
            ],
        )

    async def complete(
        self,
        action: str,
        context: str | None = None,
        num_predict: int = 512,
    ) -> str:
        self.complete_calls.append(action)
        return f"Verified output for: {action}"


def build(tmp_path, monkeypatch, geniffy=None, steps=None):
    monkeypatch.setattr(mission_store, "DB_PATH", tmp_path / "missions.db")
    service = AutonomyService()
    engine = MissionEngine(
        autonomy=service,
        geniffy=geniffy or FakeGeniffy(),
        ollama=FakeOllama(steps),
    )
    return service, engine


def start_and_run(service, engine, task: str = "Demo mission"):
    run = service.create_run(task=task, requires_approval=True)
    service.begin_execution(run["run_id"])
    asyncio.run(engine.execute(run["run_id"]))
    return service.get_run(run["run_id"])


def round_trip_step() -> list[PlanStep]:
    return [
        PlanStep(
            id="round_trip",
            agent="Librarian",
            action="verify memory persistence round trip",
            tool="memory_round_trip",
        )
    ]


def round_trip_check(run: dict) -> dict:
    return next(
        check
        for check in run["verification"]["checks"]
        if check["name"] == "memory_round_trip_verified"
    )


# ---------------------------------------------------------------------------
# Controlled tool registry
# ---------------------------------------------------------------------------


def test_registry_rejects_unknown_tool_names():
    assert require_supported("memory_search") == "memory_search"
    assert set(SUPPORTED_TOOLS) == {
        "ai_reason",
        "memory_search",
        "memory_remember",
        "memory_round_trip",
    }

    with pytest.raises(UnknownToolError, match="browser_automation"):
        require_supported("browser_automation")
    with pytest.raises(UnknownToolError):
        require_supported("")
    with pytest.raises(UnknownToolError):
        require_supported(None)

    # UnknownToolError stays catchable as UnsupportedToolError.
    with pytest.raises(UnsupportedToolError):
        require_supported("shell_exec")

    # The plan-level "unsupported" sentinel reports the missing capability.
    with pytest.raises(UnsupportedToolError, match="not integrated"):
        require_supported("unsupported")


def test_unknown_tool_never_reaches_an_integration(tmp_path, monkeypatch):
    geniffy = FakeGeniffy()
    steps = [
        PlanStep(
            id="browse",
            agent="Browser",
            action="open the dashboard",
            tool="browser_automation",
        )
    ]
    service, engine = build(tmp_path, monkeypatch, geniffy=geniffy, steps=steps)
    run = start_and_run(service, engine, task="Unknown tool mission")

    assert run["status"] == "recovery_required"
    assert run["task_plan"][0]["status"] == "failed"
    error = run["task_plan"][0]["error"]
    assert "browser_automation" in error
    assert "not registered" in error
    assert run["reflection"] is None
    names = [name for name, _ in geniffy.calls]
    assert set(names) == {"search"}, "only the memory-context read may run"
    assert "remember" not in names, "a rejected tool must never write memory"
    assert run["tool_calls"][-1]["status"] == "failed"
    assert run["tool_calls"][-1]["tool"] == "browser_automation"


def test_input_summary_never_exposes_secrets():
    summary = summarize_input(
        "memory_remember",
        {
            "text": "hello",
            "api_key": "sk-super-secret",
            "Authorization": "Bearer abc123",
            "nested": {"token": "tok-999"},
        },
    )
    assert "sk-super-secret" not in summary
    assert "abc123" not in summary
    assert "tok-999" not in summary
    assert "[redacted]" in summary
    assert "memory_remember" in summary


# ---------------------------------------------------------------------------
# Successful save + retrieve
# ---------------------------------------------------------------------------


def test_memory_round_trip_saves_and_retrieves(tmp_path, monkeypatch):
    geniffy = FakeGeniffy()
    service, engine = build(
        tmp_path,
        monkeypatch,
        geniffy=geniffy,
        steps=round_trip_step(),
    )
    run = start_and_run(service, engine, task="Prove persistence")

    assert run["status"] == "awaiting_approval"
    assert run["task_plan"][0]["status"] == "completed"

    trip = run["task_plan"][0]["result"]["round_trip"]
    assert trip["token_found"] is True
    assert trip["content_match"] is True
    assert trip["match"] is True
    assert trip["saved_text"] in trip["retrieved_texts"]

    names = [name for name, _ in geniffy.calls]
    assert names[0] == "search", "memory context is read before planning"
    assert names.count("search") >= 3, "search, save, then read-back"
    saved_calls = [
        args for name, args in geniffy.calls if name == "remember"
    ]
    assert any(trip["token"] in args.get("text", "") for args in saved_calls)
    saved = next(
        args for args in saved_calls if trip["token"] in args.get("text", "")
    )
    assert saved["text"] == trip["saved_text"]


def test_indented_task_round_trip_passes_full_pipeline(tmp_path, monkeypatch):
    """Run 45a20626's failure mode through the whole engine.

    Geniffy rewrites indentation, whitespace runs, CRLF and trailing
    spaces on write, so the note must be sent canonicalised for the strict
    byte-for-byte comparison to hold.
    """
    geniffy = FakeGeniffy()
    service, engine = build(
        tmp_path,
        monkeypatch,
        geniffy=geniffy,
        steps=round_trip_step(),
    )
    task = (
        "Prove persistence for this exact text:\n"
        "   MEMORY RELAY LIVE TEST \u2014 MR-PIPELINE-20261215 \u2014 stored.\n"
        "second line with   double spaces\r\n"
        "\n"
        "last line  "
    )
    run = start_and_run(service, engine, task=task)

    assert run["status"] == "awaiting_approval"
    trip = run["task_plan"][0]["result"]["round_trip"]
    assert trip["canonicalized"] is True
    assert trip["saved_text"] == trip["note_body"]
    assert trip["token_found"] is True, trip["note_body"]
    assert trip["content_match"] is True, trip["note_body"]
    assert trip["match"] is True
    assert round_trip_check(run)["passed"] is True

    # The raw requested form (indent, CRLF, trailing spaces, whitespace
    # run) is not what Geniffy hands back - only the canonical form is.
    assert "   MEMORY RELAY LIVE TEST" not in trip["note_body"]
    assert "\nMEMORY RELAY LIVE TEST" in trip["note_body"]
    assert "  double" not in trip["note_body"]
    assert "\r" not in trip["note_body"]

    # Only the round trip's own write must equal the compared text;
    # reflection and handoff are separate summaries that merely quote
    # the token.
    round_trip_saves = [
        args
        for name, args in geniffy.calls
        if name == "remember"
        and args.get("title") == f"Memory Relay round trip {trip['token']}"
    ]
    assert len(round_trip_saves) == 1
    assert round_trip_saves[0]["text"] == trip["saved_text"]


def test_execution_records_real_tool_evidence(tmp_path, monkeypatch):
    geniffy = FakeGeniffy()
    service, engine = build(
        tmp_path,
        monkeypatch,
        geniffy=geniffy,
        steps=round_trip_step(),
    )
    run = start_and_run(service, engine, task="Record evidence")

    calls = run["tool_calls"]
    assert len(calls) == 1
    record = calls[0]
    assert record["tool"] == "memory_round_trip"
    assert record["status"] == "ok"
    assert record["input"]
    assert record["output"]
    assert record["at"]
    assert record["error"] is None
    assert record["task_id"] == 1
    assert "relay-rt-" in record["output"]

    verification = run["verification"]
    assert verification["verified"] is True
    evidence_check = next(
        check
        for check in verification["checks"]
        if check["name"] == "tool_evidence_recorded"
    )
    assert evidence_check["passed"] is True
    assert "1/1" in evidence_check["detail"]

    trip_check = round_trip_check(run)
    assert trip_check["severity"] == "critical"
    assert trip_check["passed"] is True
    trip = run["task_plan"][0]["result"]["round_trip"]
    assert trip["token"] in trip_check["detail"]


def test_reflection_and_handoff_carry_actual_tool_output(tmp_path, monkeypatch):
    geniffy = FakeGeniffy()
    service, engine = build(
        tmp_path,
        monkeypatch,
        geniffy=geniffy,
        steps=round_trip_step(),
    )
    run = start_and_run(service, engine, task="Reflect on tools")

    reflection = run["reflection"]["summary"]
    assert "memory_round_trip" in reflection
    assert "1 ok, 0 failed" in reflection
    assert "Memory round trip" in reflection
    assert "verified" in reflection

    handoff = run["handoff"]["context"]
    assert "Real tool calls recorded: 1" in handoff
    assert "memory_round_trip" in handoff
    assert "MEMORY RELAY HANDOFF" in handoff


# ---------------------------------------------------------------------------
# Failures: never claim a save or a read that did not happen
# ---------------------------------------------------------------------------


def test_save_failure_marks_step_failed_and_blocks_approval(tmp_path, monkeypatch):
    service, engine = build(
        tmp_path,
        monkeypatch,
        geniffy=FakeGeniffy(save_fails=True),
        steps=round_trip_step(),
    )
    run = start_and_run(service, engine, task="Save will fail")

    assert run["status"] == "recovery_required"
    assert run["task_plan"][0]["status"] == "failed"
    assert "save failed" in run["task_plan"][0]["error"]
    assert run["task_plan"][0]["result"] is None
    assert run["reflection"] is None
    assert run["handoff"] is None
    assert run["tool_calls"][-1]["status"] == "failed"

    with pytest.raises(ValueError, match="not awaiting approval"):
        service.approve_run(run["run_id"])


def test_retrieval_failure_marks_step_failed(tmp_path, monkeypatch):
    # search #1 = memory phase, #2 = round-trip pre-search, #3 = read-back.
    service, engine = build(
        tmp_path,
        monkeypatch,
        geniffy=FakeGeniffy(search_fails_after=2),
        steps=round_trip_step(),
    )
    run = start_and_run(service, engine, task="Read will fail")

    assert run["status"] == "recovery_required"
    assert run["task_plan"][0]["status"] == "failed"
    assert "read failed" in run["task_plan"][0]["error"]
    assert run["task_plan"][0]["result"] is None
    assert run["verification"] is None
    assert run["tool_calls"][-1]["status"] == "failed"
    assert "Geniffy read failed" in run["tool_calls"][-1]["error"]

    with pytest.raises(ValueError, match="not awaiting approval"):
        service.approve_run(run["run_id"])


def test_content_mismatch_fails_verification_not_the_claim(tmp_path, monkeypatch):
    service, engine = build(
        tmp_path,
        monkeypatch,
        geniffy=FakeGeniffy(drop_writes=True),
        steps=round_trip_step(),
    )
    run = start_and_run(service, engine, task="Mismatched read-back")

    assert run["status"] == "verification_failed"
    trip = run["task_plan"][0]["result"]["round_trip"]
    assert trip["token_found"] is False
    assert trip["content_match"] is False
    assert trip["match"] is False

    check = round_trip_check(run)
    assert check["severity"] == "critical"
    assert check["passed"] is False
    assert trip["token"] in check["detail"]
    assert run["verification"]["verified"] is False
    assert run["reflection"] is None

    with pytest.raises(ValueError, match="not awaiting approval"):
        service.approve_run(run["run_id"])


# ---------------------------------------------------------------------------
# Approval gate stays the final human step
# ---------------------------------------------------------------------------


def test_approval_gate_remains_enforced(tmp_path, monkeypatch):
    service, engine = build(
        tmp_path,
        monkeypatch,
        geniffy=FakeGeniffy(),
        steps=round_trip_step(),
    )

    # A run that never executed cannot be approved.
    queued = service.create_run(task="Never ran", requires_approval=True)
    with pytest.raises(ValueError, match="not awaiting approval"):
        service.approve_run(queued["run_id"])

    run = start_and_run(service, engine, task="Approve after real evidence")

    assert run["status"] == "awaiting_approval"
    # The gate is closed: mission records stay read-only until approval.
    with pytest.raises(ValueError, match="requires approval"):
        service.update_step(run["run_id"], 1, "pending")

    approved = service.approve_run(run["run_id"])
    assert approved["status"] == "completed"
    assert approved["approval"] == "approved"
    assert approved["tool_calls"][0]["status"] == "ok"
    assert approved["verification"]["verified"] is True

    # Approved records are locked and cannot be re-approved.
    with pytest.raises(ValueError, match="not awaiting approval"):
        service.approve_run(run["run_id"])
    with pytest.raises(ValueError, match="approved"):
        service.update_step(run["run_id"], 1, "pending")


# ---------------------------------------------------------------------------
# Regression: the real mission that reached 6/6 on ai_reason alone
# ---------------------------------------------------------------------------


def build_narrated_plan(
    tmp_path,
    monkeypatch,
    geniffy=None,
    action: str = "Talk about the memory without touching any system",
):
    """Plan produced by a model that only wants to narrate, never execute."""
    steps = [
        PlanStep(
            id="step_1",
            agent="Analyst",
            action=action,
            tool="ai_reason",
        )
    ]
    return build(tmp_path, monkeypatch, geniffy=geniffy, steps=steps)


def verify_only(service, engine, run_id: str) -> dict:
    with pytest.raises(RuntimeError, match="Verification failed"):
        asyncio.run(engine._phase_verify(run_id))
    return service.get_run(run_id)["verification"]


def failed_critical_checks(verification: dict) -> set[str]:
    return {
        check["name"]
        for check in verification["checks"]
        if check["severity"] == "critical" and not check["passed"]
    }


def test_executor_forces_real_memory_tools_for_memory_mission(
    tmp_path, monkeypatch,
):
    geniffy = FakeGeniffy()
    service, engine = build_narrated_plan(tmp_path, monkeypatch, geniffy=geniffy)
    run = start_and_run(
        service,
        engine,
        task="MEMORY RELAY AI persistence check",
    )

    assert run["status"] == "awaiting_approval"
    tools = [step["tool"] for step in run["task_plan"]]
    assert "memory_search" in tools, "mission must really search Geniffy"
    assert "memory_round_trip" in tools, "mission must really persist and re-read"
    assert tools[0] == "memory_search"

    names = [name for name, _ in geniffy.calls]
    assert "remember" in names, "the write tool must have been invoked"
    assert names.count("search") >= 3

    trip = next(
        step for step in run["task_plan"] if step["tool"] == "memory_round_trip"
    )["result"]["round_trip"]
    assert trip["save_ok"] is True
    assert trip["retrieve_ok"] is True
    assert trip["token_found"] is True
    assert trip["content_match"] is True
    assert trip["match"] is True
    assert trip["query"] == "MEMORY RELAY AI persistence check"

    checks = {check["name"]: check for check in run["verification"]["checks"]}
    assert checks["memory_round_trip_verified"]["passed"] is True
    assert checks["memory_store_reachable"]["passed"] is True
    assert run["verification"]["verified"] is True


def test_round_trip_uses_operator_token_from_task(tmp_path, monkeypatch):
    token = "MR-ROUNDTRIP-20261214-1802"
    geniffy = FakeGeniffy()
    service, engine = build_narrated_plan(tmp_path, monkeypatch, geniffy=geniffy)
    run = start_and_run(
        service,
        engine,
        task=f"MEMORY RELAY AI verify {token}",
    )

    assert run["status"] == "awaiting_approval"
    trip = next(
        step for step in run["task_plan"] if step["tool"] == "memory_round_trip"
    )["result"]["round_trip"]
    assert trip["token"] == token

    saved = [
        args for name, args in geniffy.calls
        if name == "remember" and token in args.get("text", "")
    ]
    assert saved, "the exact operator token must be written to Geniffy"
    assert token in saved[0]["text"]

    searches = [args for name, args in geniffy.calls if name == "search"]
    assert any(args.get("query") == token for args in searches), (
        "the retrieval tool must search for the exact token"
    )
    assert any(
        args.get("query") == f"MEMORY RELAY AI verify {token}"
        for args in searches
    ), "the pre-search must target the mission itself"

    assert any(
        token in text for text in trip["retrieved_texts"]
    ), "the returned memory text must contain the token"


def test_ai_reason_only_task_cannot_pass_round_trip_verification(
    tmp_path, monkeypatch,
):
    service, engine = build_narrated_plan(tmp_path, monkeypatch)
    run = service.create_run(
        task="Narrate the memory story", requires_approval=True
    )
    run_id = run["run_id"]
    service.begin_execution(run_id)

    service.set_field(run_id, "task_plan", [{
        "task_id": 1,
        "id": "step_1",
        "agent": "Analyst",
        "action": "Explain the memory plan without touching any system",
        "tool": "ai_reason",
        "status": "completed",
        "result": {
            "tool": "ai_reason",
            "input": "ai_reason({...})",
            "output": "I would not touch any system; here is the plan.",
        },
        "error": None,
    }])
    service.record_tool_call(run_id, {
        "tool": "ai_reason",
        "input": "ai_reason({\"action\": \"explain\"})",
        "status": "ok",
        "output": "narration only",
        "task_id": 1,
    })
    for step_id in (1, 2, 3):
        service.mark_step(run_id, step_id, "completed")

    verification = verify_only(service, engine, run_id)

    assert verification["verified"] is False
    failed = failed_critical_checks(verification)
    assert "memory_round_trip_verified" in failed
    assert "memory_store_reachable" in failed
    trip_check = next(
        check for check in verification["checks"]
        if check["name"] == "memory_round_trip_verified"
    )
    assert "no memory_round_trip step was executed" in trip_check["detail"]
    assert "ai_reason" in trip_check["detail"]


def test_no_write_mission_cannot_pass_memory_store_reachable(
    tmp_path, monkeypatch,
):
    service, engine = build(tmp_path, monkeypatch)
    run = service.create_run(task="Read only mission", requires_approval=True)
    run_id = run["run_id"]
    service.begin_execution(run_id)

    service.set_field(run_id, "task_plan", [{
        "task_id": 1,
        "id": "step_1",
        "agent": "Librarian",
        "action": "recall previous relay decisions",
        "tool": "memory_search",
        "status": "completed",
        "result": {
            "tool": "memory_search",
            "input": "memory_search({\"action\": \"recall\"})",
            "output": "prior mission memory",
        },
        "error": None,
    }])
    service.record_tool_call(run_id, {
        "tool": "memory_search",
        "input": "memory_search({\"action\": \"recall\"})",
        "status": "ok",
        "output": "prior mission memory",
        "task_id": 1,
    })
    for step_id in (1, 2, 3):
        service.mark_step(run_id, step_id, "completed")

    verification = verify_only(service, engine, run_id)

    assert verification["verified"] is False
    assert "memory_store_reachable" in failed_critical_checks(verification)
    store_check = next(
        check for check in verification["checks"]
        if check["name"] == "memory_store_reachable"
    )
    assert store_check["passed"] is False
    assert "no persistent memory write was recorded" in store_check["detail"]
    assert "No persistent memory writes to verify" not in store_check["detail"]


def test_failed_retrieval_cannot_pass_verification(tmp_path, monkeypatch):
    service, engine = build(
        tmp_path,
        monkeypatch,
        geniffy=FakeGeniffy(search_fails_after=2),
        steps=round_trip_step(),
    )
    run = start_and_run(service, engine, task="Read back will fail")

    assert run["status"] == "recovery_required"
    assert run["status"] != "awaiting_approval"
    assert run["verification"] is None, "no verification is ever fabricated"
    assert run["task_plan"][0]["status"] == "failed"
    assert run["reflection"] is None

    with pytest.raises(ValueError, match="not awaiting approval"):
        service.approve_run(run["run_id"])


def test_failed_critical_verification_blocks_approval(tmp_path, monkeypatch):
    service, engine = build(
        tmp_path,
        monkeypatch,
        geniffy=FakeGeniffy(drop_writes=True),
        steps=round_trip_step(),
    )
    run = start_and_run(service, engine, task="Mismatched read-back")

    assert run["status"] == "verification_failed"
    with pytest.raises(ValueError, match="not awaiting approval"):
        service.approve_run(run["run_id"])

    # Even forcing the lifecycle status cannot bypass the verification gate.
    service.set_status(run["run_id"], "awaiting_approval")
    for step_id in range(1, 7):
        service.mark_step(run["run_id"], step_id, "completed")
    with pytest.raises(ValueError, match="critical verification"):
        service.approve_run(run["run_id"])
