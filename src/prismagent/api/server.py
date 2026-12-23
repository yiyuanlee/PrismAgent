from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from prismagent.agents.orchestrator import DeepResearchOrchestrator
from prismagent.config import Settings, get_settings
from prismagent.core.store import StateStore
from prismagent.llm.client import build_llm_router
from prismagent.mcp.client import MCPManager
from prismagent.runtime.engine import AgentRuntime
from prismagent.schemas import ApprovalDecision, ApprovalMode, SessionMode, SubTask
from prismagent.security.policy import assert_workspace_path
from prismagent.tools.research_tools import build_default_tool_registry
from prismagent.tools.workspace.fs import IGNORED_DIRS

# =====================================================================
# v1 Deep Research Request Schemas
# =====================================================================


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


# =====================================================================
# v2 General Agent Runtime Request Schemas
# =====================================================================


class CreateAgentSessionRequest(BaseModel):
    title: str = Field(default="New Session", max_length=200)
    mode: SessionMode = "code"
    approval_mode: ApprovalMode | None = None


class SendMessageRequest(BaseModel):
    content: str = Field(..., min_length=1, max_length=20_000)
    tier: str = Field(default="reasoning")


class ResolveApprovalRequest(BaseModel):
    decision: ApprovalDecision
    reason: str = ""


class UndoRequest(BaseModel):
    checkpoint_id: str | None = None


