from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from yuanagent.agents.orchestrator import DeepResearchOrchestrator
from yuanagent.config import Settings, get_settings
from yuanagent.core.store import StateStore
from yuanagent.llm.client import build_llm_router
from yuanagent.mcp.client import MCPManager
from yuanagent.schemas import SubTask
from yuanagent.tools.research_tools import build_default_tool_registry


class StartResearchRequest(BaseModel):
    topic: str = Field(..., min_length=3, max_length=500)
    require_approval: bool = Field(
        default=False,
        description="If true, pause after planning for Human-in-the-Loop approval.",
    )


class ApprovePlanRequest(BaseModel):
    subtasks: list[SubTask] | None = None


class FollowUpRequest(BaseModel):
    question: str = Field(..., min_length=2, max_length=500)


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()
    store = StateStore(cfg.db_path)
    router = build_llm_router(cfg)
    tools = build_default_tool_registry(cfg)
    mcp_manager = MCPManager()
    orchestrator = DeepResearchOrchestrator(
        settings=cfg, router=router, tools=tools, store=store
    )
    background_tasks: set[asyncio.Task[Any]] = set()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
        await store.init()
        if cfg.mcp_config_path:
            await mcp_manager.load_from_file(cfg.mcp_config_path, tools)
        yield
        for task in list(background_tasks):
            task.cancel()
        await mcp_manager.close()

    api = FastAPI(
        title="YuanAgent Deep Research API",
        version="0.1.0",
        lifespan=lifespan,
    )
    api.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    api.state.orchestrator = orchestrator
    api.state.store = store

    def _spawn(coro: Any) -> None:
        task = asyncio.create_task(coro)
        background_tasks.add(task)
        task.add_done_callback(background_tasks.discard)

    @api.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "provider": cfg.llm_provider}

    @api.get("/api/tools")
    async def list_tools() -> dict[str, Any]:
        return {
            "mcp_servers": mcp_manager.connected_servers,
            "tools": tools.list_metadata(),
        }

    @api.post("/api/research")
    async def start_research(req: StartResearchRequest) -> dict[str, Any]:
        session = await orchestrator.create_session(
            topic=req.topic, require_approval=req.require_approval
        )
        _spawn(orchestrator.run_until_pause_or_done(session.session_id))
        return {
            "session_id": session.session_id,
            "status": session.status,
            "stream_url": f"/api/research/{session.session_id}/stream",
        }

    @api.get("/api/research")
    async def list_research(limit: int = 20) -> dict[str, Any]:
        return {"sessions": await store.list_sessions(limit=limit)}

    @api.get("/api/research/{session_id}")
    async def get_research(session_id: str) -> dict[str, Any]:
        session = await store.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found")
        return session.model_dump()

    @api.post("/api/research/{session_id}/approve")
    async def approve_plan(session_id: str, req: ApprovePlanRequest) -> dict[str, Any]:
        session = await store.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found")
        if session.status != "awaiting_approval":
            raise HTTPException(
                status_code=400,
                detail=f"Session is in status '{session.status}', not 'awaiting_approval'.",
            )
        _spawn(orchestrator.approve_and_resume(session_id, updated_subtasks=req.subtasks))
        return {"session_id": session_id, "status": "resumed"}

    @api.post("/api/research/{session_id}/followup")
    async def start_followup(session_id: str, req: FollowUpRequest) -> dict[str, Any]:
        session = await store.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found")
        if session.status != "completed":
            raise HTTPException(
                status_code=400,
                detail=f"Follow-up requires a completed session (current: '{session.status}').",
            )
        # Mark researching synchronously before returning so SSE stream won't exit immediately
        session.status = "researching"
        await store.save_session(session)
        _spawn(orchestrator.run_followup(session_id, req.question.strip()))
        return {
            "session_id": session_id,
            "status": "followup_started",
            "stream_url": f"/api/research/{session_id}/stream",
        }

    @api.get("/api/research/{session_id}/traces")
    async def get_traces(session_id: str) -> dict[str, Any]:
        session = await store.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found")
        traces = await store.get_traces(session_id)
        return {
            "session_id": session_id,
            "summary": {
                "total_steps": len(traces),
                "llm_calls": sum(1 for t in traces if t.step_type == "llm_call"),
                "tool_calls": sum(1 for t in traces if t.step_type == "tool_call"),
                "compactions": sum(1 for t in traces if t.step_type == "compaction"),
                "guardrails": sum(1 for t in traces if t.step_type == "guardrail"),
                "total_tokens": session.total_tokens,
                "estimated_cost_usd": session.estimated_cost_usd,
            },
            "traces": [t.model_dump() for t in traces],
        }

    @api.get("/api/research/{session_id}/stream")
    async def stream_research(session_id: str) -> EventSourceResponse:
        session = await store.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found")

        queue = orchestrator.subscribe(session_id)

        async def event_generator() -> AsyncGenerator[dict[str, str], None]:
            try:
                # Immediately emit current snapshot in case client connected mid-run
                current = await store.get_session(session_id)
                if current and current.status in {"completed", "failed"}:
                    yield {
                        "event": "done" if current.status == "completed" else "error",
                        "data": json.dumps(current.model_dump(), ensure_ascii=False),
                    }
                    return

                while True:
                    try:
                        evt = await asyncio.wait_for(queue.get(), timeout=20.0)
                        yield {
                            "event": evt.event,
                            "data": json.dumps(evt.data, ensure_ascii=False),
                        }
                        if evt.event in {"done", "error"}:
                            break
                    except TimeoutError:
                        yield {"event": "ping", "data": "{}"}
            finally:
                orchestrator.unsubscribe(session_id, queue)

        return EventSourceResponse(event_generator())

    return api


app = create_app()
