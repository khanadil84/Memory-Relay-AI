from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from backend.app.services.autonomy_service import AutonomyService
from backend.app.services.geniffy_service import GeniffyService
from backend.app.services.ollama_service import OllamaService, PlanStep
from backend.app.services.tool_registry import (
    SUPPORTED_TOOLS,
    UnknownToolError,
    UnsupportedToolError,
    describe_shape,
    require_supported,
    scrub_secrets,
    summarize_input,
    summarize_output,
)

MAX_TEXT = 4000
MEMORY_LIMIT = 5

PHASES = {
    1: ("memory_retrieval", "Retrieve relevant shared memory"),
    2: ("planning", "Analyze task and create execution plan"),
    3: ("execution", "Execute task steps"),
    4: ("verification", "Verify execution results"),
    5: ("reflection", "Reflect on outcomes and record learning"),
    6: ("handoff", "Prepare continuation handoff"),
}

EXTERNAL_ACTION = re.compile(
    r"\b("
    r"deploy(?:s|ed|ing)?|push(?:es|ed|ing)?|commit(?:s|ted|ting)?|"
    r"merge(?:s|d)?|send(?:s|ing)?|email(?:s|ed)?|ssh|scp|rsync|"
    r"install(?:s|ed|ing)?|uninstall|npm|yarn|"
    r"restart(?:s|ed)?|shutdown|reboot|format|"
    r"delete(?:s|d)?|remove(?:s|d)?|erase|"
    r"upload(?:s|ed|ing)?|download(?:s|ed|ing)?|publish(?:es|ed)?|submit|"
    r"click(?:s|ed)?|scrape(?:s|d)?|browse|open url|http request|api call|"
    r"create file|write file|read file|edit file|save file|delete file|"
    r"git push|git commit|git clone|git checkout"
    r")\b",
    re.IGNORECASE,
)

NOTE_PREFIX = re.compile(
    r"^\s*("
    r"remember|note|record|summariz|summaris|document|list|describe|"
    r"explain|draft|capture|recall|analyz|analys|review|outline|summarize|"
    r"summarise|think|consider|propose|suggest"
    r")\b",
    re.IGNORECASE,
)


