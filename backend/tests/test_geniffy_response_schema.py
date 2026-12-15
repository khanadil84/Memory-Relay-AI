"""Regression tests built from the real Geniffy MCP response schema.

Captured live against ``https://api.geniffy.com/mcp`` (space
``team_memory_relay_ai``) on 2026-12-14.

Observed contract
-----------------
``remember`` -> ``{"source": {"id", "title", "status"}, "message"}``
``search``   -> ``{"results": [{id, title, url, text, about, kind, said_at,
                learned_at, status, source}]}``   **``results``, not ``matches``**
``fetch``    -> ``{"id", "title", "text", "url", "metadata"}`` where ``text``
                is ``A note added to Geniffy, "<title>": N memories learned
                from it.\\n\\nWhat it said:\\n\\n<note body>``, and ``metadata``
                carries ``{kind, status, facts, added_at, added_by,
                file_name, error, chars, offset, next}``.

Geniffy's own secret scrubber rewrites ``token=<value>`` / ``token: <value>``
in everything it returns (``token=[redacted]``), so a note saved with a
``token=`` assignment can never be compared verbatim. A bare marker survives.

Geniffy also canonicalises note text on write (live probes, 2026-12-14):
CRLF becomes LF, every line is trimmed, whitespace runs inside a line
collapse to a single space, blank-line runs collapse to one, and leading /
trailing blank lines are removed. Markdown, unicode, case and escapes are
untouched, and the transform is idempotent. A note must be saved in that
canonical form (``geniffy_canonical``) for the byte-for-byte comparison to
hold; comparison itself stays strict.
"""

import asyncio

import pytest

from backend.app.database import mission_store
from backend.app.services.autonomy_service import AutonomyService
from backend.app.services.mission_engine import (
    MissionEngine,
    first_divergence,
    geniffy_canonical,
    note_body,
    result_records,
    result_texts,
)
from backend.app.services.ollama_service import MissionPlan, PlanStep
from backend.app.services.tool_registry import describe_shape, scrub_secrets

# ---------------------------------------------------------------------------
# Live-captured payloads
# ---------------------------------------------------------------------------

LIVE_REMEMBER = {
    "source": {
        "id": "source:7da5431ea2c04a33b48a00f919e05146",
        "title": "Probe MR-PROBE-13332D7742",
        "status": "reading",
    },
    "message": (
        "Saved. Geniffy is reading it now, and its facts can be found as "
        "soon as they are learned."
    ),
}

LIVE_SEARCH = {
    "results": [
        {
            "id": "memory:11935",
            "title": (
                "The Geniffy persistent memory round-trip test used the "
                "ai_reason tool (14 December 2026)."
            ),
            "url": "https://geniffy.com/app/memories?focus=11935",
            "text": (
                "The Geniffy persistent memory round-trip test used the "
                "ai_reason tool (14 December 2026)."
            ),
            "about": "Geniffy persistent memory round-trip test",
            "kind": "plan",
            "said_at": "2026-12-14T12:35:56.529553+00:00",
            "learned_at": "2026-12-14T12:36:07.704974+00:00",
            "status": "current",
            "source": {
                "id": "source:18300195e66543fbb424db3f1cae216e",
                "kind": "note",
                "title": "Memory Relay reflection",
                "url": None,
            },
        },
        {
            "id": "source:7da5431ea2c04a33b48a00f919e05146",
            "title": "Probe MR-PROBE-13332D7742",
            "url": "https://geniffy.com/app/sources",
            "text": (
                "[2026-12-14T13:57:16.094456+00:00] The user: Probe "
                "MR-PROBE-13332D7742 [2026-12-14T13:57:16.094456+00:00] "
                "The user: [MEMORY RELAY PROBE] token=[redacted] mission=live"
            ),
            "about": None,
            "kind": None,
            "said_at": None,
            "learned_at": None,
            "status": "saved",
            "source": {
                "id": "source:7da5431ea2c04a33b48a00f919e05146",
                "kind": "note",
                "title": "Probe MR-PROBE-13332D7742",
                "url": None,
            },
        },
    ]
}

