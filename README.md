# Memory Relay AI

> **One agent learns. Every agent remembers. The mission never stops.**

**Studio1 Buildathon 2026** — shared persistent memory for AI agents, powered by [Geniffy](https://geniffy.com).

---

## Project Overview

Memory Relay AI is a full-stack reference application that gives AI coding agents a **shared, persistent memory layer**. Agents save facts, decisions and handoffs to Geniffy, retrieve them in later sessions, and hand work to the next agent **without re-explaining context**.

At its centre is an autonomous **mission engine**: a six-phase pipeline (memory retrieval → planning → execution → verification → reflection → handoff) that only reports success when Geniffy really returned what was really saved — proven by a byte-for-byte round trip — and never before a human approves.

## The Problem

AI agents start every session amnesia-free:

- Decisions from the last session must be re-explained to every new agent.
- "Memory" demos usually call a hello-world API once — nothing survives a restart.
- Agents happily *claim* they saved or retrieved memory when no tool call ever succeeded.

## Our Solution

1. **Real MCP integration** — every memory operation is a live `tools/call` to the Geniffy MCP endpoint (`search`, `remember`, `fetch`, `list_memories`) inside the shared space `team_memory_relay_ai`.
2. **Verified persistence** — a mission may only pass verification after a `memory_round_trip` step saves a uniquely tokenised note, searches for it, fetches it back and compares it **byte-for-byte** with what was sent.
3. **Honest failure** — tool errors surface Geniffy's real (sanitized) message; empty or oversized queries never reach Geniffy; failed retrieval blocks approval instead of fabricating results.
4. **Continuity** — reflections and handoff notes are written back to Geniffy, so a fresh agent retrieves the handoff and continues.

## Key Features

- **Autonomous missions** with a 6-phase lifecycle, live event streaming and stale-run recovery.
- **Mandatory memory round trip** as a critical verification check — no narration-only success.
- **Operator approval gate** — missions end in `awaiting_approval`; nothing completes without a human.
- **Concise, validated search queries** — mission prompts are distilled to a ≤300-char intent (`search_intent`); empty queries refuse to call Geniffy.
- **Bounded, honest MCP error handling** — transient transport errors retry twice; tool-level errors never retry and never become fake successes; all diagnostics are credential-scrubbed.
- **Shared handoff parsing** — the dashboard unwraps Geniffy's mixed-result envelope and resumes from the transcript.
- **Secret hygiene** — API key lives only in `.env`, is sent as a server-side `Bearer` header, and is scrubbed from logs, evidence and responses.

## How Geniffy Powers Memory Relay AI

Geniffy is not a side demo here — it is the **system of record**:

| Capability | Geniffy tool | Where it is used |
|---|---|---|
| Mission context retrieval | `search` | Phase 1 of every mission, every `memory_search` step, verification probe |
| Persist memories | `remember` | `POST /api/memories`, handoffs, reflections, round-trip notes |
| Word-for-word read-back | `fetch` | Round-trip verification (paged, byte-exact comparison) |
| Browse saved memory | `list_memories` | `GET /api/memories` dashboard view |

Every `tools/call` carries `space = GENIFFY_SPACE` (`team_memory_relay_ai`) — enforced centrally in [`geniffy_service.py`](backend/app/services/geniffy_service.py).

## Architecture

```mermaid
flowchart LR
    subgraph Browser["Operator browser"]
        UI["React dashboard<br/>Vite + Tailwind"]
    end
    subgraph Backend["FastAPI backend"]
        API["REST API<br/>backend/app/main.py"]
        ENG["MissionEngine<br/>6-phase executor"]
        AUTO["AutonomyService<br/>SQLite + approval gate"]
    end
    subgraph External["External services"]
        G["Geniffy MCP<br/>api.geniffy.com/mcp<br/>space: team_memory_relay_ai"]
        O["Ollama (local)<br/>gemma3:270m"]
    end
    UI -->|"HTTP · localhost:8000"| API
    API --> ENG
    API --> AUTO
    ENG -->|"search · remember · fetch"| G
    API -->|"search · remember · list"| G
    ENG -->|"plan · reason"| O
```

## Save → Return → Retrieve → Continue Demo

| Step | What happens | How to do it |
|---|---|---|
| **1. Save** | Dashboard saves a note → `POST /api/memories` → Geniffy `remember` in `team_memory_relay_ai` | Memory page → "Save memory" |
| **2. Return** | The note lives in Geniffy, not in the browser or a local file — it survives restarts and new sessions | Restart the backend; the note is still there |
| **3. Retrieve** | `POST /api/memories/search` → Geniffy `search` returns it (concise query, ≤2000 chars enforced) | Memory page → search, or `GET /api/memories` |
| **4. Continue** | A handoff note (`POST /api/handoffs`) holds the mission state; a **fresh agent** pulls it via `GET /api/handoffs/retrieve` and resumes — no re-explanation | Handoffs page → retrieve |

**Proof it really works:** run a mission (`POST /api/missions/run`). The `memory_round_trip` step saves a tokenised note, searches the token, fetches the source and compares the fetched body **byte-for-byte** with the saved text. Verification fails the mission if any of save/retrieve/compare fails.

## Geniffy Integration: Direct Source File Links

| File | Role |
|---|---|
| [`backend/app/services/geniffy_service.py`](backend/app/services/geniffy_service.py) | MCP JSON-RPC client: `initialize` → `notifications/initialized` → `tools/call`; injects `space` on every call; Bearer auth; sanitized errors; bounded retries (transient only) |
| [`backend/app/services/mission_engine.py`](backend/app/services/mission_engine.py) | Mission executor: memory-search/round-trip argument generation (`search_intent`, `require_search_query`), round-trip save→search→fetch→compare, reflection & handoff writes, verification probe |
| [`backend/app/main.py`](backend/app/main.py) | REST endpoints: `/api/memories`, `/api/memories/search`, `/api/handoffs`, `/api/handoffs/retrieve`, `/api/missions/run`, autonomy lifecycle, `/api/geniffy/config` |
| [`backend/app/services/tool_registry.py`](backend/app/services/tool_registry.py) | Controlled tool allow-list + `scrub_secrets` for recorded evidence |
| [`backend/app/services/autonomy_service.py`](backend/app/services/autonomy_service.py) | Run lifecycle, approval gate, stale-run recovery |
| [`backend/app/services/ollama_service.py`](backend/app/services/ollama_service.py) | Local planner/executor (never a substitute for memory tools) |
| [`frontend/src/api/index.ts`](frontend/src/api/index.ts) | Typed frontend client for every Geniffy-backed endpoint |
| [`frontend/src/lib/missionRunner.ts`](frontend/src/lib/missionRunner.ts) | Mission start / poll / approve / recover flow |
| [`frontend/src/lib/handoffParser.ts`](frontend/src/lib/handoffParser.ts) | Unwraps Geniffy's `{results: […]}` handoff envelope |
| [`frontend/src/pages/MemoryPage.tsx`](frontend/src/pages/MemoryPage.tsx) | Save / search / browse UI |
| [`frontend/src/pages/HandoffsPage.tsx`](frontend/src/pages/HandoffsPage.tsx) | Save / retrieve handoff UI |

## Technology Stack

| Layer | Technology |
|---|---|
| Backend | Python ≥3.12 · FastAPI · Pydantic · httpx · SQLite |
| Frontend | React 19 · TypeScript · Vite · Tailwind CSS 4 |
| Memory | **Geniffy MCP** (`https://api.geniffy.com/mcp`, space `team_memory_relay_ai`) |
| Local model | Ollama · `gemma3:270m` (planning & reasoning steps) |
| Quality | pytest · vitest · oxlint · `tsc` + Vite production build |

## Installation and Setup

```powershell
# 1. Backend dependencies (from the repo root)
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install fastapi "uvicorn[standard]" pydantic python-dotenv httpx pytest

# 2. Environment — create .env at the repo root (see next section)

# 3. Local model (once)
ollama pull gemma3:270m

# 4. Run the backend  →  http://127.0.0.1:8000
.\.venv\Scripts\uvicorn.exe backend.app.main:app --host 127.0.0.1 --port 8000

# 5. Run the frontend  →  http://localhost:5173
cd frontend
npm install
npm run dev
```

## Environment Variables and Security

Create a `.env` file in the repo root (git-ignored — see [`.gitignore`](.gitignore)):

```ini
GENIFFY_API_KEY=your-geniffy-api-key
GENIFFY_SPACE=team_memory_relay_ai
GENIFFY_MCP_URL=https://api.geniffy.com/mcp
```

| Variable | Required | Purpose |
|---|---|---|
| `GENIFFY_API_KEY` | Yes | Sent **server-side only** as `Authorization: Bearer …` on every MCP call. Never returned by any endpoint (`/api/geniffy/config` reports only `authenticated: true/false`), never written to logs — error text is scrubbed by `scrub_secrets`. |
| `GENIFFY_SPACE` | No (default `team_memory_relay_ai`) | Shared project space attached to every `tools/call`. |
| `GENIFFY_MCP_URL` | No (default `https://api.geniffy.com/mcp`) | MCP endpoint. |
| `VITE_API_BASE_URL` | No (default `http://127.0.0.1:8000`) | Frontend → backend URL. |

> **Never commit `.env` or paste your API key into issues, PRs, logs or the demo video.** `.env` is listed in `.gitignore`; rotate the key immediately if it leaks.

> **Note:** this repository does not ship a `.env.example` file — copy the block above to create one locally.

## Privacy and Data Handling

- **Shared project space (implemented):** all agents write to and read from one Geniffy space, `team_memory_relay_ai`. Anything saved there is visible to every member of that space — by design, so relay agents can continue each other's work.
- **Per-user memory spaces: not implemented.** There is no per-user isolation, auth or multi-tenancy in this build; do not treat it as a private store.
- **Test data is separated from live data:** the backend suite runs against [`FakeGeniffy`](backend/tests/test_memory_search_queries.py) doubles and a **throw-away SQLite database** ([`conftest.py`](backend/tests/conftest.py)) — tests never write to the live Geniffy space or production mission history.
- **Consented data only:** memory content comes from explicit operator actions (dashboard forms, missions the operator launches). No scraping, no background harvesting.
- **Evidence is scrubbed:** recorded tool inputs/outputs pass through `scrub_secrets`, and Geniffy error detail is truncated and credential-scrubbed before logging.

## Testing and Verification

```powershell
# Backend — 129 tests (run from the repo root; plain `pytest` will not resolve imports)
.\.venv\Scripts\python.exe -m pytest

# Frontend — 47 tests, lint, production build
cd frontend
npm test
npm run lint
npm run build
```

What the suite pins down:

- **Long mission prompts** never travel as search queries (≤300-char sanitized intent).
- **Empty / oversized queries** are refused before any Geniffy call.
- **Geniffy MCP tool errors** surface the real sanitized message and block approval.
- **Retries** are bounded and transient-only; tool errors are never retried or faked as success.
- **Round-trip argument validation** and byte-exact save→fetch comparison.
- **Mission failure when memory retrieval fails** (no false success).

Live verification is a manual, explicit step — the test suite itself never touches Geniffy.

## 3-Minute Demo Video

| Time | On screen |
|---|---|
| 0:00–0:30 | Problem: agents forget. Solution: shared Geniffy-backed relay memory + architecture walkthrough |
| 0:30–1:00 | **Save** — create a memory in the dashboard; show the `remember` `tools/call` with `space=team_memory_relay_ai` |
| 1:00–1:30 | **Return & Retrieve** — restart the backend, search for it, show Geniffy returning the same note |
| 1:30–2:15 | **Mission** — launch an autonomous mission; watch phases stream live; show the round-trip check (token search → fetch → byte-for-byte match) pass verification |
| 2:15–2:40 | **Continue** — mission waits at `awaiting_approval`; a fresh handoff retrieval resumes context with zero re-explanation |
| 2:40–3:00 | `pytest` (129) + `vitest` (47) green, lint & build clean, security notes, feedback form |

## Buildathon Checklist

- [x] Geniffy used in the core product loop (mission engine + API + dashboard), not a hello-world call
- [x] Save → Return → Retrieve → Continue demo documented and working
- [x] Shared project-space approach (`team_memory_relay_ai`) implemented and documented
- [x] Per-user memory spaces **explicitly marked as not implemented** (honestly scoped)
- [x] `GENIFFY_API_KEY` used server-side only; `.env` git-ignored; never committed
- [x] Regression tests: long prompts, empty/oversized queries, MCP errors, retries, round trip
- [x] 3-minute demo video flow included
- [x] Developer feedback form linked below
- [ ] `.env.example` file — not present in this repository (setup block provided instead)

## Developer Feedback Form

Please tell us what worked, what didn't and what you'd build on top of it:

**https://forms.gle/mLqomeCAViCzQPEN7**

## Future Scope

- **Per-user memory spaces** with real isolation and authentication (single shared space only today).
- **`.env.example`** checked in for one-copy setup.
- **CI pipeline** running the backend + frontend suites on every push.
- **Richer local planner** (larger Ollama model) for more varied mission plans.
- **Publish to GitHub** — this repository currently has no remote configured; file links above are relative.