class MissionConflictError(Exception):
    """The mission is already executing or cannot be started right now."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


logger = logging.getLogger("memory_relay.mission_engine")


def _log_shape(tool: str, payload: Any) -> None:
    """Log where a value lives in an integration response, redacted."""
    logger.info("Geniffy %s response: %s", tool, describe_shape(payload))


def _text(value: Any, limit: int = MAX_TEXT) -> str:
    try:
        text = json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        text = str(value)
    if len(text) > limit:
        return text[:limit] + " ...[truncated]"
    return text


def _safe(value: Any) -> Any:
    try:
        return json.loads(json.dumps(value, ensure_ascii=False, default=str))
    except (TypeError, ValueError):
        return {"raw": str(value)}


def _clip(value: str, limit: int = 160) -> str:
    value = " ".join(str(value).split())
    return value if len(value) <= limit else value[:limit] + "..."


# Geniffy's live MCP ``search`` tool rejects queries longer than 2000
# characters ("query is too long: at most 2000 characters") and empty
# queries ("query is required. See the tool's input schema."). Mission
# prompts routinely reach that cap, so every search query is built from
# a concise, single-line intent instead of the raw task text.
SEARCH_QUERY_MAX_CHARS = 300


def search_intent(text: Any) -> str:
    """Concise, Geniffy-safe search query derived from free text.

    Collapses all whitespace to single spaces, drops a leading markdown
    heading marker and caps the result at SEARCH_QUERY_MAX_CHARS
    (including the trailing "..."). Returns "" when nothing searchable
    remains. Never truncates into an empty string.
    """
    collapsed = " ".join(str(text or "").split())
    collapsed = re.sub(r"^#{1,6}\s+", "", collapsed)
    if len(collapsed) <= SEARCH_QUERY_MAX_CHARS:
        return collapsed
    return collapsed[: SEARCH_QUERY_MAX_CHARS - 3].rstrip() + "..."


def require_search_query(*candidates: Any) -> str:
    """First non-empty sanitized query, or an honest refusal.

    Empty queries must fail the mission before any Geniffy call: Geniffy
    would reject them anyway, and silently substituting a different
    query would fabricate retrieval results.
    """
    for candidate in candidates:
        intent = search_intent(candidate)
        if intent:
            return intent
    raise ValueError(
        "memory_search query is empty after sanitization; refusing to "
        "call Geniffy."
    )


def _count_by(records: list[dict[str, Any]], key: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for record in records:
        name = str(record.get(key) or "unknown")
        counts[name] = counts.get(name, 0) + 1
    return counts


# Tools that read or write persistent memory through Geniffy MCP.
READ_TOOLS = frozenset({"memory_search", "memory_round_trip"})
WRITE_TOOLS = frozenset({"memory_remember", "memory_round_trip"})

# Intent markers: a mission talking about these topics must really touch
# persistent memory instead of narrating about it with ai_reason.
MEMORY_INTENT = re.compile(
    r"\b(memory|memories|recall|remember|persist(?:ed|ent|ence|ing)?|store|"
    r"storage|checkpoint|relay|handoff|round[\s_-]?trip|retrieve|retrieval|"
    r"search|write|saved|saving|context)\b",
    re.IGNORECASE,
)

# Explicit round-trip tokens the operator asked the mission to prove, e.g.
# "MR-ROUNDTRIP-20261214-1802" or "token=abc123".
TOKEN_RE = re.compile(
    r"\bMR-ROUNDTRIP-\d+-\d+\b|\btoken\s*[=:]\s*([A-Za-z0-9._-]+)",
    re.IGNORECASE,
)


def requires_memory_search(task: str, steps: Any) -> bool:
    """True when the mission talks about memory but plans no memory read."""
    tools = {str(getattr(step, "tool", step)) for step in steps}
    return bool(MEMORY_INTENT.search(task or "")) and not (tools & READ_TOOLS)


def round_trip_token(run: dict[str, Any], action: str = "") -> str:
    """Token to persist: the one the operator named, else a unique one."""
    for source in (str(run.get("task") or ""), str(action or "")):
        match = TOKEN_RE.search(source)
        if match:
            return match.group(1) or match.group(0)
    return f"relay-rt-{uuid4().hex[:12]}"


def _search_action(task: str) -> str:
    return f"search persistent memory for {search_intent(task)}"


def _round_trip_action(task: str) -> str:
    return (
        f"search persistent memory for {search_intent(task)}, save a uniquely "
        f"identifiable memory and read it back to prove persistence"
    )


def _collect_texts(payload: Any) -> list[str]:
    """Gather every human-readable string from a Geniffy response."""
    found: list[str] = []
    if isinstance(payload, str):
        if payload.strip():
            found.append(payload)
        return found
    if isinstance(payload, dict):
        for key, value in payload.items():
            if isinstance(value, str) and key.lower() in {
                "text",
                "content",
                "value",
                "memory",
                "body",
                "title",
            }:
                if value.strip():
                    found.append(value)
            else:
                found.extend(_collect_texts(value))
        return found
    if isinstance(payload, list):
        for item in payload:
            found.extend(_collect_texts(item))
    return found


# Container keys Geniffy (and our test doubles) may use for a result list.
RESULT_LIST_KEYS = ("results", "matches", "memories", "items", "records")

# Geniffy wraps a saved note as: "...What it said:\n\n<body>"
NOTE_BODY_MARKER = "What it said:\n\n"

# Safety valve when a note is served in pages.
MAX_FETCH_PAGES = 8


def result_records(payload: Any) -> list[Any]:
    """Pull the result list out of a Geniffy or MCP ``tools/call`` response.

    Live Geniffy ``search`` returns ``{"results": [...]}``; the MCP envelope
    uses ``{"content": [{"type": "text", ...}]}``; ``fetch``/``remember``
    return a single record at the top level.
    """
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        return []
    for key in RESULT_LIST_KEYS:
        value = payload.get(key)
        if isinstance(value, list):
            return value
    content = payload.get("content")
    if isinstance(content, list):
        return content
    if any(key in payload for key in ("id", "text", "title")):
        return [payload]
    return []


def result_texts(payload: Any) -> list[str]:
    """Every readable string a response actually carries."""
    records = result_records(payload)
    if not records:
        return _collect_texts(payload)
    found: list[str] = []
    for record in records:
        found.extend(_collect_texts(record))
    return found


def note_body(text: str) -> str:
    """The saved note itself, stripped of Geniffy's fetch wrapper."""
    index = text.find(NOTE_BODY_MARKER)
    if index == -1:
        return text
    body = text[index + len(NOTE_BODY_MARKER):]
    return body.strip("\n") or text


def geniffy_canonical(text: str) -> str:
    """The exact form Geniffy stores and returns note text in.

    Live probes against the Geniffy MCP (2026-12-14) show every note is
    canonicalised on write:

    * ``\\r\\n`` / ``\\r`` become ``\\n``
    * each line is trimmed and every run of whitespace inside it (spaces,
      tabs, NBSP, ...) collapses to a single space
    * whitespace-only lines become empty and runs of blank lines collapse
      to at most one
    * leading and trailing blank lines are removed

    Markdown, unicode, case and escapes are left untouched, and the
    transform is idempotent: text Geniffy returns is byte-identical when
    saved again. Saving notes already in this form makes the round trip
    byte-exact, so verification can keep comparing strictly.
    """
    unified = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [" ".join(line.split()) for line in unified.split("\n")]
    out: list[str] = []
    for line in lines:
        if line == "" and out and out[-1] == "":
            continue
        out.append(line)
    while out and out[0] == "":
        out.pop(0)
    while out and out[-1] == "":
        out.pop()
    return "\n".join(out)


def first_divergence(expected: str, actual: str) -> tuple[int, str, str]:
    """Where two strings stop matching, with short snippets for diagnostics.

    Both inputs are credential-scrubbed note text, so the snippets are safe
    to log and store in evidence.
    """
    index = 0
    limit = min(len(expected), len(actual))
    while index < limit and expected[index] == actual[index]:
        index += 1
    return index, expected[index:index + 40], actual[index:index + 40]