LIVE_FETCH = {
    "id": "source:7da5431ea2c04a33b48a00f919e05146",
    "title": "Probe MR-PROBE-13332D7742",
    "text": (
        'A note added to Geniffy, "Probe MR-PROBE-13332D7742": 0 memories '
        "learned from it.\n\nWhat it said:\n\nProbe MR-PROBE-13332D7742\n\n"
        "[MEMORY RELAY PROBE] token=[redacted] mission=live schema probe"
    ),
    "url": "https://geniffy.com/app/sources",
    "metadata": {
        "kind": "note",
        "status": "learned",
        "facts": 0,
        "added_at": "2026-12-14T13:57:16.086105+00:00",
        "added_by": "mcp",
        "file_name": None,
        "error": None,
        "chars": 90,
        "offset": 0,
        "next": None,
    },
}


class LiveGeniffy:
    """Geniffy double that reproduces the live schema, scrubber and
    canonicalisation behaviour."""

    def __init__(
        self,
        scrub_token: bool = True,
        supports_fetch: bool = True,
        normalize: bool = True,
    ):
        self.scrub_token = scrub_token
        self.supports_fetch = supports_fetch
        self.normalize = normalize
        self.notes: dict[str, str] = {}
        self.titles: dict[str, str] = {}
        self.calls: list[tuple[str, dict]] = []
        self.seq = 0

    @staticmethod
    def _scrub(text: str) -> str:
        # Geniffy's own behaviour: ``token=<value>`` / ``token: <value>``
        # come back as ``token=[redacted]``. A bare "token" word is not a
        # credential and the surrounding text must survive untouched.
        out, pos = [], 0
        lowered = text
        while True:
            idx = lowered.find("token", pos)
            if idx == -1:
                break
            rest = lowered[idx:]
            for sep in ("=", ": "):
                if rest.startswith("token" + sep):
                    end = rest.find(" ", len("token" + sep))
                    value = (
                        rest[len("token" + sep):]
                        if end == -1
                        else rest[len("token" + sep):end]
                    )
                    out.append(lowered[pos:idx])
                    out.append(f"token{sep}[redacted]")
                    pos = idx + len("token" + sep) + len(value)
                    break
            else:
                # Not a credential assignment: keep everything up to and
                # including the bare word, then keep scanning.
                out.append(lowered[pos:idx + 5])
                pos = idx + 5
                continue
            break
        out.append(lowered[pos:])
        return "".join(out)

    async def call_tool(self, name: str, arguments: dict):
        self.calls.append((name, dict(arguments)))

        if name == "remember":
            body = arguments.get("text", "")
            if self.scrub_token:
                body = self._scrub(body)
            if self.normalize:
                # Live Geniffy rewrites note text on write.
                body = geniffy_canonical(body)
            self.seq += 1
            sid = f"source:live{self.seq:04d}"
            self.notes[sid] = body
            self.titles[sid] = arguments.get("title") or f"note {self.seq}"
            return {
                "source": {"id": sid, "title": self.titles[sid], "status": "reading"},
                "message": (
                    "Saved. Geniffy is reading it now, and its facts can be "
                    "found as soon as they are learned."
                ),
            }

        if name == "search":
            results = [
                {
                    "id": "memory:11935",
                    "title": "An older related memory.",
                    "url": "https://geniffy.com/app/memories?focus=11935",
                    "text": "An older related memory.",
                    "about": "older",
                    "kind": "plan",
                    "said_at": "2026-12-14T12:35:56.529553+00:00",
                    "learned_at": "2026-12-14T12:36:07.704974+00:00",
                    "status": "current",
                    "source": {
                        "id": "source:older",
                        "kind": "note",
                        "title": "older",
                        "url": None,
                    },
                }
            ]
            for sid, text in self.notes.items():
                results.append({
                    "id": sid,
                    "title": self.titles[sid],
                    "url": "https://geniffy.com/app/sources",
                    # live search returns a timestamped, truncated rendition
                    "text": f"[2026-12-14T13:57:16+00:00] The user: {text}"[:180],
                    "about": None,
                    "kind": None,
                    "said_at": None,
                    "learned_at": None,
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
            if not self.supports_fetch:
                raise RuntimeError("Unknown tool: fetch")
            sid = str(arguments.get("id") or "")
            if sid not in self.notes:
                raise RuntimeError(f"Geniffy source not found: {sid}")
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
                    "added_at": "2026-12-14T13:57:16.086105+00:00",
                    "added_by": "mcp",
                    "file_name": None,
                    "error": None,
                    "chars": len(body),
                    "offset": 0,
                    "next": None,
                },
            }

        raise RuntimeError(f"Unsupported Geniffy tool '{name}'.")


