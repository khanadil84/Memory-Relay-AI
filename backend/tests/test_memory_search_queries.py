"""Concise, validated memory_search queries with honest Geniffy errors.

Regression suite for run 818e63f7-32ee-409a-a678-c1a24a6eac32: the
executor passed the whole 2000-character mission prompt to Geniffy
``search`` as ``query`` (prefixed with "search persistent memory for "
= 2029 characters). Geniffy rejected it with "query is too long: at
most 2000 characters", the real message was swallowed as "Geniffy tool
returned an error.", and the mission died in recovery_required.

These tests pin the contract:

* search queries are single-line and at most SEARCH_QUERY_MAX_CHARS
* empty queries refuse to call Geniffy at all (no fabricated results)
* Geniffy tool errors surface the real, sanitized detail
* transient transport errors retry a bounded number of times only
* tool-level errors are never retried and never reported as success
* memory_search / memory_round_trip steps send correct tool arguments
"""

import asyncio
import logging
from typing import Any

import pytest

from backend.app.database import mission_store
from backend.app.services.autonomy_service import AutonomyService
from backend.app.services.geniffy_service import (
    GeniffyService,
    GeniffyToolError,
    GeniffyTransientError,
)
from backend.app.services.mission_engine import (
    MEMORY_LIMIT,
    MissionEngine,
    SEARCH_QUERY_MAX_CHARS,
    geniffy_canonical,
    require_search_query,
    search_intent,
)
from backend.app.services.ollama_service import MissionPlan, PlanStep


# ---------------------------------------------------------------------------
# Long, realistic mission prompt (run 818e63f7 shape: exactly 2000 chars)
# ---------------------------------------------------------------------------


def long_mission_task(length: int = 2000) -> str:
    heading = (
        "# MISSION: GENIFFY CROSS-SESSION MEMORY RETRIEVAL\n\n"
        "Objective: prove persistent memory survives across sessions.\n\n"
    )
    filler = (
        "Recall prior relay decisions, store a checkpoint, then read it "
        "back byte-for-byte.\n"
    )
    task = heading
    while len(task) < length:
        task += filler
    return task[:length]


# ---------------------------------------------------------------------------
# Test doubles mirroring the live Geniffy / Ollama contracts
# ---------------------------------------------------------------------------


class FakeGeniffy:
    """Geniffy stand-in with controllable save/read behaviour."""

    def __init__(
        self,
        save_fails: bool = False,
        search_fails_after: int | None = None,
        drop_writes: bool = False,
        search_error: str | None = None,
    ):
        self.save_fails = save_fails
        self.search_fails_after = search_fails_after
        self.drop_writes = drop_writes
        self.search_error = search_error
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
                "message": "Saved.",
            }

        if name == "search":
            self.searches += 1
            self.calls.append(("search", dict(arguments)))
            if self.search_error is not None:
                raise RuntimeError(self.search_error)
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


def search_calls(fake: FakeGeniffy) -> list[dict[str, Any]]:
    return [args for name, args in fake.calls if name == "search"]


# ---------------------------------------------------------------------------
# Query sanitization units
# ---------------------------------------------------------------------------


def test_search_intent_collapses_whitespace_and_strips_heading():
    raw = "# MISSION: Recall relay\n  decisions  \n\n\n next line"
    assert search_intent(raw) == "MISSION: Recall relay decisions next line"


def test_search_intent_keeps_short_text_verbatim():
    assert search_intent("Summarise relay notes") == "Summarise relay notes"


def test_search_intent_caps_oversized_text():
    query = search_intent("x" * 10000)
    assert len(query) <= SEARCH_QUERY_MAX_CHARS
    assert query.endswith("...")
    assert "x" * (SEARCH_QUERY_MAX_CHARS + 1) not in query


def test_search_intent_empty_variants_return_empty():
    assert search_intent("") == ""
    assert search_intent("   \n\t ") == ""
    assert search_intent(None) == ""


def test_require_search_query_refuses_empty_input():
    with pytest.raises(ValueError, match="empty after sanitization"):
        require_search_query("", "   ", "\n\t")


def test_require_search_query_prefers_first_non_empty_candidate():
    assert require_search_query("", "  relay decisions ") == "relay decisions"


# ---------------------------------------------------------------------------
# Mission-level: long prompts never travel as queries
# ---------------------------------------------------------------------------


