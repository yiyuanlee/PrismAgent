from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

import httpx
from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from prismagent.agents.orchestrator import DeepResearchOrchestrator
from prismagent.config import Settings, get_settings
from prismagent.core.context import estimate_messages_tokens
from prismagent.core.store import StateStore
from prismagent.llm.client import build_llm_router
from prismagent.mcp.client import MCPManager, MCPServerConfig
from prismagent.runtime.engine import AgentRuntime
from prismagent.schemas import (
    ApprovalDecision,
    ApprovalMode,
    PlanStep,
    RuleEffect,
    RuleScope,
    SessionMode,
    SubTask,
)
from prismagent.security.policy import assert_workspace_path
from prismagent.skills.loader import (
    delete_workspace_skill,
    discover_skills,
    save_workspace_skill,
)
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
    isolated_worktree: bool = False


class MergeWorktreeRequest(BaseModel):
    commit_message: str | None = None


class ApplyResearchRequest(BaseModel):
    instruction: str = Field(
        default="",
        max_length=4000,
        description="Optional extra implementation instruction.",
    )
    mode: SessionMode = "plan"
    isolated_worktree: bool = False


class SaveInstructionsRequest(BaseModel):
    content: str = Field(default="", max_length=50_000)


class SaveSkillRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    description: str = Field(..., min_length=1, max_length=300)
    body: str = Field(..., min_length=1, max_length=50_000)


class ConnectMCPRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=60)
    command: str = Field(..., min_length=1, max_length=200)
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)


class LearnFromSessionRequest(BaseModel):
    target: Literal["skill", "instructions"] = "skill"
    name: str | None = None


class ImageAttachment(BaseModel):
    name: str = Field(default="image.png", max_length=200)
    data_url: str = Field(..., min_length=10, max_length=12_000_000)


class SendMessageRequest(BaseModel):
    content: str = Field(default="", max_length=20_000)
    tier: str = Field(default="reasoning")
    images: list[ImageAttachment] = Field(default_factory=list, max_length=6)


class ResolveApprovalRequest(BaseModel):
    decision: ApprovalDecision
    reason: str = ""


class UndoRequest(BaseModel):
    checkpoint_id: str | None = None


class UndoFileRequest(BaseModel):
    path: str = Field(..., min_length=1, max_length=500)
    checkpoint_id: str | None = None


class CommitWorkspaceRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=500)
    paths: list[str] | None = None


class CreatePRRequest(BaseModel):
    title: str = Field(..., min_length=2, max_length=200)
    body: str = Field(default="", max_length=10_000)
    base: str | None = None


class SwitchWorkspaceRequest(BaseModel):
    path: str = Field(..., min_length=1, max_length=1000)


class UpdateSettingsRequest(BaseModel):
    llm_provider: Literal["openai_compatible", "mock"] | None = None
    api_key: str | None = None
    base_url: str | None = None
    fast_model: str | None = None
    reasoning_model: str | None = None
    approval_mode: ApprovalMode | None = None
    persist_env: bool = True


class ProbeModelsRequest(BaseModel):
    base_url: str | None = None
    api_key: str | None = None


class UpdateAgentSessionRequest(BaseModel):
    mode: SessionMode | None = None
    approval_mode: ApprovalMode | None = None
    title: str | None = Field(default=None, max_length=120)


class ForkSessionRequest(BaseModel):
    up_to_message_index: int | None = None
    title: str | None = Field(default=None, max_length=120)
    isolated_worktree: bool = False


class EditResendRequest(BaseModel):
    message_index: int = Field(..., ge=0)
    content: str = Field(..., min_length=1, max_length=20_000)
    tier: str = Field(default="reasoning")


class TerminalExecRequest(BaseModel):
    command: str = Field(..., min_length=1, max_length=4000)
    cwd: str = Field(default=".", max_length=500)
    session_id: str | None = None
    timeout_seconds: float = Field(default=60.0, ge=1.0, le=120.0)


class CreateApprovalRuleRequest(BaseModel):
    pattern: str = Field(..., min_length=1, max_length=200)
    effect: RuleEffect = "allow"
    scope: RuleScope = "workspace"


class UpdatePlanRequest(BaseModel):
    steps: list[PlanStep] = Field(default_factory=list, max_length=50)


class ArenaCandidateInput(BaseModel):
    label: str = Field(..., min_length=1, max_length=60)
    tier: Literal["reasoning", "fast"] = "reasoning"
    extra_instruction: str = Field(default="", max_length=1000)