def build(tmp_path, monkeypatch, geniffy):
    monkeypatch.setattr(mission_store, "DB_PATH", tmp_path / "missions.db")
    service = AutonomyService()
    engine = MissionEngine(
        autonomy=service,
        geniffy=geniffy,
        ollama=_NoPlanner(),
    )
    return service, engine


class _NoPlanner:
    async def create_plan(self, task, requirements=None):
        return MissionPlan(mission=task, steps=[
            PlanStep(id="x", agent="A", action="a", tool="ai_reason")
        ])

    async def complete(self, action, context=None, num_predict=512):
        return "ok"


# ---------------------------------------------------------------------------
# Schema parsing
# ---------------------------------------------------------------------------


def test_live_search_uses_results_not_matches():
    # The exact production bug: the code read ``matches`` and got None.
    assert "matches" not in LIVE_SEARCH
    assert "results" in LIVE_SEARCH

    records = result_records(LIVE_SEARCH)
    assert len(records) == 2
    texts = result_texts(LIVE_SEARCH)
    assert any("ai_reason tool" in text for text in texts)
    assert any("token=[redacted]" in text for text in texts)


def test_live_search_finds_the_saved_source_by_id():
    source_id = LIVE_REMEMBER["source"]["id"]
    assert any(
        record["id"] == source_id for record in result_records(LIVE_SEARCH)
    )


def test_live_fetch_shape_extracts_the_note_body():
    body = note_body(LIVE_FETCH["text"])
    assert body.startswith("Probe MR-PROBE-13332D7742")
    assert "[MEMORY RELAY PROBE]" in body
    assert LIVE_FETCH["metadata"]["next"] is None

    texts = result_texts(LIVE_FETCH)
    assert any("[MEMORY RELAY PROBE]" in text for text in texts)


def test_live_remember_shape_yields_the_source_id():
    assert LIVE_REMEMBER["source"]["id"].startswith("source:")
    assert LIVE_REMEMBER["source"]["status"] == "reading"
    assert "learned" in LIVE_REMEMBER["message"]


def test_describe_shape_redacts_secrets():
    shape = describe_shape({
        "results": [{"id": "memory:1", "api_key": "sk-secret", "text": "hi"}],
        "token": "super-secret",
    })
    assert "sk-secret" not in shape
    assert "super-secret" not in shape
    assert "[redacted]" in shape
    assert "results" in shape and "memory:1" in shape


def test_scrub_secrets_hides_credential_assignments():
    text = "use api_key=sk-live-123 and token=abc.def then ok"
    cleaned = scrub_secrets(text)
    assert "sk-live-123" not in cleaned
    assert "abc.def" not in cleaned
    assert "[redacted]" in cleaned


# ---------------------------------------------------------------------------
# End-to-end round trip against the live schema
# ---------------------------------------------------------------------------


def run_round_trip(tmp_path, monkeypatch, geniffy, task):
    service, engine = build(tmp_path, monkeypatch, geniffy)
    return asyncio.run(engine._memory_round_trip({"task": task}, task))


