from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from backend.app.services.geniffy_service import GeniffyService
from backend.app.services.autonomy_service import AutonomyService
from backend.app.services.ollama_service import OllamaService, MissionPlan
from backend.app.services.mission_engine import (
    MissionConflictError,
    MissionEngine,
)

geniffy = GeniffyService()
autonomy = AutonomyService()
ollama = OllamaService()
engine = MissionEngine(autonomy=autonomy, geniffy=geniffy, ollama=ollama)


@asynccontextmanager
async def lifespan(_: FastAPI):
    yield
    await engine.shutdown()


app = FastAPI(
    title="Memory Relay AI",
    description="Shared persistent memory and autonomy lifecycle for AI coding agents.",
    version="0.4.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:4173",
        "http://127.0.0.1:4173",
        "https://memory-relay-ai-1.onrender.com",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Geniffy's live MCP ``search`` tool rejects queries longer than 2000
# characters, so every query built here is bounded before the call.
GENIFFY_QUERY_MAX_CHARS = 2000
HANDOFF_QUERY_PREFIX = "MEMORY RELAY HANDOFF "
HANDOFF_QUERY_MAX_CHARS = GENIFFY_QUERY_MAX_CHARS - len(HANDOFF_QUERY_PREFIX)


class MemoryCreate(BaseModel):
    content: str = Field(min_length=1, max_length=10000)
    metadata: dict[str, Any] = Field(default_factory=dict)


class MemorySearch(BaseModel):
    query: str = Field(min_length=1, max_length=GENIFFY_QUERY_MAX_CHARS)
    limit: int = Field(default=5, ge=1, le=20)


class HandoffCreate(BaseModel):
    agent: str = Field(min_length=1, max_length=100)
    task: str = Field(min_length=1, max_length=2000)
    decisions: list[str] = Field(default_factory=list, max_length=30)
    completed: list[str] = Field(default_factory=list, max_length=30)
    pending: list[str] = Field(default_factory=list, max_length=30)
    errors: list[str] = Field(default_factory=list, max_length=30)


class AutonomyRunCreate(BaseModel):
    task: str = Field(min_length=1, max_length=2000)
    agent: str = Field(default="Memory Relay Orchestrator", min_length=1, max_length=100)
    steps: list[str] | None = Field(default=None, max_length=30)
    requires_approval: bool = False


class MissionRunCreate(BaseModel):
    task: str = Field(min_length=1, max_length=2000)
    agent: str = Field(default="Memory Relay Orchestrator", min_length=1, max_length=100)
    next_agent: str = Field(default="Next Relay Agent", min_length=1, max_length=100)


class StepUpdate(BaseModel):
    status: str = Field(min_length=1, max_length=20)


class ReflectionCreate(BaseModel):
    summary: str = Field(min_length=1, max_length=5000)
    verified: bool


class AutonomyHandoffCreate(BaseModel):
    next_agent: str = Field(min_length=1, max_length=100)
    context: str = Field(min_length=1, max_length=5000)


def handle_error(exc: Exception):
    if isinstance(exc, PermissionError):
        raise HTTPException(status_code=401, detail=str(exc))
    if isinstance(exc, ValueError):
        raise HTTPException(status_code=400, detail=str(exc))
    raise HTTPException(status_code=502, detail="Geniffy service unavailable.")


def get_run_or_404(run_id: str):
    run = autonomy.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Autonomy run not found.")
    return run


def start_engine(run_id: str):
    try:
        return engine.start(run_id)
    except MissionConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@app.get("/")
async def root():
    return {
        "project": "Memory Relay AI",
        "status": "online",
        "message": "One agent learns. Every agent remembers. The mission never stops.",
    }


@app.get("/health")
async def health_check():
    return {"status": "healthy", "service": "memory-relay-backend"}


@app.get("/api/geniffy/config")
async def geniffy_config():
    return geniffy.get_config()


@app.post("/api/memories")
async def save_memory(memory: MemoryCreate):
    try:
        result = await geniffy.call_tool(
            "remember",
            {"text": memory.content, "title": "Memory Relay note"},
        )
        return {"status": "saved", "memory": result}
    except Exception as exc:
        handle_error(exc)


@app.post("/api/memories/search")
async def search_memories(request: MemorySearch):
    try:
        result = await geniffy.call_tool(
            "search",
            {"query": request.query, "limit": request.limit},
        )
        return {"status": "success", "results": result}
    except Exception as exc:
        handle_error(exc)


@app.get("/api/memories")
async def list_memories(limit: int = 10):
    if not 1 <= limit <= 20:
        raise HTTPException(status_code=422, detail="limit must be between 1 and 20")
    try:
        result = await geniffy.call_tool("list_memories", {"limit": limit})
        return {"status": "success", "memories": result}
    except Exception as exc:
        handle_error(exc)


@app.post("/api/handoffs")
async def create_handoff(handoff: HandoffCreate):
    content = (
        "[MEMORY RELAY HANDOFF]\n"
        f"Agent: {handoff.agent}\n"
        f"Task: {handoff.task}\n"
        f"Decisions: {handoff.decisions}\n"
        f"Completed: {handoff.completed}\n"
        f"Pending: {handoff.pending}\n"
        f"Errors: {handoff.errors}\n"
        "Next agent: retrieve this handoff and continue the task."
    )
    try:
        result = await geniffy.call_tool(
            "remember",
            {"text": content, "title": "Memory Relay handoff"},
        )
        return {"status": "handoff_saved", "handoff": result}
    except Exception as exc:
        handle_error(exc)


@app.get("/api/handoffs/retrieve")
async def retrieve_handoff(query: str, limit: int = 5):
    if not query.strip():
        raise HTTPException(status_code=422, detail="query cannot be empty")
    if len(query) > HANDOFF_QUERY_MAX_CHARS:
        raise HTTPException(
            status_code=422,
            detail=(
                f"query must be at most {HANDOFF_QUERY_MAX_CHARS} characters "
                "after the handoff prefix is added."
            ),
        )
    if not 1 <= limit <= 20:
        raise HTTPException(status_code=422, detail="limit must be between 1 and 20")
    try:
        result = await geniffy.call_tool(
            "search",
            {"query": f"{HANDOFF_QUERY_PREFIX}{query}", "limit": limit},
        )
        return {"status": "success", "handoffs": result}
    except Exception as exc:
        handle_error(exc)


@app.post("/api/autonomy/runs")
async def create_autonomy_run(request: AutonomyRunCreate):
    return autonomy.describe_run(autonomy.create_run(
        task=request.task,
        agent=request.agent,
        steps=request.steps,
        requires_approval=request.requires_approval,
    ))


@app.get("/api/autonomy/runs")
async def list_autonomy_runs():
    return {"runs": autonomy.describe_runs()}


@app.get("/api/autonomy/runs/{run_id}")
async def get_autonomy_run(run_id: str):
    return autonomy.describe_run(get_run_or_404(run_id))


@app.get("/api/autonomy/runs/{run_id}/events")
async def get_autonomy_run_events(run_id: str, since: int = 0):
    run = get_run_or_404(run_id)
    events = [
        event
        for event in (run.get("events") or [])
        if event["seq"] > since
    ]
    return {
        "run_id": run_id,
        "status": run["status"],
        "phase": run.get("phase"),
        "progress": run.get("progress"),
        "events": events,
        "next_seq": run.get("event_seq", 0),
    }


@app.post("/api/missions/run")
async def run_mission(request: MissionRunCreate):
    run = autonomy.create_run(
        task=request.task,
        agent=request.agent,
        requires_approval=True,
        next_agent=request.next_agent,
    )
    return autonomy.describe_run(start_engine(run["run_id"]))


@app.post("/api/autonomy/runs/{run_id}/run")
async def start_autonomy_run(run_id: str):
    get_run_or_404(run_id)
    return autonomy.describe_run(start_engine(run_id))


@app.post("/api/autonomy/runs/{run_id}/recover")
async def recover_autonomy_run(run_id: str):
    """Release a confirmed-stale run so it can never lock the mission queue.

    Rejects healthy running missions, preserves the SQLite record and never
    reports a fake Completed state.
    """
    get_run_or_404(run_id)
    try:
        result = autonomy.recover_run(run_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    if result is None:
        raise HTTPException(status_code=404, detail="Autonomy run not found.")
    return autonomy.describe_run(result)


@app.patch("/api/autonomy/runs/{run_id}/steps/{step_id}")
async def update_autonomy_step(run_id: str, step_id: int, request: StepUpdate):
    get_run_or_404(run_id)
    try:
        result = autonomy.update_step(run_id, step_id, request.status)
        if result is None:
            raise HTTPException(status_code=404, detail="Autonomy run not found.")
        return autonomy.describe_run(result)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@app.post("/api/autonomy/runs/{run_id}/approve")
async def approve_autonomy_run(run_id: str):
    get_run_or_404(run_id)
    try:
        result = autonomy.approve_run(run_id)
        if result is None:
            raise HTTPException(status_code=404, detail="Autonomy run not found.")
        return autonomy.describe_run(result)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@app.post("/api/autonomy/runs/{run_id}/reflect")
async def reflect_on_autonomy_run(run_id: str, request: ReflectionCreate):
    get_run_or_404(run_id)
    try:
        result = autonomy.reflect(run_id, request.summary, request.verified)
        if result is None:
            raise HTTPException(status_code=404, detail="Autonomy run not found.")
        return autonomy.describe_run(result)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@app.post("/api/autonomy/runs/{run_id}/handoff")
async def create_autonomy_handoff(run_id: str, request: AutonomyHandoffCreate):
    get_run_or_404(run_id)
    try:
        result = autonomy.create_handoff(run_id, request.next_agent, request.context)
        if result is None:
            raise HTTPException(status_code=404, detail="Autonomy run not found.")
        return autonomy.describe_run(result)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


class AIPlanRequest(BaseModel):
    task: str = Field(min_length=5, max_length=2000)


@app.get("/api/ai/health")
async def ai_health():
    return await ollama.health()


@app.post("/api/ai/plan", response_model=MissionPlan)
async def ai_create_plan(request: AIPlanRequest):
    try:
        return await ollama.create_plan(request.task)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