class StartArenaRequest(BaseModel):
    prompt: str = Field(..., min_length=3, max_length=10_000)
    title: str | None = Field(default=None, max_length=120)
    verify_command: str = Field(default="", max_length=500)
    candidates: list[ArenaCandidateInput] | None = None


class VerifyArenaRequest(BaseModel):
    command: str | None = Field(default=None, max_length=500)


class PickArenaWinnerRequest(BaseModel):
    winner_session_id: str = Field(..., min_length=1, max_length=100)
    commit_message: str | None = Field(default=None, max_length=300)
    cleanup_losers: bool = True


def _mask_key(key: str) -> str:
    clean = key.strip()
    if not clean or "your-" in clean.lower():
        return ""
    if len(clean) <= 10:
        return "*" * len(clean)
    return f"{clean[:6]}...{clean[-4:]}"


def _persist_env_updates(env_path: Path, updates: dict[str, str]) -> None:
    """Safely update PRISM_* keys in .env while preserving comments and untouched keys."""
    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    remaining = dict(updates)
    new_lines: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            k = stripped.split("=", 1)[0].strip()
            if k in remaining:
                new_lines.append(f"{k}={remaining.pop(k)}")
                continue
        new_lines.append(line)
    for k, v in remaining.items():
        new_lines.append(f"{k}={v}")
    env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")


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
        await store.record_workspace(runtime.workspace_root)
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
        version="0.8.0",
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
    api.state.mcp_manager = mcp_manager

    def _spawn(coro: Any) -> None:
        task = asyncio.create_task(coro)
        background_tasks.add(task)
        task.add_done_callback(background_tasks.discard)

    @api.get("/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "version": "0.8.0",
            "provider": cfg.llm_provider,
            "fast_model": runtime.router.resolve_model("fast"),
            "reasoning_model": runtime.router.resolve_model("reasoning"),
            "sandbox": runtime.sandbox.name,
            "workspace": str(runtime.workspace_root),
        }

    @api.get("/api/settings")
    async def get_runtime_settings() -> dict[str, Any]:
        key = (cfg.api_key or "").strip()
        key_configured = bool(key) and "your-" not in key.lower()
        return {
            "llm_provider": cfg.llm_provider,
            "base_url": cfg.base_url,
            "fast_model": cfg.fast_model,
            "reasoning_model": cfg.reasoning_model,
            "approval_mode": cfg.approval_mode,
            "sandbox_backend": runtime.sandbox.name,
            "api_key_configured": key_configured,
            "api_key_masked": _mask_key(key),
            "workspace_root": str(runtime.workspace_root),
        }

    @api.patch("/api/settings")
    async def update_runtime_settings(req: UpdateSettingsRequest) -> dict[str, Any]:
        env_updates: dict[str, str] = {}
        if req.llm_provider is not None:
            cfg.llm_provider = req.llm_provider
            env_updates["PRISM_LLM_PROVIDER"] = req.llm_provider
        if req.api_key is not None and req.api_key.strip():
            cfg.api_key = req.api_key.strip()
            env_updates["PRISM_API_KEY"] = cfg.api_key
        if req.base_url is not None and req.base_url.strip():
            cfg.base_url = req.base_url.strip().rstrip("/")
            env_updates["PRISM_BASE_URL"] = cfg.base_url
        if req.fast_model is not None and req.fast_model.strip():
            cfg.fast_model = req.fast_model.strip()
            env_updates["PRISM_FAST_MODEL"] = cfg.fast_model
        if req.reasoning_model is not None and req.reasoning_model.strip():
            cfg.reasoning_model = req.reasoning_model.strip()
            env_updates["PRISM_REASONING_MODEL"] = cfg.reasoning_model
        if req.approval_mode is not None:
            cfg.approval_mode = req.approval_mode
            env_updates["PRISM_APPROVAL_MODE"] = req.approval_mode

        # Hot-swap live ModelRouter across AgentRuntime, SubagentTool, and DeepResearchOrchestrator
        new_router = build_llm_router(cfg)
        runtime.router = new_router
        runtime.subagent_tool.router = new_router
        orchestrator.router = new_router

        if req.persist_env and env_updates:
            env_file = Path(".env")
            _persist_env_updates(env_file, env_updates)

        return await get_runtime_settings()

    @api.post("/api/settings/models")
    async def probe_provider_models(req: ProbeModelsRequest) -> dict[str, Any]:
        target_base = (req.base_url or cfg.base_url).strip().rstrip("/")
        target_key = (req.api_key or cfg.api_key).strip()
        if not target_key or "your-" in target_key.lower():
            raise HTTPException(status_code=400, detail="API key is not configured.")
        start = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(
                    f"{target_base}/models",
                    headers={"Authorization": f"Bearer {target_key}"},
                )
            resp.raise_for_status()
            payload = resp.json()
            raw_list = payload.get("data", []) if isinstance(payload, dict) else []
            # Sort newest first when created timestamp is present
            sorted_items = sorted(
                raw_list,
                key=lambda item: int(item.get("created", 0)) if isinstance(item, dict) else 0,
                reverse=True,
            )
            models = [str(item["id"]) for item in sorted_items if isinstance(item, dict) and item.get("id")]
            return {
                "ok": True,
                "base_url": target_base,
                "latency_ms": round((time.perf_counter() - start) * 1000, 1),
                "models": models,
            }
        except Exception as exc:
            raise HTTPException(
                status_code=502, detail=f"Model discovery failed: {type(exc).__name__}: {exc}"
            ) from exc

    @api.get("/api/workspaces")
    async def list_workspaces() -> dict[str, Any]:
        await store.record_workspace(runtime.workspace_root)
        return {
            "active_workspace": str(runtime.workspace_root),
            "active_name": runtime.workspace_root.name,
            "workspaces": await store.list_workspaces(limit=20),
        }

    @api.post("/api/workspaces/switch")
    async def switch_workspace(req: SwitchWorkspaceRequest) -> dict[str, Any]:
        try:
            new_root = await runtime.switch_workspace(Path(req.path))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "ok": True,
            "workspace_root": str(new_root),
            "workspace_name": new_root.name,
            "is_git": (new_root / ".git").exists(),
        }

    @api.get("/api/workspaces/browse")
    async def browse_directories(path: str | None = None) -> dict[str, Any]:
        base = Path(path).expanduser().resolve() if path else runtime.workspace_root.parent
        if not base.exists() or not base.is_dir():
            raise HTTPException(status_code=404, detail=f"Directory not found: {base}")
        dirs: list[dict[str, Any]] = []
        try:
            for item in sorted(base.iterdir(), key=lambda p: p.name.lower()):
                if item.name.startswith(".") or not item.is_dir():
                    continue
                dirs.append(
                    {
                        "name": item.name,
                        "path": str(item.resolve()),
                        "is_git": (item / ".git").exists(),
                    }
                )
                if len(dirs) >= 80:
                    break
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        return {
            "current": str(base),
            "parent": str(base.parent) if base.parent != base else None,
            "directories": dirs,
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
    # v0.7 Interactive Terminal & Persistent Security Rules APIs
    # =====================================================================

    @api.post("/api/terminal/exec")
    async def exec_terminal_command(req: TerminalExecRequest) -> dict[str, Any]:
        try:
            return await runtime.exec_terminal_command(
                command=req.command,
                cwd=req.cwd,
                session_id=req.session_id,
                timeout_seconds=req.timeout_seconds,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.get("/api/security/rules")
    async def list_security_rules() -> dict[str, Any]:
        rules = await runtime.list_approval_rules()
        return {
            "workspace_root": str(runtime.workspace_root),
            "rules": [r.model_dump() for r in rules],
        }

    @api.post("/api/security/rules")
    async def create_security_rule(req: CreateApprovalRuleRequest) -> dict[str, Any]:
        try:
            rule = await runtime.add_approval_rule(
                pattern=req.pattern,
                effect=req.effect,
                scope=req.scope,
            )
            return rule.model_dump()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.delete("/api/security/rules/{rule_id}")
    async def delete_security_rule(rule_id: str) -> dict[str, Any]:
        deleted = await runtime.delete_approval_rule(rule_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Approval rule not found")
        return {"ok": True, "deleted": rule_id}

    # =====================================================================
    # v0.8 Best-of-N Parallel Worktree Arena & Artifact Preview APIs
    # =====================================================================

    @api.get("/api/arena")
    async def list_arena_runs(limit: int = 20) -> dict[str, Any]:
        runs = await store.list_arena_runs(
            workspace_root=str(runtime.workspace_root), limit=limit
        )
        return {"arenas": [r.model_dump() for r in runs]}

    @api.post("/api/arena")
    async def start_arena_run(req: StartArenaRequest) -> dict[str, Any]:
        try:
            arena = await runtime.start_arena(
                prompt=req.prompt,
                candidates_spec=[c.model_dump() for c in req.candidates]
                if req.candidates
                else None,
                verify_command=req.verify_command,
                title=req.title,
            )
            return await runtime.get_arena_detail(arena.arena_id)
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.get("/api/arena/{arena_id}")
    async def get_arena_run(arena_id: str) -> dict[str, Any]:
        try:
            return await runtime.get_arena_detail(arena_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api.post("/api/arena/{arena_id}/verify")
    async def verify_arena_run(
        arena_id: str, req: VerifyArenaRequest
    ) -> dict[str, Any]:
        try:
            return await runtime.verify_arena(arena_id, command=req.command)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.post("/api/arena/{arena_id}/pick")
    async def pick_arena_winner(
        arena_id: str, req: PickArenaWinnerRequest
    ) -> dict[str, Any]:
        try:
            return await runtime.pick_arena_winner(
                arena_id,
                winner_session_id=req.winner_session_id,
                commit_message=req.commit_message,
                cleanup_losers=req.cleanup_losers,
            )
        except (ValueError, FileNotFoundError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.delete("/api/arena/{arena_id}")
    async def delete_arena_run(arena_id: str) -> dict[str, Any]:
        deleted = await runtime.delete_arena(arena_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Arena run not found")
        return {"ok": True, "deleted": arena_id}

    @api.get("/api/artifacts/{filename}")
    async def get_artifact_file(filename: str) -> FileResponse:
        if "/" in filename or "\\" in filename or ".." in filename:
            raise HTTPException(status_code=400, detail="Invalid artifact filename")
        art_root = cfg.artifacts_dir.resolve()
        target = (art_root / filename).resolve()
        if not target.is_relative_to(art_root) or not target.is_file():
            raise HTTPException(status_code=404, detail="Artifact not found")
        return FileResponse(target)

    # =====================================================================
    # v2 Agent Sessions API (/api/sessions/*)
    # =====================================================================

    @api.post("/api/sessions")
    async def create_agent_session(req: CreateAgentSessionRequest) -> dict[str, Any]:
        try:
            session = await runtime.create_session(
                title=req.title,
                mode=req.mode,
                approval_mode=req.approval_mode,
                isolated_worktree=req.isolated_worktree,
            )
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "session_id": session.session_id,
            "status": session.status,
            "workspace_root": session.workspace_root,
            "mode": session.mode,
            "approval_mode": session.approval_mode,
            "worktree_branch": session.worktree_branch,
            "worktree_path": session.worktree_path,
            "stream_url": f"/api/sessions/{session.session_id}/stream",
        }

    @api.post("/api/sessions/{session_id}/worktree/merge")
    async def merge_session_worktree(
        session_id: str, req: MergeWorktreeRequest
    ) -> dict[str, Any]:
        try:
            res = await runtime.merge_session_worktree(
                session_id, commit_message=req.commit_message
            )
            return {"session_id": session_id, **res}
        except (ValueError, FileNotFoundError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.delete("/api/sessions/{session_id}/worktree")
    async def delete_session_worktree(session_id: str) -> dict[str, Any]:
        try:
            msg = await runtime.remove_session_worktree(session_id)
            return {"session_id": session_id, "message": msg}
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.post("/api/sessions/{session_id}/learn")
    async def learn_from_session(
        session_id: str, req: LearnFromSessionRequest
    ) -> dict[str, Any]:
        """Distill reusable project rules or a SKILL.md from the current session."""
        session = await store.get_agent_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Agent session not found")

        transcript_lines: list[str] = []
        for m in session.messages[-16:]:
            role = m.get("role", "")
            if role == "system":
                continue
            raw_c = m.get("content", "")
            text = (
                " ".join(
                    str(p.get("text", ""))
                    for p in raw_c
                    if isinstance(p, dict) and p.get("type") == "text"
                )
                if isinstance(raw_c, list)
                else str(raw_c)
            )
            transcript_lines.append(f"[{role}]: {text[:800]}")

        if not transcript_lines:
            raise HTTPException(status_code=400, detail="Session has no conversation yet to learn from.")

        prompt_msgs = [
            {
                "role": "system",
                "content": (
                    "You are PRISM_LEARNER. Distill the key reusable engineering lessons, "
                    "commands, conventions, or pitfalls from this session into concise Markdown. "
                    "Return JSON with schema: "
                    '{"name": "kebab-case-skill-name", "description": "one-line trigger description", '
                    '"body": "concise actionable markdown steps"}'
                ),
            },
            {"role": "user", "content": "\n".join(transcript_lines)[:12_000]},
        ]
        resp = await runtime.router.complete(prompt_msgs, tier="fast", temperature=0.1)
        cleaned = resp.content.strip()
        skill_name = req.name or f"learned-{session_id[-6:]}"
        skill_desc = f"Learned workflow from session {session.title[:60]}"
        skill_body = cleaned
        try:
            start = cleaned.find("{")
            end = cleaned.rfind("}")
            if start != -1 and end > start:
                parsed = json.loads(cleaned[start : end + 1])
                skill_name = req.name or str(parsed.get("name") or skill_name)
                skill_desc = str(parsed.get("description") or skill_desc)
                skill_body = str(parsed.get("body") or skill_body)
        except json.JSONDecodeError:
            pass

        if req.target == "instructions":
            prism_md = runtime.workspace_root / "PRISM.md"
            existing = prism_md.read_text(encoding="utf-8") if prism_md.exists() else ""
            addition = f"\n\n## Learned Rule: {skill_name}\n{skill_body.strip()}\n"
            prism_md.write_text((existing.rstrip() + addition).lstrip(), encoding="utf-8")
            return {
                "target": "instructions",
                "path": "PRISM.md",
                "name": skill_name,
                "body": skill_body,
            }

        saved = save_workspace_skill(
            runtime.workspace_root,
            name=skill_name,
            description=skill_desc,
            body=skill_body,
        )
        return {
            "target": "skill",
            "name": saved.name,
            "description": saved.description,
            "path": str(saved.path.relative_to(runtime.workspace_root)),
            "body": skill_body,
        }

    # =====================================================================
    # v0.4 Extensions Management API (PRISM.md, Skills, Live MCP Hot-Mount)
    # =====================================================================

    @api.get("/api/extensions")
    async def get_extensions() -> dict[str, Any]:
        prism_md = runtime.workspace_root / "PRISM.md"
        agents_md = runtime.workspace_root / "AGENTS.md"
        active_instr_file = (
            prism_md if prism_md.exists() else (agents_md if agents_md.exists() else prism_md)
        )
        instr_content = (
            active_instr_file.read_text(encoding="utf-8", errors="replace")
            if active_instr_file.exists()
            else ""
        )

        skills_out: list[dict[str, Any]] = []
        ws_root = runtime.workspace_root.resolve()
        for sk in discover_skills(ws_root):
            is_ws = sk.path.resolve().is_relative_to(ws_root)
            body_text = sk.path.read_text(encoding="utf-8", errors="replace")
            skills_out.append(
                {
                    "name": sk.name,
                    "description": sk.description,
                    "path": str(sk.path.relative_to(ws_root)) if is_ws else str(sk.path),
                    "scope": "workspace" if is_ws else "global",
                    "content": body_text,
                }
            )

        mcp_tools = [
            m for m in runtime.tools.list_metadata() if str(m.get("source", "")).startswith("mcp:")
        ]
        return {
            "instructions": {
                "filename": active_instr_file.name,
                "exists": active_instr_file.exists(),
                "content": instr_content,
            },
            "skills": skills_out,
            "mcp_servers": mcp_manager.connected_servers,
            "mcp_tools": mcp_tools,
        }

    @api.put("/api/extensions/instructions")
    async def save_instructions(req: SaveInstructionsRequest) -> dict[str, Any]:
        prism_md = assert_workspace_path(runtime.workspace_root, "PRISM.md")
        prism_md.write_text(req.content, encoding="utf-8")
        return {"ok": True, "filename": "PRISM.md", "size_bytes": len(req.content.encode("utf-8"))}

    @api.post("/api/extensions/skills")
    async def create_or_update_skill(req: SaveSkillRequest) -> dict[str, Any]:
        try:
            saved = save_workspace_skill(
                runtime.workspace_root,
                name=req.name,
                description=req.description,
                body=req.body,
            )
            return {
                "ok": True,
                "name": saved.name,
                "description": saved.description,
                "path": str(saved.path.relative_to(runtime.workspace_root)),
            }
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    @api.delete("/api/extensions/skills/{skill_name}")
    async def remove_skill(skill_name: str) -> dict[str, Any]:
        removed = delete_workspace_skill(runtime.workspace_root, skill_name)
        if not removed:
            raise HTTPException(status_code=404, detail=f"Workspace skill '{skill_name}' not found.")
        return {"ok": True, "deleted": skill_name}

    @api.post("/api/extensions/mcp")
    async def connect_mcp_server_live(req: ConnectMCPRequest) -> dict[str, Any]:
        """Hot-mount a stdio MCP server into live ToolRegistry without restarting PrismAgent."""
        mcp_cfg = MCPServerConfig(
            name=req.name.strip(),
            command=req.command.strip(),
            args=req.args,
            env=req.env,
        )
        try:
            mounted = await mcp_manager.connect_server(mcp_cfg, runtime.tools, prefix_tools=True)
            # Also mirror mounted MCP tools into any existing isolated worktree registries
            for reg, _, _, _ in runtime._scoped_tools.values():
                for tname in mounted:
                    tool = runtime.tools.get(tname)
                    if tool is not None:
                        reg.register(tool)
            return {
                "ok": True,
                "server": mcp_cfg.name,
                "mounted_tools": mounted,
                "connected_servers": mcp_manager.connected_servers,
            }
        except Exception as exc:
            raise HTTPException(
                status_code=400, detail=f"Failed to connect MCP server '{mcp_cfg.name}': {exc}"
            ) from exc

    @api.get("/api/sessions")
    async def list_agent_sessions(
        limit: int = 30, workspace_root: str | None = None
    ) -> dict[str, Any]:
        return {
            "sessions": await store.list_agent_sessions(
                limit=limit, workspace_root=workspace_root
            )
        }

    def _serialize_session(session: Any) -> dict[str, Any]:
        payload = session.model_dump()
        ctx_tokens = estimate_messages_tokens(session.messages)
        max_ctx = max(1, int(cfg.max_context_tokens))
        payload["context_tokens"] = ctx_tokens
        payload["max_context_tokens"] = max_ctx
        payload["context_pct"] = round(min(100.0, (ctx_tokens / max_ctx) * 100.0), 1)
        return payload

    @api.get("/api/sessions/{session_id}")
    async def get_agent_session(session_id: str) -> dict[str, Any]:
        session = await store.get_agent_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Agent session not found")
        return _serialize_session(session)

    @api.patch("/api/sessions/{session_id}")
    async def patch_agent_session(
        session_id: str, req: UpdateAgentSessionRequest
    ) -> dict[str, Any]:
        try:
            updated = await runtime.update_session_settings(
                session_id,
                mode=req.mode,
                approval_mode=req.approval_mode,
                title=req.title,
            )
            return _serialize_session(updated)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api.get("/api/sessions/{session_id}/checkpoints")
    async def list_session_checkpoints(session_id: str) -> dict[str, Any]:
        try:
            items = await runtime.list_checkpoints(session_id)
            return {"session_id": session_id, "checkpoints": items}
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api.post("/api/sessions/{session_id}/fork")
    async def fork_agent_session(
        session_id: str, req: ForkSessionRequest
    ) -> dict[str, Any]:
        try:
            forked = await runtime.fork_session(
                session_id,
                up_to_message_index=req.up_to_message_index,
                title=req.title,
                isolated_worktree=req.isolated_worktree,
            )
            return {
                **_serialize_session(forked),
                "stream_url": f"/api/sessions/{forked.session_id}/stream",
            }
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.post("/api/sessions/{session_id}/edit-resend")
    async def edit_and_resend_message(
        session_id: str, req: EditResendRequest
    ) -> dict[str, Any]:
        try:
            return await runtime.edit_and_resend(
                session_id,
                message_index=req.message_index,
                content=req.content,
                tier=req.tier,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.put("/api/sessions/{session_id}/plan")
    async def update_session_plan(
        session_id: str, req: UpdatePlanRequest
    ) -> dict[str, Any]:
        try:
            updated = await runtime.update_plan_steps(session_id, req.steps)
            return _serialize_session(updated)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api.delete("/api/sessions/{session_id}")
    async def delete_agent_session(session_id: str) -> dict[str, Any]:
        deleted = await runtime.delete_session(session_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Agent session not found")
        return {"ok": True, "deleted": session_id}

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
        if not req.content.strip() and not req.images:
            raise HTTPException(status_code=400, detail="Message text or images required.")
        if runtime.is_running(session_id):
            runtime.steer(session_id, req.content.strip() or "(attached image)")
            return {"session_id": session_id, "status": "steered"}
        runtime.start_turn_background(
            session_id,
            req.content,
            tier=req.tier,
            images=[img.model_dump() for img in req.images] if req.images else None,
        )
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
            ckpt_id, diff_text, files = await runtime.get_diff_structured(session_id)
            return {
                "session_id": session_id,
                "checkpoint_id": ckpt_id,
                "diff": diff_text,
                "files": files,
            }
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api.post("/api/sessions/{session_id}/undo")
    async def undo_agent_session(session_id: str, req: UndoRequest) -> dict[str, Any]:
        try:
            msg = await runtime.undo(session_id, checkpoint_id=req.checkpoint_id)
            return {"session_id": session_id, "message": msg}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.post("/api/sessions/{session_id}/undo-file")
    async def undo_agent_file(session_id: str, req: UndoFileRequest) -> dict[str, Any]:
        try:
            msg = await runtime.undo_file(
                session_id, path=req.path, checkpoint_id=req.checkpoint_id
            )
            return {"session_id": session_id, "path": req.path, "message": msg}
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.post("/api/sessions/{session_id}/commit")
    async def commit_agent_workspace(
        session_id: str, req: CommitWorkspaceRequest
    ) -> dict[str, Any]:
        try:
            res = await runtime.commit_workspace(
                session_id, message=req.message, paths=req.paths
            )
            return {"session_id": session_id, **res}
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.post("/api/sessions/{session_id}/commit-message")
    async def generate_session_commit_message(session_id: str) -> dict[str, Any]:
        try:
            msg = await runtime.generate_commit_message(session_id)
            return {"session_id": session_id, "message": msg}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.post("/api/sessions/{session_id}/pr")
    async def create_session_pr(
        session_id: str, req: CreatePRRequest
    ) -> dict[str, Any]:
        try:
            res = await runtime.create_pull_request(
                session_id, title=req.title, body=req.body, base=req.base
            )
            return {"session_id": session_id, **res}
        except (ValueError, RuntimeError) as exc:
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

    @api.post("/api/research/{session_id}/apply-to-workspace")
    async def apply_research_to_workspace(
        session_id: str, req: ApplyResearchRequest
    ) -> dict[str, Any]:
        """Bridge a completed Deep Research report + verified citations into a Workspace Agent session."""
        research = await store.get_session(session_id)
        if research is None:
            raise HTTPException(status_code=404, detail="Research session not found")
        if not research.final_report:
            raise HTTPException(
                status_code=400,
                detail="Research session has no synthesized report yet.",
            )

        evidence_lines = "\n".join(
            f"- [{ev.id}] {ev.title} ({ev.url}): {ev.snippet[:220]}"
            for ev in research.evidences[:15]
        )
        extra_note = (
            f"\n\n### User Implementation Goal\n{req.instruction.strip()}"
            if req.instruction.strip()
            else ""
        )
        brief = (
            f"<research_handoff source_session=\"{research.session_id}\" topic=\"{research.topic}\">\n"
            f"Below is a citation-verified Deep Research report to ground your engineering design "
            f"and code implementation. Follow the verified APIs, benchmarks, and trade-offs strictly.\n\n"
            f"## Verified Research Report\n{research.final_report[:14_000]}\n\n"
            f"## Verified Sources\n{evidence_lines or '(none)'}"
            f"{extra_note}\n</research_handoff>\n\n"
            "Review this verified research brief, inspect the relevant files in our workspace, "
            "and propose a concrete, file-level implementation plan for this repository."
        )
        try:
            agent_sess = await runtime.create_session(
                title=f"[Research] {research.topic[:50]}",
                mode=req.mode,
                isolated_worktree=req.isolated_worktree,
                initial_context_message=brief,
                source_research_id=research.session_id,
            )
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        return {
            "session_id": agent_sess.session_id,
            "source_research_id": research.session_id,
            "mode": agent_sess.mode,
            "worktree_branch": agent_sess.worktree_branch,
            "status": agent_sess.status,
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

    # Mount built-in static Next.js Web Console if compiled into src/prismagent/web_dist
    web_dist = Path(__file__).resolve().parents[1] / "web_dist"
    if web_dist.is_dir() and (web_dist / "index.html").exists():
        api.mount("/", StaticFiles(directory=str(web_dist), html=True), name="web_console")

    return api


app = create_app()