def test_live_schema_round_trip_passes_with_marker_format(tmp_path, monkeypatch):
    geniffy = LiveGeniffy()
    task = "MEMORY RELAY AI verify MR-ROUNDTRIP-20261214-1802"
    trip = run_round_trip(tmp_path, monkeypatch, geniffy, task)["round_trip"]

    assert trip["token"] == "MR-ROUNDTRIP-20261214-1802"
    assert trip["save_ok"] is True
    assert trip["retrieve_ok"] is True
    assert trip["source_id"].startswith("source:")
    assert trip["search_hit"] is True
    assert trip["token_found"] is True, trip["note_body"]
    assert trip["content_match"] is True, trip["note_body"]
    assert trip["match"] is True

    # The note body we compare against is the fetched one, not a search echo.
    assert trip["saved_text"] in trip["note_body"]
    assert trip["inspection_source"] == "fetch_note_body"
    assert trip["shapes"]["fetch"].startswith("{id:")

    tools = [name for name, _ in geniffy.calls]
    assert tools == ["search", "remember", "search", "fetch"]


def test_token_assignment_format_cannot_pass_exact_comparison(
    tmp_path, monkeypatch,
):
    """Geniffy rewrites ``token=<value>``, so verbatim comparison must fail."""
    geniffy = LiveGeniffy(scrub_token=True)
    service, engine = build(tmp_path, monkeypatch, geniffy)
    saved = "[MEMORY RELAY ROUND TRIP] token=MR-ROUNDTRIP-20261214-1802 x"

    note = asyncio.run(
        geniffy.call_tool("remember", {"text": saved, "title": "t"})
    )
    fetched = asyncio.run(
        geniffy.call_tool("fetch", {"id": note["source"]["id"]})
    )
    body = note_body(fetched["text"])

    assert "token=[redacted]" in body
    assert "MR-ROUNDTRIP-20261214-1802" not in body
    assert saved not in body, "a scrubbed note can never match verbatim"


def test_missing_fetch_tool_fails_the_round_trip(tmp_path, monkeypatch):
    geniffy = LiveGeniffy(supports_fetch=False)
    service, engine = build(tmp_path, monkeypatch, geniffy)

    with pytest.raises(RuntimeError, match="fetch"):
        asyncio.run(
            engine._memory_round_trip({"task": "MR-ROUNDTRIP-1-2"}, "x")
        )


def test_remember_without_source_id_fails_the_round_trip(tmp_path, monkeypatch):
    class NoSource(LiveGeniffy):
        async def call_tool(self, name, arguments):
            if name == "remember":
                self.calls.append((name, dict(arguments)))
                return {"message": "Saved."}
            return await super().call_tool(name, arguments)

    service, engine = build(tmp_path, monkeypatch, NoSource())
    with pytest.raises(RuntimeError, match="source id"):
        asyncio.run(engine._memory_round_trip({"task": "x"}, "x"))


def test_verification_rejects_unmatched_live_round_trip(tmp_path, monkeypatch):
    geniffy = LiveGeniffy(scrub_token=True)
    service, engine = build(tmp_path, monkeypatch, geniffy)

    run = service.create_run(task="Blocked mission", requires_approval=True)
    run_id = run["run_id"]
    service.begin_execution(run_id)

    # Simulate a plan that saved a token= assignment (the old format).
    note = asyncio.run(
        geniffy.call_tool(
            "remember",
            {
                "text": "[MEMORY RELAY ROUND TRIP] token=MR-ROUNDTRIP-20261214-1802 m",
                "title": "Memory Relay round trip MR-ROUNDTRIP-20261214-1802",
            },
        )
    )
    source_id = note["source"]["id"]
    fetched = asyncio.run(geniffy.call_tool("fetch", {"id": source_id}))
    body = note_body(fetched["text"])
    saved_text = "[MEMORY RELAY ROUND TRIP] token=MR-ROUNDTRIP-20261214-1802 m"

    service.set_field(run_id, "task_plan", [{
        "task_id": 1,
        "id": "rt",
        "agent": "Librarian",
        "action": "prove persistence",
        "tool": "memory_round_trip",
        "status": "completed",
        "result": {
            "tool": "memory_round_trip",
            "input": "memory_round_trip({})",
            "output": "recorded",
            "round_trip": {
                "token": "MR-ROUNDTRIP-20261214-1802",
                "save_ok": True,
                "retrieve_ok": True,
                "token_found": "MR-ROUNDTRIP-20261214-1802" in body,
                "content_match": saved_text in body,
                "match": saved_text in body,
                "retrieved_count": 1,
                "inspection_source": "fetch_note_body",
            },
        },
        "error": None,
    }])
    service.record_tool_call(run_id, {
        "tool": "memory_round_trip",
        "input": "memory_round_trip({})",
        "status": "ok",
        "output": "recorded",
        "task_id": 1,
    })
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
    assert "memory_round_trip_verified" in failed