def test_long_mission_prompt_searches_are_concise(tmp_path, monkeypatch):
    task = long_mission_task()
    assert len(task) == 2000
    fake = FakeGeniffy()
    service, engine = build(tmp_path, monkeypatch, geniffy=fake)

    run = start_and_run(service, engine, task=task)

    assert run["status"] == "awaiting_approval"
    searches = search_calls(fake)
    assert searches, "mission must really search memory"
    for args in searches:
        query = args["query"]
        assert isinstance(query, str) and query
        assert "\n" not in query
        assert len(query) <= SEARCH_QUERY_MAX_CHARS
        assert task not in query
        assert set(args) == {"query", "limit"}
        assert args["limit"] in (3, MEMORY_LIMIT)
    # the memory-context phase leads with the sanitized mission intent
    assert searches[0]["query"] == search_intent(task)
    assert searches[0]["limit"] == MEMORY_LIMIT


def test_memory_search_step_query_is_not_the_full_action(tmp_path, monkeypatch):
    task = long_mission_task()
    huge_action = f"search persistent memory for {task}"
    steps = [
        PlanStep(
            id="search",
            agent="Librarian",
            action=huge_action,
            tool="memory_search",
        )
    ]
    fake = FakeGeniffy()
    service, engine = build(tmp_path, monkeypatch, geniffy=fake, steps=steps)

    run = start_and_run(service, engine, task=task)

    assert run["status"] == "awaiting_approval"
    step = next(
        item for item in run["task_plan"] if item["tool"] == "memory_search"
    )
    assert step["status"] == "completed"
    searches = search_calls(fake)
    # phase memory context -> memory_search step -> round trip -> probe
    assert len(searches) >= 2
    step_query = searches[1]["query"]
    assert step_query == search_intent(huge_action)
    assert len(step_query) <= SEARCH_QUERY_MAX_CHARS
    assert huge_action not in step_query
    assert task not in step_query


def test_round_trip_arguments_use_concise_queries(tmp_path, monkeypatch):
    task = long_mission_task()
    steps = [
        PlanStep(
            id="round_trip",
            agent="Librarian",
            action="verify memory persistence round trip",
            tool="memory_round_trip",
        )
    ]
    fake = FakeGeniffy()
    service, engine = build(tmp_path, monkeypatch, geniffy=fake, steps=steps)

    run = start_and_run(service, engine, task=task)

    assert run["status"] == "awaiting_approval"
    names = [name for name, _ in fake.calls]
    # reflection/handoff also write memories, so scope to the round trip
    round_trip_remembers = [
        args for name, args in fake.calls
        if name == "remember"
        and str(args.get("title") or "").startswith(
            "Memory Relay round trip "
        )
    ]
    assert len(round_trip_remembers) == 1
    assert names.count("fetch") == 1

    searches = search_calls(fake)
    for args in searches:
        assert len(args["query"]) <= SEARCH_QUERY_MAX_CHARS
        assert "\n" not in args["query"]

    tokens = [args["query"] for args in searches if args["query"].startswith(
        ("relay-rt-", "MR-ROUNDTRIP-")
    )]
    assert len(tokens) == 1, "the token search must be an exact, short query"
    token = tokens[0]

    remember = round_trip_remembers[0]
    assert set(remember) == {"text", "title"}
    assert token in remember["text"]
    assert token in remember["title"]

    fetch = next(args for name, args in fake.calls if name == "fetch")
    assert set(fetch) == {"id", "offset"}


# ---------------------------------------------------------------------------
# Honest failure: empty query never reaches Geniffy
# ---------------------------------------------------------------------------


def test_whitespace_task_never_calls_geniffy(tmp_path, monkeypatch):
    fake = FakeGeniffy()
    service, engine = build(tmp_path, monkeypatch, geniffy=fake)

    run = service.create_run(task="   \n\t ", requires_approval=True)
    service.begin_execution(run["run_id"])
    asyncio.run(engine.execute(run["run_id"]))
    run = service.get_run(run["run_id"])

    assert fake.calls == [], "an empty query must not call Geniffy at all"
    assert run["status"] == "recovery_required"
    assert run["verification"] is None
    assert run["memory_context"] is None
    messages = [event["message"] for event in run["events"]]
    assert any("empty after sanitization" in msg for msg in messages)
    with pytest.raises(ValueError, match="not awaiting approval"):
        service.approve_run(run["run_id"])


# ---------------------------------------------------------------------------
# Honest failure: real Geniffy errors surface, approval stays blocked
# ---------------------------------------------------------------------------