class UpdateAgentSessionRequest(BaseModel):
    mode: SessionMode | None = None
    approval_mode: ApprovalMode | None = None


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()
    store = StateStore(cfg.db_path)
    router = build_llm_router(cfg)
    tools = build_default_tool_registry(cfg)
    mcp_manager = MCPManager()
    orchestrator = DeepResearchOrchestrator(
        settings=cfg, router=router, tools=tools, store=store
    )
    runtime = AgentRuntime(
        settings=cfg,
        router=router,
        store=store,
        workspace_root=Path(cfg.workspace_root).resolve(),
    )
    background_tasks: set[asyncio.Task[Any]] = set()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
        await store.init()
        if cfg.mcp_config_path:
            await mcp_manager.load_from_file(cfg.mcp_config_path, tools)
            await mcp_manager.load_from_file(cfg.mcp_config_path, runtime.tools)
        yield
        for task in list(background_tasks):
            task.cancel()
        await runtime.shutdown()
        await mcp_manager.close()

    api = FastAPI(
        title="PrismAgent API",
        version="0.2.0",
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
    api.state.runtime = runtime
    api.state.store = store

    def _spawn(coro: Any) -> None:
        task = asyncio.create_task(coro)
        background_tasks.add(task)
        task.add_done_callback(background_tasks.discard)

    @api.get("/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "version": "0.2.0",
            "provider": cfg.llm_provider,
            "fast_model": router.resolve_model("fast"),
            "reasoning_model": router.resolve_model("reasoning"),
            "sandbox": runtime.sandbox.name,
            "workspace": str(runtime.workspace_root),
        }

    @api.get("/api/workspace/files")
    async def list_workspace_files(path: str = ".", max_entries: int = 300) -> dict[str, Any]:
        try:
            target = assert_workspace_path(runtime.workspace_root, path)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        if not target.exists() or not target.is_dir():
            raise HTTPException(status_code=404, detail="Directory not found")

        entries: list[dict[str, Any]] = []
        for item in sorted(
            target.rglob("*"), key=lambda p: (not p.is_dir(), p.as_posix().lower())
        ):
            rel_parts = item.relative_to(runtime.workspace_root).parts
            if any(part in IGNORED_DIRS for part in rel_parts):
                continue
            entries.append(
                {
                    "path": item.relative_to(runtime.workspace_root).as_posix(),
                    "name": item.name,
                    "is_dir": item.is_dir(),
                    "depth": len(rel_parts) - 1,
                }
            )
            if len(entries) >= max_entries:
                break
        return {
            "workspace_root": str(runtime.workspace_root),
            "workspace_name": runtime.workspace_root.name,
            "entries": entries,
        }

    @api.get("/api/workspace/file")
    async def read_workspace_file(path: str) -> dict[str, Any]:
        try:
            target = assert_workspace_path(runtime.workspace_root, path)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        if not target.exists() or not target.is_file():
            raise HTTPException(status_code=404, detail="File not found")
        raw = target.read_bytes()
        if b"\x00" in raw[:4096]:
            raise HTTPException(status_code=400, detail="Binary file preview not supported")
        text = raw[:120_000].decode("utf-8", errors="replace")
        return {
            "path": target.relative_to(runtime.workspace_root).as_posix(),
            "size_bytes": len(raw),
            "truncated": len(raw) > 120_000,
            "content": text,
        }

    @api.get("/api/tools")
    async def list_tools() -> dict[str, Any]:
        return {
            "mcp_servers": mcp_manager.connected_servers,
            "tools": runtime.tools.list_metadata(),
            "research_tools": tools.list_metadata(),
        }

    # =====================================================================
    # v2 Agent Sessions API (/api/sessions/*)
    # =====================================================================

    @api.post("/api/sessions")
    async def create_agent_session(req: CreateAgentSessionRequest) -> dict[str, Any]:
        session = await runtime.create_session(
            title=req.title,
            mode=req.mode,
            approval_mode=req.approval_mode,
        )
        return {
            "session_id": session.session_id,
            "status": session.status,
            "workspace_root": session.workspace_root,
            "mode": session.mode,
            "approval_mode": session.approval_mode,
            "stream_url": f"/api/sessions/{session.session_id}/stream",
        }

    @api.get("/api/sessions")
    async def list_agent_sessions(limit: int = 20) -> dict[str, Any]:
        return {"sessions": await store.list_agent_sessions(limit=limit)}

    @api.get("/api/sessions/{session_id}")
    async def get_agent_session(session_id: str) -> dict[str, Any]:
        session = await store.get_agent_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Agent session not found")
        return session.model_dump()

    @api.patch("/api/sessions/{session_id}")
    async def patch_agent_session(
        session_id: str, req: UpdateAgentSessionRequest
    ) -> dict[str, Any]:
        try:
            updated = await runtime.update_session_settings(
                session_id, mode=req.mode, approval_mode=req.approval_mode
            )
            return updated.model_dump()
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api.get("/api/sessions/{session_id}/events")
    async def get_agent_events(session_id: str, after: int = 0) -> dict[str, Any]:
        session = await store.get_agent_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Agent session not found")
        events = await store.get_events_after(session_id, last_event_id=after)
        return {"session_id": session_id, "events": [e.model_dump() for e in events]}

    @api.get("/api/sessions/{session_id}/traces")
    async def get_agent_traces(session_id: str) -> dict[str, Any]:
        session = await store.get_agent_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Agent session not found")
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
                "cached_tokens": session.cached_tokens,
                "estimated_cost_usd": session.estimated_cost_usd,
            },
            "traces": [t.model_dump() for t in traces],
        }

    @api.post("/api/sessions/{session_id}/messages")
    async def send_agent_message(session_id: str, req: SendMessageRequest) -> dict[str, Any]:
        session = await store.get_agent_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Agent session not found")
        if runtime.is_running(session_id):
            runtime.steer(session_id, req.content)
            return {"session_id": session_id, "status": "steered"}
        runtime.start_turn_background(session_id, req.content)
        return {
            "session_id": session_id,
            "status": "running",
            "stream_url": f"/api/sessions/{session_id}/stream",
        }

    @api.post("/api/sessions/{session_id}/approvals/{call_id}")
    async def resolve_tool_approval(
        session_id: str, call_id: str, req: ResolveApprovalRequest
    ) -> dict[str, Any]:
        ok = await runtime.resolve_approval(
            session_id=session_id,
            call_id=call_id,
            decision=req.decision,
            reason=req.reason,
        )
        if not ok:
            raise HTTPException(
                status_code=404, detail="No pending approval found for this call_id."
            )
        return {"session_id": session_id, "call_id": call_id, "decision": req.decision}

    @api.post("/api/sessions/{session_id}/cancel")
    async def cancel_agent_session(session_id: str) -> dict[str, Any]:
        cancelled = runtime.cancel(session_id)
        return {"session_id": session_id, "cancelled": cancelled}

    @api.post("/api/sessions/{session_id}/compact")
    async def compact_agent_session(session_id: str) -> dict[str, Any]:
        try:
            meta = await runtime.compact_session(session_id)
            return {"session_id": session_id, "compaction": meta}
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api.get("/api/sessions/{session_id}/diff")
    async def get_agent_diff(session_id: str) -> dict[str, Any]:
        try:
            ckpt_id, diff_text = await runtime.get_diff(session_id)
            return {"session_id": session_id, "checkpoint_id": ckpt_id, "diff": diff_text}
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api.post("/api/sessions/{session_id}/undo")
    async def undo_agent_session(session_id: str, req: UndoRequest) -> dict[str, Any]:
        try:
            msg = await runtime.undo(session_id, checkpoint_id=req.checkpoint_id)
            return {"session_id": session_id, "message": msg}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.get("/api/sessions/{session_id}/stream")
    async def stream_agent_session(
        session_id: str,
        last_event_id: int | None = Header(default=None, alias="Last-Event-ID"),
    ) -> EventSourceResponse:
        session = await store.get_agent_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Agent session not found")

        queue = runtime.subscribe(session_id)

        async def event_generator() -> AsyncGenerator[dict[str, str], None]:
            seen_max_id = last_event_id or 0
            try:
                # 1) Replay missed events from SQLite if client reconnected with Last-Event-ID
                if last_event_id is not None:
                    missed = await store.get_events_after(session_id, last_event_id=last_event_id)
                    for evt in missed:
                        seen_max_id = max(seen_max_id, evt.id)
                        yield {
                            "id": str(evt.id),
                            "event": evt.event,
                            "data": json.dumps(evt.data, ensure_ascii=False),
                        }

                # 2) Live stream events
                while True:
                    try:
                        evt = await asyncio.wait_for(queue.get(), timeout=20.0)
                        if evt.id <= seen_max_id:
                            continue
                        seen_max_id = evt.id
                        yield {
                            "id": str(evt.id),
                            "event": evt.event,
                            "data": json.dumps(evt.data, ensure_ascii=False),
                        }
                    except TimeoutError:
                        yield {"event": "ping", "data": "{}"}
            finally:
                runtime.unsubscribe(session_id, queue)

        return EventSourceResponse(event_generator())

    # =====================================================================
    # v1 Deep Research API (/api/research/* — Backwards Compatible)
    # =====================================================================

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