# ---------------------------------------------------------------------------
# Geniffy note-text canonicalisation (live probes, 2026-12-14)
# ---------------------------------------------------------------------------

# Each pair was captured live: what was sent to ``remember`` vs what
# ``fetch`` handed back as the note body.
CANONICAL_CASES = [
    # the exact failure of run 45a20626: a list-indented line
    (
        "line one\n   line two indented\nline three",
        "line one\nline two indented\nline three",
    ),
    ("   leading spaces at start", "leading spaces at start"),
    (
        "line with trailing spaces   \nnext line  \n",
        "line with trailing spaces\nnext line",
    ),
    (
        "line one\n\ttab indented line\nline three",
        "line one\ntab indented line\nline three",
    ),
    ("line one\n\n\nline two", "line one\n\nline two"),
    (
        "one\n  two spaces\n    four spaces\n no space",
        "one\ntwo spaces\nfour spaces\nno space",
    ),
    ("line one\r\nline two\r\n", "line one\nline two"),
    ("word    spaced\nnext", "word spaced\nnext"),
    ("a\u00a0b\nc", "a b\nc"),          # NBSP becomes a plain space
    ("a  b", "a b"),
    ("a\tb", "a b"),
    ("x\n\n\n\n\ny", "x\n\ny"),
    ("x\n   \ny", "x\n\ny"),
    ("\n\nx", "x"),
    ("a     b\t\tc   d", "a b c d"),
    # NOT rewritten by Geniffy: markdown, case, unicode and escapes survive
    ("# Head\ntext", "# Head\ntext"),
    ("**bold** and *em* and `code` text", "**bold** and *em* and `code` text"),
    ("- bullet\n- bullet2", "- bullet\n- bullet2"),
    ("MiXeD Case Text", "MiXeD Case Text"),
    (
        "caf\u00e9 na\u00efve \u2013 em\u2014dash \u2026 done",
        "caf\u00e9 na\u00efve \u2013 em\u2014dash \u2026 done",
    ),
]


@pytest.mark.parametrize("raw,expected", CANONICAL_CASES)
def test_geniffy_canonical_matches_live_normalisation(raw, expected):
    assert geniffy_canonical(raw) == expected


def test_geniffy_canonical_is_a_fixed_point():
    # Whatever Geniffy returns must survive being saved again unchanged,
    # otherwise the round trip could never stabilise on exact equality.
    for raw, _ in CANONICAL_CASES:
        once = geniffy_canonical(raw)
        assert geniffy_canonical(once) == once


def test_first_divergence_pinpoints_the_difference():
    index, expected_snippet, actual_snippet = first_divergence(
        "abc   def", "abcdef",
    )
    assert index == 3
    assert expected_snippet == "   def"
    assert actual_snippet == "def"

    same_index, same_expected, same_actual = first_divergence("abc", "abc")
    assert same_index == 3
    assert same_expected == ""
    assert same_actual == ""