def _snapshot(run: dict[str, Any]) -> dict[str, Any]:
    return json.loads(json.dumps(run, ensure_ascii=False, default=str))


def _check(name: str, severity: str, passed: Any, detail: str) -> dict[str, Any]:
    return {
        "name": name,
        "severity": severity,
        "passed": bool(passed),
        "detail": detail,
    }


class MissionEngine:
    """Autonomous, asynchronous mission execution with honest outcomes.

    The engine only performs actions through tools this backend really
    integrates: Geniffy (persistent memory) and Ollama (local model).
    Anything else is reported as a failure instead of being simulated.
    """

    def __init__(
        self,
        autonomy: AutonomyService,
        geniffy: GeniffyService,
        ollama: OllamaService,
    ) -> None:
        self.autonomy = autonomy
        self.geniffy = geniffy
        self.ollama = ollama
        self.tasks: dict[str, asyncio.Task] = {}

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def start(self, run_id: str) -> dict[str, Any]:
        run = self.autonomy.get_run(run_id)
        if run is None:
            raise ValueError("Autonomy run not found.")

        existing = self.tasks.get(run_id)
        if existing is not None and not existing.done():
            raise MissionConflictError("Mission is already executing.")
        if run["status"] == "running":
            if self.autonomy.is_stale(run_id):
                raise MissionConflictError(
                    "Mission is stuck in 'running' with no executor attached. "
                    "Recover it first with POST /api/autonomy/runs/"
                    f"{run_id}/recover."
                )
            raise MissionConflictError("Mission is already executing.")

        self.autonomy.begin_execution(run_id)

        loop = asyncio.get_running_loop()
        self.tasks[run_id] = loop.create_task(self._guard(run_id))
        started = self.autonomy.get_run(run_id)
        return _snapshot(started) if started else run

    async def _guard(self, run_id: str) -> None:
        try:
            await self.execute(run_id)
        except asyncio.CancelledError:
            # Shutdown interrupted the mission: leave an honest non-terminal
            # record instead of pretending the mission finished.
            run = self.autonomy.get_run(run_id)
            if run is not None and run["status"] == "running":
                self.autonomy.log_event(
                    run_id,
                    "Mission interrupted while the backend was shutting down.",
                    level="warning",
                )
                self.autonomy.set_status(run_id, "recovery_required")
                self.autonomy.set_field(run_id, "phase", "recovery_required")
                self.autonomy.set_field(run_id, "finished_at", _now())
            raise
        except Exception as exc:  # pragma: no cover - defensive net
            run = self.autonomy.get_run(run_id)
            if run and run["status"] == "running":
                self.autonomy.log_event(
                    run_id,
                    f"Mission aborted unexpectedly: {exc}",
                    level="error",
                )
                self.autonomy.set_status(run_id, "recovery_required")
                self.autonomy.set_field(run_id, "finished_at", _now())
        finally:
            # Always give the lock back, even when the mission failed or the
            # task was cancelled, so a crashed run can never block new work.
            self.autonomy.release_execution(run_id)

    async def shutdown(self) -> None:
        pending = [task for task in self.tasks.values() if not task.done()]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

        # Belt and braces: if a cancelled task never got the chance to run its
        # cleanup, release the lease here so no run is left claiming to execute.
        for run_id in list(self.autonomy.active_runs):
            run = self.autonomy.get_run(run_id)
            if run is not None and run["status"] == "running":
                self.autonomy.log_event(
                    run_id,
                    "Mission interrupted while the backend was shutting down.",
                    level="warning",
                )
                self.autonomy.set_status(run_id, "recovery_required")
                self.autonomy.set_field(run_id, "phase", "recovery_required")
                self.autonomy.set_field(run_id, "finished_at", _now())
            self.autonomy.release_execution(run_id)
        self.tasks.clear()

    def is_executing(self, run_id: str) -> bool:
        task = self.tasks.get(run_id)
        return task is not None and not task.done()

    # ------------------------------------------------------------------
    # Execution
    # ------------------------------------------------------------------

    async def execute(self, run_id: str) -> str:
        run = self.autonomy.get_run(run_id)
        if run is None:
            raise ValueError("Autonomy run not found.")
        if run["status"] != "running":
            raise ValueError(
                f"Mission cannot execute from status '{run['status']}'."
            )

        for step_id in sorted(PHASES):
            phase, title = PHASES[step_id]
            self.autonomy.set_field(run_id, "phase", phase)
            self.autonomy.mark_step(run_id, step_id, "running")
            self.autonomy.log_event(
                run_id,
                f"Step {step_id}: {title}",
                step_id=step_id,
            )

            handler = {
                1: self._phase_memory,
                2: self._phase_plan,
                3: self._phase_execute,
                4: self._phase_verify,
                5: self._phase_reflect,
                6: self._phase_handoff,
            }[step_id]

            try:
                await handler(run_id)
            except Exception as exc:
                self.autonomy.mark_step(run_id, step_id, "failed")
                self.autonomy.log_event(
                    run_id,
                    f"Step {step_id} failed: {exc}",
                    level="error",
                    step_id=step_id,
                )
                status = (
                    "verification_failed"
                    if step_id == 4
                    else "recovery_required"
                )
                self.autonomy.set_status(run_id, status)
                self.autonomy.set_field(run_id, "phase", status)
                self.autonomy.set_field(run_id, "finished_at", _now())
                return run_id

            self.autonomy.mark_step(run_id, step_id, "completed")
            self.autonomy.log_event(
                run_id,
                f"Step {step_id} completed: {title}",
                level="success",
                step_id=step_id,
            )

        final = self.autonomy.get_run(run_id) or {}
        verification = final.get("verification") or {}
        if not verification.get("verified"):
            # Belt and braces: a mission whose critical checks did not all
            # pass may never sit in the approval queue.
            failed = [
                check["name"]
                for check in verification.get("checks") or []
                if check.get("severity") == "critical" and not check.get("passed")
            ]
            self.autonomy.mark_step(run_id, 4, "failed")
            self.autonomy.log_event(
                run_id,
                "Mission blocked before approval: "
                + (", ".join(failed) or "verification did not run"),
                level="error",
                step_id=4,
            )
            self.autonomy.set_status(run_id, "verification_failed")
            self.autonomy.set_field(run_id, "phase", "verification_failed")
            self.autonomy.set_field(run_id, "finished_at", _now())
            return run_id

        self.autonomy.set_field(run_id, "phase", "awaiting_approval")
        self.autonomy.set_status(run_id, "awaiting_approval")
        self.autonomy.set_field(run_id, "finished_at", _now())
        self.autonomy.log_event(
            run_id,
            "Mission executed and verified. Awaiting operator approval.",
            level="success",
        )
        return run_id

    # ------------------------------------------------------------------
    # Phases
    # ------------------------------------------------------------------

    async def _phase_memory(self, run_id: str) -> None:
        run = self._require(run_id)
        query = require_search_query(run.get("task"))
        result = await self.geniffy.call_tool(
            "search",
            {"query": query, "limit": MEMORY_LIMIT},
        )
        self.autonomy.set_field(run_id, "memory_context", _safe(result))
        self.autonomy.log_event(
            run_id,
            "Retrieved persistent memory from Geniffy.",
            step_id=1,
        )

    async def _phase_plan(self, run_id: str) -> None:
        run = self._require(run_id)
        requirements = run.get("requested_steps") or []
        plan = await self.ollama.create_plan(
            run["task"],
            requirements or None,
        )

        steps = self._harden_plan(run["task"], list(plan.steps))
        added = len(steps) - len(plan.steps)
        if added:
            self.autonomy.log_event(
                run_id,
                f"Executor injected {added} real memory tool step(s): "
                "ai_reason may only plan or summarise, never substitute for "
                "tool execution.",
                step_id=2,
            )

        task_plan = []
        for index, step in enumerate(steps, start=1):
            task_plan.append({
                "task_id": index,
                "id": step.id,
                "agent": step.agent,
                "action": step.action,
                "tool": step.tool,
                "status": "pending",
                "result": None,
                "error": None,
            })

        self.autonomy.set_field(run_id, "mission_title", plan.mission)
        self.autonomy.set_field(run_id, "task_plan", task_plan)
        self.autonomy.log_event(
            run_id,
            f"Created execution plan with {len(task_plan)} task steps "
            f"({', '.join(sorted({str(s['tool']) for s in task_plan}))}).",
            step_id=2,
        )

    def _harden_plan(self, task: str, steps: list[PlanStep]) -> list[PlanStep]:
        """Make sure the plan really executes registered memory tools.

        The local model is free to plan, but it must not be able to reduce a
        persistent-memory mission to ai_reason narration. Any missing memory
        operation is added as a real step bound to a Geniffy MCP tool.
        """
        present = {str(step.tool) for step in steps}
        hardened: list[PlanStep] = []

        if requires_memory_search(task, steps):
            hardened.append(PlanStep(
                id="memory_search",
                agent="Librarian",
                action=_search_action(task),
                tool="memory_search",
            ))

        hardened.extend(steps)

        if "memory_round_trip" not in present:
            hardened.append(PlanStep(
                id="memory_round_trip",
                agent="Librarian",
                action=_round_trip_action(task),
                tool="memory_round_trip",
            ))

        return hardened

    async def _phase_execute(self, run_id: str) -> None:
        run = self._require(run_id)
        task_plan = run.get("task_plan") or []
        if not task_plan:
            raise RuntimeError("No executable task plan was produced.")

        for task_step in task_plan:
            task_id = task_step["task_id"]
            tool_name = str(task_step.get("tool") or "ai_reason")
            input_summary = summarize_input(
                tool_name,
                {"action": task_step.get("action")},
            )
            self.autonomy.update_task_step(run_id, task_id, status="running")

            try:
                evidence = await self._run_task_step(run, task_step)
            except Exception as exc:
                self.autonomy.update_task_step(
                    run_id,
                    task_id,
                    status="failed",
                    error=str(exc),
                )
                self.autonomy.record_tool_call(run_id, {
                    "tool": tool_name,
                    "input": input_summary,
                    "status": "failed",
                    "output": None,
                    "error": str(exc),
                    "task_id": task_id,
                })
                self.autonomy.log_event(
                    run_id,
                    f"Task step {task_id} failed: {exc}",
                    level="error",
                )
                raise RuntimeError(
                    f"Task step {task_id} ('{_clip(task_step.get('action', ''), 80)}')"
                    f" failed: {exc}"
                ) from exc

            self.autonomy.update_task_step(
                run_id,
                task_id,
                status="completed",
                result=evidence,
            )
            self.autonomy.record_tool_call(run_id, {
                "tool": evidence.get("tool", tool_name),
                "input": evidence.get("input") or input_summary,
                "status": "ok",
                "output": summarize_output(evidence.get("output")),
                "error": None,
                "task_id": task_id,
            })
            self.autonomy.log_event(
                run_id,
                f"Task step {task_id} completed via {evidence['tool']}.",
                level="success",
            )

    async def _run_task_step(
        self,
        run: dict[str, Any],
        task_step: dict[str, Any],
    ) -> dict[str, Any]:
        raw_tool = task_step.get("tool") or "ai_reason"
        action = (task_step.get("action") or "").strip()

        # Controlled registry: unknown tool names never reach an integration.
        tool = require_supported(raw_tool)

        if not action:
            raise UnsupportedToolError("Task step has no action to execute.")

        if not NOTE_PREFIX.match(action) and EXTERNAL_ACTION.search(action):
            raise UnsupportedToolError(
                "Action requires an external capability (files, git, servers, "
                "network, browser, mail) that is not integrated in this backend."
            )

        input_summary = summarize_input(tool, {"action": action})

        if tool == "memory_round_trip":
            evidence = await self._memory_round_trip(run, action)
            evidence["input"] = input_summary
            return evidence

        if tool == "memory_search":
            # The step action states this step's search intent, so it wins
            # over the mission-level task text; both are sanitized and
            # capped before they can reach Geniffy.
            query = require_search_query(action, run.get("task"))
            payload = await self.geniffy.call_tool(
                "search",
                {"query": query, "limit": MEMORY_LIMIT},
            )
            return {
                "tool": tool,
                "input": input_summary,
                "output": _text(payload),
            }

        if tool == "memory_remember":
            payload = await self.geniffy.call_tool(
                "remember",
                {"text": action, "title": "Mission step"},
            )
            return {
                "tool": tool,
                "input": input_summary,
                "output": _text(payload),
            }

        output = await self.ollama.complete(action, context=run["task"])
        if not output or not output.strip():
            raise RuntimeError("Ollama returned an empty result.")
        return {
            "tool": tool,
            "input": input_summary,
            "output": _clip(output, MAX_TEXT),
        }

    async def _memory_round_trip(
        self,
        run: dict[str, Any],
        action: str,
    ) -> dict[str, Any]:
        """Real Geniffy persistence round trip with comparable evidence.

        Sequence, matched to the live Geniffy MCP contract:

        1. ``search`` the mission (pre-existing context)
        2. ``remember`` a uniquely identifiable note, written in Geniffy's
           own canonical text form so nothing is rewritten on the way in
        3. ``search`` the exact token and locate the saved source
        4. ``fetch`` that source id - Geniffy documents it as returning
           "what it said in full, word for word"
        5. inspect the fetched note text (never an echoed query)
        6. compare it byte-for-byte against what we saved

        Any failure raises, so a step can never report a round trip that did
        not actually happen.
        """
        task = str(run.get("task") or action or "mission")
        token = round_trip_token(run, action)
        # NOTE: never use a ``token=`` assignment here. Geniffy's own
        # secret scrubber rewrites ``token=<value>`` to ``token=[redacted]``
        # in everything it hands back, which would make exact comparison
        # impossible even though the write succeeded.
        requested_text = scrub_secrets(
            f"[MEMORY RELAY ROUND TRIP] marker {token} mission={task}"
        )
        # Geniffy canonicalises note text on write: it strips indentation
        # and trailing whitespace, collapses whitespace runs and blank-line
        # runs (see geniffy_canonical). Send the note already in that exact
        # form so the round trip is byte-exact; the comparison below stays
        # strict against the text we actually sent.
        saved_text = geniffy_canonical(requested_text)
        title = f"Memory Relay round trip {token}"
        query = require_search_query(task)

        before = await self.geniffy.call_tool(
            "search",
            {"query": query, "limit": MEMORY_LIMIT},
        )
        _log_shape("search(pre)", before)

        saved = await self.geniffy.call_tool(
            "remember",
            {"text": saved_text, "title": title},
        )
        _log_shape("remember", saved)
        save_ok = True

        source_id = str(
            ((saved or {}).get("source") or {}).get("id") or ""
        )
        if not source_id:
            raise RuntimeError(
                "Geniffy remember() returned no source id, so the saved note "
                "cannot be read back."
            )

        after = await self.geniffy.call_tool(
            "search",
            {"query": token, "limit": MEMORY_LIMIT},
        )
        _log_shape("search(token)", after)
        retrieve_ok = True

        search_records = result_records(after)
        search_hit = any(
            isinstance(record, dict) and record.get("id") == source_id
            for record in search_records
        )
        search_texts = result_texts(after)

        fetched = await self._fetch_note(source_id)
        _log_shape("fetch", fetched["payload"])

        # Only the fetched note body counts: it is the word-for-word note.
        # A search echo, a paraphrased learned memory, or the title we wrote
        # ourselves must never pass as retrieved content.
        fetched_text = fetched["text"]
        fetched_title = str(fetched["payload"].get("title") or "")
        body = note_body(fetched_text)
        token_found = token in body
        # Strict byte-for-byte comparison against exactly what we sent.
        content_match = body == saved_text

        divergence: dict[str, Any] = {}
        if not content_match:
            index, expected_snippet, actual_snippet = first_divergence(
                saved_text, body
            )
            divergence = {
                "divergence_index": index,
                "divergence_expected": expected_snippet,
                "divergence_actual": actual_snippet,
            }

        detail = (
            f"save_ok={save_ok}, retrieve_ok={retrieve_ok}, "
            f"search_hit={search_hit}, token_found={token_found}, "
            f"content_match={content_match}, fetch_pages={fetched['pages']}, "
            f"body_chars={len(body)}."
        )
        if divergence:
            detail += (
                f" first difference at char {divergence['divergence_index']}: "
                f"saved {divergence['divergence_expected']!r} vs retrieved "
                f"{divergence['divergence_actual']!r}."
            )
        logger.info("memory_round_trip %s: %s", token, detail)

        return {
            "tool": "memory_round_trip",
            "input": None,
            "output": f"Saved and re-read token {token} through Geniffy. {detail}",
            "round_trip": {
                "token": token,
                "query": query,
                "action": action,
                "saved_text": saved_text,
                "requested_text": requested_text[:2000],
                "canonicalized": saved_text != requested_text,
                "saved_title": title,
                "save_ok": save_ok,
                "retrieve_ok": retrieve_ok,
                "source_id": source_id,
                "save_ref": _safe(saved),
                "search_before": _safe(before),
                "search_after": _safe(after),
                "fetched": _safe(fetched["payload"]),
                "search_hit": search_hit,
                "search_texts": search_texts[:10],
                "inspection_source": "fetch_note_body",
                "fetched_title": fetched_title,
                "fetched_text": fetched_text[:2000],
                "note_body": body[:2000],
                "retrieved_texts": ([body] + search_texts)[:10],
                "retrieved_count": 1 + len(search_texts),
                "fetch_pages": fetched["pages"],
                "shapes": {
                    "remember": describe_shape(saved),
                    "search": describe_shape(after),
                    "fetch": describe_shape(fetched["payload"]),
                },
                "token_found": token_found,
                "content_match": content_match,
                **divergence,
                "match": bool(
                    save_ok and retrieve_ok and token_found and content_match
                ),
                "checked_at": _now(),
            },
        }

    async def _fetch_note(self, source_id: str) -> dict[str, Any]:
        """Read a saved note back word for word, following pages if needed."""
        parts: list[str] = []
        offset = 0
        payload: dict[str, Any] = {}
        for _ in range(MAX_FETCH_PAGES):
            payload = await self.geniffy.call_tool(
                "fetch",
                {"id": source_id, "offset": offset},
            )
            parts.append(str((payload or {}).get("text") or ""))
            nxt = ((payload or {}).get("metadata") or {}).get("next")
            if not nxt:
                return {
                    "payload": payload,
                    "text": "".join(parts),
                    "pages": len(parts),
                }
            offset = int(nxt)
        raise RuntimeError(
            f"Geniffy note {source_id} is too long to read back in full."
        )

    async def _phase_verify(self, run_id: str) -> None:
        run = self._require(run_id)
        task_plan = run.get("task_plan") or []
        checks: list[dict[str, Any]] = []

        all_completed = bool(task_plan) and all(
            item["status"] == "completed" for item in task_plan
        )
        checks.append(_check(
            "all_task_steps_completed",
            "critical",
            all_completed,
            f"{sum(1 for i in task_plan if i['status'] == 'completed')}"
            f"/{len(task_plan)} task steps completed.",
        ))

        missing_evidence = [
            item["task_id"]
            for item in task_plan
            if item["status"] == "completed"
            and not (item.get("result") or {}).get("output")
        ]
        evidence_ok = all_completed and not missing_evidence
        checks.append(_check(
            "all_task_steps_have_evidence",
            "critical",
            evidence_ok,
            "Every completed task step carries recorded output evidence."
            if evidence_ok
            else f"Task steps without evidence: {missing_evidence}.",
        ))

        # Real execution evidence: a completed step must have a matching
        # successful tool call recorded by the registry.
        tool_calls = run.get("tool_calls") or []
        completed_ids = [
            item["task_id"] for item in task_plan if item["status"] == "completed"
        ]
        succeeded = {
            call.get("task_id")
            for call in tool_calls
            if call.get("status") == "ok"
        }
        uncovered = [
            item["task_id"]
            for item in task_plan
            if item["status"] == "completed" and item["task_id"] not in succeeded
        ]
        covered = len([sid for sid in completed_ids if sid in succeeded])
        checks.append(_check(
            "tool_evidence_recorded",
            "critical",
            all_completed and not uncovered,
            (
                f"{covered}/{len(completed_ids)} completed steps recorded a "
                "real tool call."
                if not uncovered
                else f"Completed steps without recorded tool evidence: {uncovered}."
            ),
        ))

        # --- mandatory persistence proof -------------------------------------
        # A Memory Relay mission may never claim success on narration alone:
        # the plan must really have run a round trip and Geniffy must really
        # have given the saved content back.
        round_trip_steps = [
            item for item in task_plan if item.get("tool") == "memory_round_trip"
        ]
        trips = [
            (item.get("result") or {}).get("round_trip")
            for item in round_trip_steps
        ]
        complete_trips = [trip for trip in trips if trip]
        problems: list[str] = []

        if not round_trip_steps:
            ran = ", ".join(sorted({
                str(item.get("tool") or "ai_reason") for item in task_plan
            })) or "nothing"
            problems.append(
                f"no memory_round_trip step was executed (tools executed: {ran})"
            )
        elif len(complete_trips) != len(round_trip_steps):
            problems.append(
                f"{len(complete_trips)}/{len(round_trip_steps)} round trips "
                "produced complete evidence"
            )

        for trip in complete_trips:
            token = trip.get("token") or "?"
            if not trip.get("save_ok"):
                problems.append(f"{token}: memory save did not succeed")
            if not trip.get("retrieve_ok"):
                problems.append(f"{token}: memory retrieval did not succeed")
            if not trip.get("token_found"):
                problems.append(
                    f"{token}: token absent from returned memory text"
                )
            if not trip.get("content_match"):
                problem = (
                    f"{token}: retrieved content differs from saved content"
                )
                if trip.get("divergence_index") is not None:
                    problem += (
                        f" (first difference at char "
                        f"{trip['divergence_index']}: saved "
                        f"{trip.get('divergence_expected')!r} vs retrieved "
                        f"{trip.get('divergence_actual')!r})"
                    )
                problems.append(problem)
            if not trip.get("match"):
                problems.append(f"{token}: comparison verdict is not a match")

        if problems:
            trip_detail = "; ".join(problems)
        else:
            trip_detail = "; ".join(
                f"{trip.get('token')}: save=ok retrieve=ok token_found=True "
                f"content_match=True (inspected "
                f"{trip.get('retrieved_count', 0)} returned memory texts, "
                f"source={trip.get('inspection_source')})"
                for trip in complete_trips
            )

        checks.append(_check(
            "memory_round_trip_verified",
            "critical",
            not problems,
            trip_detail,
        ))

        # --- store reachability ---------------------------------------------
        # A probe alone is not proof: the mission must have written something
        # for the probe to be worth anything.
        write_steps = [
            item for item in task_plan
            if item.get("tool") in WRITE_TOOLS and item["status"] == "completed"
        ]
        write_calls = [
            call for call in tool_calls
            if call.get("status") == "ok"
            and str(call.get("tool")) in WRITE_TOOLS
        ]
        writes = max(len(write_steps), len(write_calls))

        try:
            probe_query = require_search_query(run.get("task"))
            probe = await self.geniffy.call_tool(
                "search",
                {"query": probe_query, "limit": 3},
            )
        except Exception as exc:
            probe_ok = False
            probe_detail = f"Geniffy verification probe failed: {exc}"
        else:
            probe_ok = True
            probe_detail = "Geniffy answered the verification probe."

        if not probe_ok:
            reachable, store_detail = False, probe_detail
        elif not writes:
            reachable = False
            store_detail = (
                "Geniffy answered the probe but no persistent memory write was "
                "recorded, so the store is unverified."
            )
        else:
            reachable = True
            store_detail = (
                f"{probe_detail} {writes} persistent memory write(s) recorded."
            )

        checks.append(_check(
            "memory_store_reachable",
            "critical",
            reachable,
            store_detail,
        ))

        if probe_ok:
            token = next(
                (
                    str(item.get("action", ""))[:40].strip()
                    for item in task_plan
                    if item.get("tool") == "memory_remember"
                    and str(item.get("action", "")).strip()
                ),
                None,
            )
            if token:
                found = token.lower() in json.dumps(
                    probe, ensure_ascii=False, default=str
                ).lower()
                checks.append(_check(
                    "memory_round_trip_match",
                    "advisory",
                    found,
                    "Written memory found again through Geniffy search."
                    if found
                    else "Written memory was not matched by Geniffy search.",
                ))

        prerequisites = all(
            next(
                item for item in run["plan"] if item["step_id"] == step_id
            )["status"] == "completed"
            for step_id in (1, 2, 3)
        )
        checks.append(_check(
            "lifecycle_prerequisites",
            "critical",
            prerequisites,
            "Memory, planning and execution phases completed before verification.",
        ))

        verified = all(
            check["passed"] for check in checks if check["severity"] == "critical"
        )

        self.autonomy.set_field(run_id, "verification", {
            "verified": verified,
            "checks": checks,
            "checked_at": _now(),
        })

        if not verified:
            failed = [
                check["name"]
                for check in checks
                if check["severity"] == "critical" and not check["passed"]
            ]
            raise RuntimeError(
                "Verification failed for: " + ", ".join(failed)
            )

        self.autonomy.log_event(
            run_id,
            f"Verification passed ({len(checks)} checks).",
            level="success",
            step_id=4,
        )

    async def _phase_reflect(self, run_id: str) -> None:
        run = self._require(run_id)
        task_plan = run.get("task_plan") or []
        verification = run.get("verification") or {}

        outcomes = [
            f"{item['id']}: {_clip(str((item.get('result') or {}).get('output', '')))}"
            for item in task_plan
        ]
        tools_used = sorted({
            str((item.get("result") or {}).get("tool", "unknown"))
            for item in task_plan
        })

        tool_calls = run.get("tool_calls") or []
        ok_calls = [call for call in tool_calls if call.get("status") == "ok"]
        failed_calls = [
            call for call in tool_calls if call.get("status") == "failed"
        ]
        call_summary = ", ".join(
            f"{name}×{count}"
            for name, count in sorted(
                _count_by(ok_calls, "tool").items()
            )
        ) or "none"

        trip = next(
            (
                (item.get("result") or {}).get("round_trip")
                for item in task_plan
                if item.get("tool") == "memory_round_trip"
                and (item.get("result") or {}).get("round_trip")
            ),
            None,
        )
        trip_line = (
            f" Memory round trip {trip['token']}: "
            f"{'verified' if trip.get('match') else 'MISMATCH'} "
            f"(token_found={trip.get('token_found')}, "
            f"content_match={trip.get('content_match')})."
            if trip
            else ""
        )

        summary = (
            f"Mission '{run['task']}' executed autonomously. "
            f"{len(task_plan)} task steps completed and verified. "
            f"Tools used: {', '.join(tools_used) or 'none'}. "
            f"Real tool calls recorded: {len(ok_calls)} ok, "
            f"{len(failed_calls)} failed ({call_summary})."
            f"{trip_line} "
            f"Persistent memory context was retrieved before planning. "
            f"Outcomes -> " + " | ".join(outcomes)
        )

        memory = await self.geniffy.call_tool(
            "remember",
            {"text": summary, "title": "Memory Relay reflection"},
        )

        self.autonomy.set_field(run_id, "reflection", {
            "summary": summary,
            "verified": bool(verification.get("verified")),
            "recorded_at": _now(),
            "memory_ref": _safe(memory),
        })
        self.autonomy.log_event(
            run_id,
            "Reflection and learning recorded in Geniffy.",
            level="success",
            step_id=5,
        )

    async def _phase_handoff(self, run_id: str) -> None:
        run = self._require(run_id)
        task_plan = run.get("task_plan") or []
        reflection = run.get("reflection") or {}
        verification = run.get("verification") or {}
        next_agent = run.get("next_agent") or "Next Relay Agent"

        completed = sum(1 for item in task_plan if item["status"] == "completed")
        failed = [item["task_id"] for item in task_plan if item["status"] == "failed"]

        tool_calls = run.get("tool_calls") or []
        usage = ", ".join(
            f"{name}×{count}"
            for name, count in sorted(_count_by(tool_calls, "tool").items())
        ) or "none"
        trip = next(
            (
                (item.get("result") or {}).get("round_trip")
                for item in task_plan
                if item.get("tool") == "memory_round_trip"
                and (item.get("result") or {}).get("round_trip")
            ),
            None,
        )
        trip_line = (
            f"Memory round trip {trip['token']}: "
            f"{'verified' if trip.get('match') else 'MISMATCH'}\n"
            if trip
            else ""
        )

        context = (
            "[MEMORY RELAY HANDOFF]\n"
            f"Mission: {run['task']}\n"
            f"Status: awaiting operator approval\n"
            f"Task steps completed: {completed}/{len(task_plan)}\n"
            f"Failed task steps: {failed or 'none'}\n"
            f"Real tool calls recorded: {len(tool_calls)} ({usage})\n"
            f"{trip_line}"
            f"Verification: {'passed' if verification.get('verified') else 'failed'}\n"
            f"Reflection: {_clip(str(reflection.get('summary', '')), 500)}\n"
            "Next agent: retrieve this mission, wait for operator approval, "
            "then continue from the recorded results."
        )

        memory = await self.geniffy.call_tool(
            "remember",
            {"text": context, "title": "Memory Relay handoff"},
        )

        self.autonomy.set_field(run_id, "handoff", {
            "next_agent": next_agent,
            "context": context,
            "created_at": _now(),
            "memory_ref": _safe(memory),
        })
        self.autonomy.log_event(
            run_id,
            f"Handoff prepared for '{next_agent}' and stored in Geniffy.",
            level="success",
            step_id=6,
        )

    def _require(self, run_id: str) -> dict[str, Any]:
        run = self.autonomy.get_run(run_id)
        if run is None:
            raise ValueError("Autonomy run not found.")
        return run