def test_geniffy_search_error_detail_surfaces_and_blocks_approval(
    tmp_path, monkeypatch,
):
    detail = (
        "Geniffy tool returned an error: query is too long: at most "
        "2000 characters. See the tool's input schema."
    )
    fake = FakeGeniffy(search_error=detail)
    service, engine = build(tmp_path, monkeypatch, geniffy=fake)

    run = start_and_run(service, engine, task=long_mission_task())

    assert run["status"] == "recovery_required"
    assert run["verification"] is None
    assert run["memory_context"] is None
    messages = [event["message"] for event in run["events"]]
    assert any("query is too long: at most 2000 characters" in m for m in messages)
    with pytest.raises(ValueError, match="not awaiting approval"):
        service.approve_run(run["run_id"])


# ---------------------------------------------------------------------------
# GeniffyService: error detail, sanitization, bounded retries
# ---------------------------------------------------------------------------


class StubRequest:
    """Scripted stand-in for GeniffyService._request.

    Each response is the JSON-RPC payload the real ``_request`` would
    return; the stub wraps it in the ``(payload, session_id)`` tuple.
    """

    def __init__(self, *responses: Any):
        self.responses = list(responses)
        self.payloads: list[dict[str, Any]] = []
        self.calls = 0

    async def __call__(self, payload, session_id=None):
        self.calls += 1
        self.payloads.append(payload)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item, session_id


def service_with(stub: StubRequest, max_retries: int = 2) -> GeniffyService:
    service = GeniffyService(max_retries=max_retries, retry_backoff=0.0)
    service.api_key = "test-key"
    service._request = stub
    return service


def test_tool_error_surfaces_sanitized_geniffy_detail():
    stub = StubRequest(
        {},
        {},
        {"result": {"isError": True, "content": [
            {"type": "text", "text": (
                "query is too long: at most 2000 characters. "
                "See the tool's input schema. api_key=sk-live-SECRET123"
            )},
        ]}},
    )
    service = service_with(stub)

    with pytest.raises(GeniffyToolError) as excinfo:
        asyncio.run(service.call_tool("search", {"query": "concise"}))

    message = str(excinfo.value)
    assert "query is too long: at most 2000 characters" in message
    assert "SECRET123" not in message
    assert "[redacted]" in message
    # a tool-level error is permanent: exactly one attempt, no retry
    assert stub.calls == 3


def test_jsonrpc_error_includes_real_message():
    stub = StubRequest(
        {},
        {},
        {"error": {
            "message": "Invalid params: query is required",
            "code": -32602,
        }},
    )
    service = service_with(stub)

    with pytest.raises(GeniffyToolError) as excinfo:
        asyncio.run(service.call_tool("search", {"query": ""}))

    message = str(excinfo.value)
    assert "Invalid params: query is required" in message
    assert "-32602" in message
    assert stub.calls == 3


def test_transient_error_retried_until_success():
    stub = StubRequest(
        GeniffyTransientError("Geniffy request timed out."),
        GeniffyTransientError("Geniffy request timed out."),
        {},
        {},
        {"result": {"structuredContent": {"results": []}}},
    )
    service = service_with(stub)

    result = asyncio.run(service.call_tool("search", {"query": "concise"}))

    assert result == {"results": []}
    assert stub.calls == 5


def test_transient_error_fails_after_bounded_retries(caplog):
    stub = StubRequest(
        GeniffyTransientError("Geniffy usage limit reached."),
        GeniffyTransientError("Geniffy usage limit reached."),
        GeniffyTransientError("Geniffy usage limit reached."),
    )
    service = service_with(stub)

    with caplog.at_level(logging.WARNING, logger="memory_relay.geniffy"):
        with pytest.raises(GeniffyTransientError) as excinfo:
            asyncio.run(service.call_tool("search", {"query": "concise"}))

    message = str(excinfo.value)
    assert "after 2 retries" in message
    assert "Geniffy usage limit reached." in message
    assert stub.calls == 3
    # failure is logged, never converted into a fake success
    assert "Transient Geniffy error on search" in caplog.text
    assert "retrying" in caplog.text


def test_valid_concise_search_passes_through():
    stub = StubRequest(
        {},
        {},
        {"result": {"structuredContent": {"results": [
            {"id": "memory:1"},
        ]}}},
    )
    service = service_with(stub)

    result = asyncio.run(
        service.call_tool("search", {"query": "relay decisions"})
    )

    assert result == {"results": [{"id": "memory:1"}]}
    call = stub.payloads[2]
    arguments = call["params"]["arguments"]
    assert arguments["query"] == "relay decisions"
    assert arguments["space"] == service.space