# The exact task of failed run 45a20626-a1e0-492e-91c2-4167e4402082. Its
# list indentation was stripped by Geniffy on write, so the old substring
# comparison failed (saved 679 chars vs retrieved 676; the only difference
# was the three spaces before "MEMORY RELAY LIVE TEST").
FAILED_MISSION_TASK = (
    "Perform a live Geniffy persistent memory round-trip verification.\n"
    "\n"
    "1. Search Geniffy for existing MEMORY RELAY AI memories.\n"
    "2. Save this exact text:\n"
    "   MEMORY RELAY LIVE TEST \u2014 MR-VERIFY-20261214 \u2014 Memory Relay AI "
    "successfully stored this test record.\n"
    "3. Search for the exact token MR-VERIFY-20261214.\n"
    "4. Retrieve the saved memory.\n"
    "5. Compare the retrieved text with the original saved text verbatim.\n"
    "6. Record actual tool calls and outputs.\n"
    "7. Run critical verification.\n"
    "8. If verified, prepare reflection and handoff.\n"
    "9. Stop at operator approval.\n"
    "10. Never fabricate evidence or mark a failed check as successful."
)


def test_failed_indentation_mission_now_round_trips(tmp_path, monkeypatch):
    """Run 45a20626 end to end: saving canonical text makes the round trip
    byte-exact without loosening the comparison."""
    geniffy = LiveGeniffy()
    trip = run_round_trip(
        tmp_path, monkeypatch, geniffy, FAILED_MISSION_TASK,
    )["round_trip"]

    assert trip["canonicalized"] is True
    # What we sent, what the evidence claims, and what came back are the
    # same bytes.
    remember_args = [
        args for name, args in geniffy.calls if name == "remember"
    ][0]
    assert remember_args["text"] == trip["saved_text"]
    assert trip["saved_text"] == trip["note_body"]
    assert trip["token_found"] is True, trip["note_body"]
    assert trip["content_match"] is True, trip["note_body"]
    assert trip["match"] is True

    # The three-space indent that broke run 45a20626 is gone on both sides.
    assert "   MEMORY RELAY LIVE TEST" not in trip["note_body"]
    assert "\nMEMORY RELAY LIVE TEST" in trip["note_body"]

    # The old comparison against the raw requested text still fails, which
    # is exactly why run 45a20626 was blocked.
    raw_text = (
        f"[MEMORY RELAY ROUND TRIP] marker {trip['token']} "
        f"mission={FAILED_MISSION_TASK}"
    )
    assert raw_text != trip["saved_text"]
    assert raw_text not in trip["note_body"]


def test_unmodelled_write_transform_still_fails_strict_comparison(
    tmp_path, monkeypatch,
):
    """The fix canonicalises what we SEND, never what we COMPARE against.

    A Geniffy-side transform outside our model must still fail the
    byte-for-byte check, fail critical verification and keep approval shut.
    """

    class FooterGeniffy(LiveGeniffy):
        async def call_tool(self, name, arguments):
            if name == "remember":
                arguments = dict(arguments)
                arguments["text"] = (
                    str(arguments.get("text") or "") + "\ngenerated footer"
                )
            return await super().call_tool(name, arguments)

    geniffy = FooterGeniffy()
    service, engine = build(tmp_path, monkeypatch, geniffy)
    trip = asyncio.run(
        engine._memory_round_trip(
            {"task": "MR-ROUNDTRIP-20261214-9999"}, "x",
        )
    )["round_trip"]

    assert trip["token_found"] is True, trip["note_body"]
    assert trip["content_match"] is False
    assert trip["match"] is False
    assert trip["divergence_index"] == len(trip["saved_text"])
    assert "generated footer" in trip["divergence_actual"]

    run = service.create_run(task="Blocked mission", requires_approval=True)
    run_id = run["run_id"]
    service.begin_execution(run_id)
    service.set_field(run_id, "task_plan", [{
        "task_id": 1,
        "id": "rt",
        "agent": "Librarian",
        "action": "prove persistence",
        "tool": "memory_round_trip",
        "status": "completed",
        "result": {
            "tool": "memory_round_trip",
            "input": "memory_round_trip({})",
            "output": "recorded",
            "round_trip": trip,
        },
        "error": None,
    }])
    service.record_tool_call(run_id, {
        "tool": "memory_round_trip",
        "input": "memory_round_trip({})",
        "status": "ok",
        "output": "recorded",
        "task_id": 1,
    })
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
    assert "memory_round_trip_verified" in failed

    with pytest.raises(ValueError, match="not awaiting approval"):
        service.approve_run(run_id)
