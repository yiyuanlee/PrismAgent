from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path
from typing import Any

from prismagent.agents.orchestrator import DeepResearchOrchestrator
from prismagent.config import Settings
from prismagent.core.checkpoint import CheckpointManager
from prismagent.core.context import ContextEngine, DoomLoopDetector
from prismagent.core.store import StateStore
from prismagent.core.worktree import WorktreeManager
from prismagent.llm.client import ModelRouter, StreamCallbacks
from prismagent.runtime.prompt_builder import (
    build_static_system_prompt,
    get_workspace_snapshot_note,
)
from prismagent.schemas import (
    AgentEvent,
    AgentSession,
    ApprovalDecision,
    ApprovalMode,
    ApprovalRule,
    ArenaCandidate,
    ArenaRun,
    PendingApproval,
    PlanStep,
    RuleEffect,
    RuleScope,
    SessionMode,
    ToolCallRequest,
    ToolExecutionResult,
    TraceRecord,
)
from prismagent.security.policy import PolicyEngine, assert_workspace_path
from prismagent.security.sandbox import SandboxRunner, build_sandbox_runner
from prismagent.tools.base import ToolRegistry
from prismagent.tools.plan_tools import UpdatePlanTool
from prismagent.tools.research_tools import (
    FetchWebpageTool,
    ReadArtifactTool,
    WebSearchTool,
)
from prismagent.tools.subagent import DeepResearchTool, InvokeSubagentTool
from prismagent.tools.workspace.fs import (
    EditFileTool,
    GlobFilesTool,
    ReadFileTool,
    WorkspaceFileState,
    WriteFileTool,
)
from prismagent.tools.workspace.search import GrepSearchTool
from prismagent.tools.workspace.shell import ManageTaskTool, RunCommandTool, TaskManager
from prismagent.tools.workspace.web_verify import VerifyWebPageTool


class AgentRuntime:
    """
    General-purpose multi-turn autonomous Agent Runtime (Codex / Antigravity paradigm):
      - Streaming reasoning + text + tool calls
      - Fine-grained risk policy & HITL approval pause/resume via asyncio.Future
      - Concurrency-safe batched execution (parallel reads, ordered writes/exec)
      - Runtime Steering queue & clean cancellation with dangling tool-call repair
      - Non-invasive Git Shadow Checkpoints & /undo
      - Persistent SQLite Event Sourcing for SSE replay & TUI streaming
    """

    def __init__(
        self,
        settings: Settings,
        router: ModelRouter,
        store: StateStore,
        workspace_root: Path | None = None,
        sandbox: SandboxRunner | None = None,
        extra_tools: ToolRegistry | None = None,
    ) -> None:
        self.settings = settings
        self.router = router
        self.store = store
        self.workspace_root = (workspace_root or settings.workspace_root).resolve()
        self.sandbox = sandbox or build_sandbox_runner(settings.sandbox_backend)
        self.policy = PolicyEngine(
            workspace_root=self.workspace_root,
            sandbox_enabled=self.sandbox.name != "noop",
        )
        self.checkpoints = CheckpointManager(
            backup_base_dir=self.settings.artifacts_dir.parent / "checkpoints"
        )
        self.worktrees = WorktreeManager(self.workspace_root)
        self.context_engine = ContextEngine(
            artifacts_dir=self.settings.artifacts_dir,
            max_tokens=self.settings.max_context_tokens,
        )
        self.file_state = WorkspaceFileState()
        self.task_manager = TaskManager()
        self.plan_tool = UpdatePlanTool()
        self._extra_tools = extra_tools
        self.tools = self._build_tool_registry(self.workspace_root, extra_tools)
        # Per-worktree isolated registries & policies keyed by resolved path
        self._scoped_tools: dict[Path, tuple[ToolRegistry, PolicyEngine, UpdatePlanTool, InvokeSubagentTool]] = {}

        # In-memory reactive primitives per session
        self._event_queues: dict[str, list[asyncio.Queue[AgentEvent]]] = {}
        self._cancel_events: dict[str, asyncio.Event] = {}
        self._steering_queues: dict[str, list[str]] = {}
        self._approval_futures: dict[tuple[str, str], asyncio.Future[tuple[ApprovalDecision, str]]] = {}
        self._active_tasks: dict[str, asyncio.Task[AgentSession]] = {}

    def _build_tool_registry(
        self,
        target_root: Path,
        extra_tools: ToolRegistry | None = None,
        plan_tool: UpdatePlanTool | None = None,
        file_state: WorkspaceFileState | None = None,
    ) -> ToolRegistry:
        reg = ToolRegistry(timeout_seconds=self.settings.tool_timeout_seconds)
        offline_mock = self.settings.llm_provider == "mock"
        fs_state = file_state or self.file_state
        p_tool = plan_tool or self.plan_tool

        # Workspace tools bound strictly to target_root (main repo or isolated worktree)
        reg.register(ReadFileTool(target_root, fs_state))
        reg.register(WriteFileTool(target_root, fs_state))
        reg.register(EditFileTool(target_root, fs_state))
        reg.register(GlobFilesTool(target_root))
        reg.register(GrepSearchTool(target_root, self.settings.artifacts_dir))
        reg.register(
            RunCommandTool(
                workspace_root=target_root,
                artifacts_dir=self.settings.artifacts_dir,
                sandbox=self.sandbox,
                task_manager=self.task_manager,
                allow_network=self.settings.allow_sandbox_network,
            )
        )
        reg.register(ManageTaskTool(self.task_manager))
        reg.register(VerifyWebPageTool(self.settings.artifacts_dir))
        reg.register(p_tool)

        # Research & artifact tools
        reg.register(
            WebSearchTool(tavily_api_key=self.settings.tavily_api_key, offline_mock=offline_mock)
        )
        reg.register(
            FetchWebpageTool(
                artifacts_dir=self.settings.artifacts_dir, offline_mock=offline_mock
            )
        )
        reg.register(ReadArtifactTool(artifacts_dir=self.settings.artifacts_dir))

        # Deep Research workflow tool (wraps v1 orchestrator)
        research_registry = ToolRegistry(timeout_seconds=self.settings.tool_timeout_seconds)
        for tname in ("web_search", "fetch_webpage", "read_artifact"):
            t = reg.get(tname)
            if t is not None:
                research_registry.register(t)
        orchestrator = DeepResearchOrchestrator(
            settings=self.settings,
            router=self.router,
            tools=research_registry,
            store=self.store,
        )
        reg.register(DeepResearchTool(orchestrator))

        # Merge external MCP / custom tools if provided
        if extra_tools is not None:
            for meta in extra_tools.list_metadata():
                tool = extra_tools.get(meta["name"])
                if tool is not None and reg.get(tool.name) is None:
                    reg.register(tool)

        # Subagent delegation tool
        sub_tool = InvokeSubagentTool(
            settings=self.settings,
            router=self.router,
            parent_tools=reg,
        )
        if target_root == self.workspace_root:
            self.subagent_tool = sub_tool
        reg.register(sub_tool)
        return reg

    def _get_session_scope(
        self, session: AgentSession
    ) -> tuple[Path, ToolRegistry, PolicyEngine, UpdatePlanTool, InvokeSubagentTool]:
        """Return workspace_root, ToolRegistry, and PolicyEngine scoped to the session (supports isolated worktrees)."""
        sess_root = Path(session.workspace_root).resolve()
        if sess_root == self.workspace_root:
            return (
                self.workspace_root,
                self.tools,
                self.policy,
                self.plan_tool,
                self.subagent_tool,
            )
        cached = self._scoped_tools.get(sess_root)
        if cached is not None:
            reg, pol, p_tool, s_tool = cached
            s_tool.router = self.router
            return sess_root, reg, pol, p_tool, s_tool

        p_tool = UpdatePlanTool()
        fs_state = WorkspaceFileState()
        reg = self._build_tool_registry(
            sess_root,
            extra_tools=self.tools,
            plan_tool=p_tool,
            file_state=fs_state,
        )
        pol = PolicyEngine(
            workspace_root=sess_root,
            sandbox_enabled=self.sandbox.name != "noop",
        )
        s_tool = reg.get("invoke_subagent")
        assert isinstance(s_tool, InvokeSubagentTool)
        self._scoped_tools[sess_root] = (reg, pol, p_tool, s_tool)
        return sess_root, reg, pol, p_tool, s_tool

    # =====================================================================
    # Pub/Sub & Reactive Control
    # =====================================================================

    def subscribe(self, session_id: str) -> asyncio.Queue[AgentEvent]:
        q: asyncio.Queue[AgentEvent] = asyncio.Queue()
        self._event_queues.setdefault(session_id, []).append(q)
        return q

    def unsubscribe(self, session_id: str, q: asyncio.Queue[AgentEvent]) -> None:
        qs = self._event_queues.get(session_id, [])
        if q in qs:
            qs.remove(q)

    async def _emit(self, session_id: str, event_type: str, data: dict[str, Any]) -> AgentEvent:
        evt = await self.store.append_event(session_id, event_type, data)
        for q in list(self._event_queues.get(session_id, [])):
            await q.put(evt)
        return evt

    def is_running(self, session_id: str) -> bool:
        t = self._active_tasks.get(session_id)
        return t is not None and not t.done()

    def steer(self, session_id: str, message: str) -> None:
        """Queue a mid-run user steering message to be injected before the next LLM step."""
        self._steering_queues.setdefault(session_id, []).append(message)

    def cancel(self, session_id: str) -> bool:
        """Request immediate cancellation of an in-flight turn (including pending approvals)."""
        ev = self._cancel_events.get(session_id)
        if ev is not None:
            ev.set()
        # Wake any waiting approval futures with cancellation
        for key, fut in list(self._approval_futures.items()):
            if key[0] == session_id and not fut.done():
                fut.cancel()
        task = self._active_tasks.get(session_id)
        if task is not None and not task.done():
            task.cancel()
            return True
        return ev is not None

    async def resolve_approval(
        self,
        session_id: str,
        call_id: str,
        decision: ApprovalDecision,
        reason: str = "",
    ) -> bool:
        fut = self._approval_futures.get((session_id, call_id))
        if fut is None or fut.done():
            return False
        fut.set_result((decision, reason))
        return True

    async def shutdown(self) -> None:
        for sid in list(self._active_tasks):
            self.cancel(sid)
        await self.task_manager.close_all()

    # =====================================================================
    # Session Lifecycle
    # =====================================================================

    async def create_session(
        self,
        title: str = "New Session",
        mode: SessionMode = "code",
        approval_mode: ApprovalMode | None = None,
        isolated_worktree: bool = False,
        initial_context_message: str | None = None,
        source_research_id: str | None = None,
    ) -> AgentSession:
        session_id = f"ag_{uuid.uuid4().hex[:10]}"
        target_root = self.workspace_root
        wt_branch: str | None = None
        wt_path_str: str | None = None

        if isolated_worktree:
            wt = await self.worktrees.create(session_id)
            target_root = wt.path
            wt_branch = wt.branch
            wt_path_str = str(wt.path)

        sys_prompt = build_static_system_prompt(target_root)
        messages: list[dict[str, Any]] = [{"role": "system", "content": sys_prompt}]
        if initial_context_message:
            messages.append({"role": "user", "content": initial_context_message})

        session = AgentSession(
            session_id=session_id,
            title=title,
            workspace_root=str(target_root),
            mode=mode,
            approval_mode=approval_mode or self.settings.approval_mode,
            messages=messages,
            worktree_branch=wt_branch,
            worktree_path=wt_path_str,
            source_research_id=source_research_id,
        )
        # Create an initial checkpoint for isolated worktrees so diffs are immediately trackable
        if isolated_worktree:
            ckpt = await self.checkpoints.create(
                session_id=session_id,
                workspace_root=target_root,
                label=f"worktree init ({wt_branch})",
            )
            await self.store.save_checkpoint(ckpt)
            session.active_checkpoint_id = ckpt.checkpoint_id

        await self.store.save_agent_session(session)
        return session

    async def merge_session_worktree(
        self, session_id: str, commit_message: str | None = None
    ) -> dict[str, str]:
        session = await self.store.get_agent_session(session_id)
        if session is None:
            raise ValueError(f"Session '{session_id}' not found.")
        if not session.worktree_path or not session.worktree_branch:
            raise ValueError("This session is not running in an isolated worktree.")
        res = await self.worktrees.merge_to_main(
            worktree_path=Path(session.worktree_path),
            branch=session.worktree_branch,
            commit_message=commit_message,
        )
        await self._emit(session_id, "worktree_merged", res)
        return res

    async def remove_session_worktree(self, session_id: str) -> str:
        session = await self.store.get_agent_session(session_id)
        if session is None:
            raise ValueError(f"Session '{session_id}' not found.")
        if not session.worktree_path:
            raise ValueError("This session has no isolated worktree.")
        wt_path = Path(session.worktree_path).resolve()
        msg = await self.worktrees.remove(wt_path, branch=session.worktree_branch)
        self._scoped_tools.pop(wt_path, None)
        session.worktree_path = None
        session.worktree_branch = None
        session.workspace_root = str(self.workspace_root)
        await self.store.save_agent_session(session)
        await self._emit(session_id, "worktree_removed", {"message": msg})
        return msg

    async def update_session_settings(
        self,
        session_id: str,
        mode: SessionMode | None = None,
        approval_mode: ApprovalMode | None = None,
        title: str | None = None,
    ) -> AgentSession:
        session = await self.store.get_agent_session(session_id)
        if session is None:
            raise ValueError(f"Session '{session_id}' not found.")
        if mode is not None:
            session.mode = mode
        if approval_mode is not None:
            session.approval_mode = approval_mode
        if title is not None and title.strip():
            session.title = title.strip()[:120]
        await self.store.save_agent_session(session)
        return session

    async def delete_session(self, session_id: str) -> bool:
        self.cancel(session_id)
        session = await self.store.get_agent_session(session_id)
        if session is None:
            return False
        if session.worktree_path:
            wt_path = Path(session.worktree_path).resolve()
            try:
                await self.worktrees.remove(wt_path, branch=session.worktree_branch)
            except (OSError, RuntimeError):
                self._scoped_tools.pop(wt_path, None)
            else:
                self._scoped_tools.pop(wt_path, None)
        return await self.store.delete_agent_session(session_id)

    async def switch_workspace(self, new_root: Path) -> Path:
        """Hot-switch the active primary workspace while preserving mounted MCP tools."""
        resolved = new_root.expanduser().resolve()
        if not resolved.exists() or not resolved.is_dir():
            raise ValueError(f"Directory does not exist: '{resolved}'")

        # Ensure outgoing workspace is always remembered in recent workspaces
        await self.store.record_workspace(self.workspace_root)

        # Preserve any live MCP tools mounted on current registry
        mcp_extra = ToolRegistry(timeout_seconds=self.settings.tool_timeout_seconds)
        for meta in self.tools.list_metadata():
            if str(meta.get("source", "")).startswith("mcp:"):
                t = self.tools.get(meta["name"])
                if t is not None:
                    mcp_extra.register(t)

        self.workspace_root = resolved
        self.settings.workspace_root = resolved
        self.policy = PolicyEngine(
            workspace_root=resolved,
            sandbox_enabled=self.sandbox.name != "noop",
        )
        self.worktrees = WorktreeManager(resolved)
        self.file_state = WorkspaceFileState()
        self.tools = self._build_tool_registry(resolved, extra_tools=mcp_extra)
        await self.store.record_workspace(resolved)
        return resolved

    async def generate_commit_message(self, session_id: str) -> str:
        """Generate a concise Conventional Commit message from the session's current diff."""
        _, diff_text, files = await self.get_diff_structured(session_id)
        if not diff_text.strip():
            raise ValueError("No workspace changes found to generate a commit message.")

        file_summary = "\n".join(
            f"- {f['path']} ({f['status']}, +{f['added']} -{f['removed']})" for f in files[:30]
        )
        messages = [
            {
                "role": "system",
                "content": (
                    "You are PRISM_COMMIT_GEN. Write ONE concise Conventional Commit subject line "
                    "(max 72 chars, e.g. 'feat(auth): handle token refresh timeout'). "
                    "Return ONLY the commit message string without quotes or markdown fences."
                ),
            },
            {
                "role": "user",
                "content": f"Changed files:\n{file_summary}\n\nDiff excerpt:\n{diff_text[:8000]}",
            },
        ]
        resp = await self.router.complete(messages, tier="fast", temperature=0.1)
        line = resp.content.strip().splitlines()[0].strip("`\"' ")
        return line[:120] or "chore: update workspace files"

    async def create_pull_request(
        self,
        session_id: str,
        title: str,
        body: str = "",
        base: str | None = None,
    ) -> dict[str, str]:
        """Push current feature/worktree branch and open a GitHub PR via `gh pr create`."""
        import shutil

        session = await self.store.get_agent_session(session_id)
        if session is None:
            raise ValueError(f"Session '{session_id}' not found.")
        gh_bin = shutil.which("gh")
        if not gh_bin:
            raise RuntimeError("GitHub CLI (`gh`) is not installed or not on PATH.")

        sess_root = Path(session.workspace_root).resolve()

        async def _run(cmd: list[str]) -> tuple[int, str, str]:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                cwd=str(sess_root),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            out, err = await proc.communicate()
            return (
                proc.returncode or 0,
                out.decode("utf-8", errors="replace").strip(),
                err.decode("utf-8", errors="replace").strip(),
            )

        code_br, branch, err_br = await _run(["git", "rev-parse", "--abbrev-ref", "HEAD"])
        if code_br != 0 or not branch:
            raise RuntimeError(f"Unable to determine Git branch: {err_br}")
        if branch in {"main", "master"}:
            raise ValueError(
                f"Currently on '{branch}'. Create a Worktree Thread or feature branch before opening a PR."
            )

        # Ensure branch is pushed to origin
        code_push, _, err_push = await _run(
            ["git", "-c", "http.version=HTTP/1.1", "push", "-u", "origin", branch]
        )
        if code_push != 0:
            raise RuntimeError(f"git push failed: {err_push}")

        pr_cmd = [gh_bin, "pr", "create", "--title", title.strip(), "--body", body.strip() or "Created by PrismAgent."]
        if base:
            pr_cmd.extend(["--base", base.strip()])
        code_pr, out_pr, err_pr = await _run(pr_cmd)
        if code_pr != 0:
            raise RuntimeError(f"gh pr create failed: {err_pr or out_pr}")

        pr_url = out_pr.splitlines()[-1].strip() if out_pr else ""
        await self._emit(session_id, "pr_created", {"branch": branch, "title": title, "url": pr_url})
        return {"branch": branch, "title": title.strip(), "url": pr_url}

    async def compact_session(self, session_id: str) -> dict[str, Any]:
        session = await self.store.get_agent_session(session_id)
        if session is None:
            raise ValueError(f"Session '{session_id}' not found.")
        new_msgs, meta = await self.context_engine.prepare(
            session.messages, self.router, force_l2=True
        )
        if meta:
            session.messages = new_msgs
            await self.store.save_agent_session(session)
            await self._emit(session_id, "context_compacted", meta)
            return meta
        return {"level": "noop", "message": "Conversation too short to compact."}

    async def get_diff(self, session_id: str) -> tuple[str | None, str]:
        session = await self.store.get_agent_session(session_id)
        if session is None:
            raise ValueError(f"Session '{session_id}' not found.")
        if not session.active_checkpoint_id:
            return None, ""
        ckpt = await self.store.get_checkpoint(session.active_checkpoint_id)
        if ckpt is None:
            return None, ""
        return ckpt.checkpoint_id, await self.checkpoints.diff_since(ckpt)

    async def get_diff_structured(
        self, session_id: str
    ) -> tuple[str | None, str, list[dict[str, Any]]]:
        ckpt_id, diff_text = await self.get_diff(session_id)
        files = self.checkpoints.split_unified_diff(diff_text)
        return ckpt_id, diff_text, files

    async def undo_file(
        self, session_id: str, path: str, checkpoint_id: str | None = None
    ) -> str:
        session = await self.store.get_agent_session(session_id)
        if session is None:
            raise ValueError(f"Session '{session_id}' not found.")
        target_id = checkpoint_id or session.active_checkpoint_id
        if not target_id:
            raise ValueError("No checkpoint available to revert file.")
        ckpt = await self.store.get_checkpoint(target_id)
        if ckpt is None:
            raise ValueError(f"Checkpoint '{target_id}' not found.")
        msg = await self.checkpoints.restore_file(ckpt, path)
        await self._emit(
            session_id,
            "file_reverted",
            {"checkpoint_id": ckpt.checkpoint_id, "path": path, "message": msg},
        )
        return msg

    async def commit_workspace(
        self, session_id: str, message: str, paths: list[str] | None = None
    ) -> dict[str, str]:
        session = await self.store.get_agent_session(session_id)
        if session is None:
            raise ValueError(f"Session '{session_id}' not found.")
        sess_root = Path(session.workspace_root).resolve()
        result = await self.checkpoints.commit_changes(
            workspace_root=sess_root,
            message=message,
            paths=paths,
        )
        # Refresh checkpoint baseline to the newly committed tree
        new_ckpt = await self.checkpoints.create(
            session_id=session_id,
            workspace_root=sess_root,
            label=f"commit {result['commit_sha']}: {message[:60]}",
        )
        await self.store.save_checkpoint(new_ckpt)
        session.active_checkpoint_id = new_ckpt.checkpoint_id
        await self.store.save_agent_session(session)
        await self._emit(
            session_id,
            "workspace_committed",
            {**result, "checkpoint_id": new_ckpt.checkpoint_id},
        )
        return result

    async def list_approval_rules(self) -> list[ApprovalRule]:
        return await self.store.list_approval_rules(str(self.workspace_root))

    async def add_approval_rule(
        self,
        pattern: str,
        effect: RuleEffect = "allow",
        scope: RuleScope = "workspace",
    ) -> ApprovalRule:
        clean = pattern.strip()
        if not clean:
            raise ValueError("Rule pattern cannot be empty.")
        rule = ApprovalRule(
            rule_id=f"rule_{uuid.uuid4().hex[:10]}",
            pattern=clean,
            effect=effect,
            scope=scope,
            workspace_root="" if scope == "global" else str(self.workspace_root),
        )
        return await self.store.save_approval_rule(rule)

    async def delete_approval_rule(self, rule_id: str) -> bool:
        return await self.store.delete_approval_rule(rule_id)

    async def update_plan_steps(
        self, session_id: str, steps: list[PlanStep]
    ) -> AgentSession:
        session = await self.store.get_agent_session(session_id)
        if session is None:
            raise ValueError(f"Session '{session_id}' not found.")
        session.plan_steps = steps
        await self.store.save_agent_session(session)
        await self._emit(
            session_id,
            "plan_updated",
            {"steps": [s.model_dump() for s in steps]},
        )
        return session

    async def exec_terminal_command(
        self,
        command: str,
        cwd: str = ".",
        session_id: str | None = None,
        timeout_seconds: float = 60.0,
    ) -> dict[str, Any]:
        """Run an interactive user shell command inside the active workspace or session worktree."""
        import time

        clean_cmd = command.strip()
        if not clean_cmd:
            raise ValueError("Command cannot be empty.")

        base_root = self.workspace_root
        if session_id:
            sess = await self.store.get_agent_session(session_id)
            if sess is not None:
                candidate_root = Path(sess.workspace_root).resolve()
                if candidate_root.exists():
                    base_root = candidate_root

        work_dir = assert_workspace_path(base_root, cwd or ".")
        if not work_dir.is_dir():
            work_dir = base_root

        # Handle standalone `cd <path>` statefully inside workspace jail
        if clean_cmd == "cd" or clean_cmd.startswith("cd "):
            target_arg = clean_cmd[2:].strip() or "."
            new_dir = (
                base_root
                if target_arg in {"~", "/"}
                else assert_workspace_path(base_root, str((work_dir / target_arg).resolve()))
            )
            if not new_dir.exists() or not new_dir.is_dir():
                raise ValueError(f"Directory not found: '{target_arg}'")
            rel_cwd = new_dir.relative_to(base_root).as_posix()
            return {
                "command": clean_cmd,
                "cwd": rel_cwd or ".",
                "exit_code": 0,
                "stdout": "",
                "stderr": "",
                "duration_ms": 1.0,
            }

        started = time.perf_counter()
        proc = await asyncio.create_subprocess_shell(
            clean_cmd,
            cwd=str(work_dir),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            raw_out, raw_err = await asyncio.wait_for(
                proc.communicate(), timeout=min(max(timeout_seconds, 1.0), 120.0)
            )
            exit_code = int(proc.returncode or 0)
        except TimeoutError:
            proc.kill()
            await proc.communicate()
            raw_out = b""
            raw_err = f"Command timed out after {int(timeout_seconds)}s.".encode()
            exit_code = 124

        duration_ms = round((time.perf_counter() - started) * 1000.0, 1)
        rel_cwd = work_dir.relative_to(base_root).as_posix()
        return {
            "command": clean_cmd,
            "cwd": rel_cwd or ".",
            "exit_code": exit_code,
            "stdout": raw_out[:65_536].decode("utf-8", errors="replace"),
            "stderr": raw_err[:65_536].decode("utf-8", errors="replace"),
            "duration_ms": duration_ms,
        }

    # =====================================================================
    # v0.8 Best-of-N Parallel Worktree Arena
    # =====================================================================

    async def start_arena(
        self,
        prompt: str,
        candidates_spec: list[dict[str, str]] | None = None,
        verify_command: str = "",
        title: str | None = None,
    ) -> ArenaRun:
        clean_prompt = prompt.strip()
        if not clean_prompt:
            raise ValueError("Arena prompt cannot be empty.")

        specs = candidates_spec or [
            {
                "label": "Candidate A · Reasoning",
                "tier": "reasoning",
                "extra_instruction": "Prioritize clean, minimal, well-tested changes.",
            },
            {
                "label": "Candidate B · Alternative",
                "tier": "fast",
                "extra_instruction": "Explore an alternative, concise architecture or refactoring path.",
            },
        ]
        if len(specs) < 2 or len(specs) > 4:
            raise ValueError("Arena requires between 2 and 4 candidates.")

        arena_id = f"arena_{uuid.uuid4().hex[:8]}"
        arena_title = (title or clean_prompt[:72]).strip()
        created_candidates: list[ArenaCandidate] = []

        for idx, spec in enumerate(specs, start=1):
            label = str(spec.get("label") or f"Candidate {idx}").strip()[:60]
            tier_val = "fast" if spec.get("tier") == "fast" else "reasoning"
            extra = str(spec.get("extra_instruction") or "").strip()

            sess = await self.create_session(
                title=f"[Arena] {label}: {arena_title[:40]}",
                mode="code",
                approval_mode="full-auto",
                isolated_worktree=True,
            )
            full_prompt = (
                f"{clean_prompt}\n\n[Candidate Strategy — {label}]: {extra}"
                if extra
                else clean_prompt
            )
            self.start_turn_background(sess.session_id, full_prompt, tier=tier_val)
            created_candidates.append(
                ArenaCandidate(
                    label=label,
                    session_id=sess.session_id,
                    tier=tier_val,
                    extra_instruction=extra,
                    worktree_branch=sess.worktree_branch,
                )
            )

        arena = ArenaRun(
            arena_id=arena_id,
            title=arena_title,
            prompt=clean_prompt,
            workspace_root=str(self.workspace_root),
            verify_command=verify_command.strip(),
            status="running",
            candidates=created_candidates,
        )
        await self.store.save_arena_run(arena)
        return arena

    async def get_arena_detail(self, arena_id: str) -> dict[str, Any]:
        arena = await self.store.get_arena_run(arena_id)
        if arena is None:
            raise ValueError(f"Arena '{arena_id}' not found.")

        hydrated: list[dict[str, Any]] = []
        any_running = False
        for c in arena.candidates:
            sess = await self.store.get_agent_session(c.session_id)
            if sess is None:
                hydrated.append(
                    {
                        **c.model_dump(),
                        "session_status": "deleted",
                        "total_tokens": 0,
                        "estimated_cost_usd": 0.0,
                        "summary": "",
                        "diff": "",
                        "files": [],
                        "added": 0,
                        "removed": 0,
                    }
                )
                continue

            if sess.status in {"running", "awaiting_approval"} or self.is_running(c.session_id):
                any_running = True

            last_asst = ""
            for m in reversed(sess.messages):
                if m.get("role") == "assistant" and isinstance(m.get("content"), str) and m["content"].strip():
                    last_asst = m["content"].strip()
                    break

            try:
                _, diff_text, files = await self.get_diff_structured(c.session_id)
            except (ValueError, RuntimeError):
                diff_text, files = "", []

            total_added = sum(int(f.get("added", 0)) for f in files)
            total_removed = sum(int(f.get("removed", 0)) for f in files)
            hydrated.append(
                {
                    **c.model_dump(),
                    "session_status": sess.status,
                    "error": sess.error,
                    "total_tokens": sess.total_tokens,
                    "cached_tokens": sess.cached_tokens,
                    "estimated_cost_usd": sess.estimated_cost_usd,
                    "summary": last_asst[:1200],
                    "diff": diff_text,
                    "files": files,
                    "added": total_added,
                    "removed": total_removed,
                }
            )

        if arena.status == "running" and not any_running:
            arena.status = "ready"
            await self.store.save_arena_run(arena)

        return {
            **arena.model_dump(),
            "candidates": hydrated,
        }

    async def verify_arena(
        self, arena_id: str, command: str | None = None
    ) -> dict[str, Any]:
        arena = await self.store.get_arena_run(arena_id)
        if arena is None:
            raise ValueError(f"Arena '{arena_id}' not found.")
        cmd = (command if command is not None else arena.verify_command).strip()
        if not cmd:
            raise ValueError("Verification command cannot be empty.")
        arena.verify_command = cmd

        async def _verify_one(cand: ArenaCandidate) -> None:
            try:
                res = await self.exec_terminal_command(
                    command=cmd, cwd=".", session_id=cand.session_id, timeout_seconds=90.0
                )
                cand.verify_result = res
            except Exception as exc:  # noqa: BLE001
                cand.verify_result = {
                    "command": cmd,
                    "exit_code": 1,
                    "stdout": "",
                    "stderr": str(exc),
                    "duration_ms": 0.0,
                }

        await asyncio.gather(*(_verify_one(c) for c in arena.candidates))
        await self.store.save_arena_run(arena)
        return await self.get_arena_detail(arena_id)

    async def pick_arena_winner(
        self,
        arena_id: str,
        winner_session_id: str,
        commit_message: str | None = None,
        cleanup_losers: bool = True,
    ) -> dict[str, Any]:
        arena = await self.store.get_arena_run(arena_id)
        if arena is None:
            raise ValueError(f"Arena '{arena_id}' not found.")
        valid_ids = {c.session_id for c in arena.candidates}
        if winner_session_id not in valid_ids:
            raise ValueError(f"Session '{winner_session_id}' is not a candidate in arena '{arena_id}'.")

        merge_res = await self.merge_session_worktree(
            winner_session_id,
            commit_message=commit_message or f"feat(arena): merge {arena.title[:60]}",
        )
        cleaned: list[str] = []
        if cleanup_losers:
            for c in arena.candidates:
                if c.session_id != winner_session_id:
                    try:
                        await self.remove_session_worktree(c.session_id)
                        cleaned.append(c.session_id)
                    except (ValueError, RuntimeError):
                        pass

        arena.status = "completed"
        arena.winner_session_id = winner_session_id
        arena.winner_merge_message = merge_res.get("message", "")
        await self.store.save_arena_run(arena)
        return {
            "arena_id": arena_id,
            "winner_session_id": winner_session_id,
            "merge": merge_res,
            "cleaned_losers": cleaned,
        }

    async def delete_arena(self, arena_id: str) -> bool:
        arena = await self.store.get_arena_run(arena_id)
        if arena is None:
            return False
        for c in arena.candidates:
            await self.delete_session(c.session_id)
        return await self.store.delete_arena_run(arena_id)

    async def list_checkpoints(self, session_id: str) -> list[dict[str, Any]]:
        session = await self.store.get_agent_session(session_id)
        if session is None:
            raise ValueError(f"Session '{session_id}' not found.")
        ckpts = await self.store.list_checkpoints(session_id)
        return [
            {
                **c.model_dump(),
                "is_active": c.checkpoint_id == session.active_checkpoint_id,
            }
            for c in ckpts
        ]

    async def fork_session(
        self,
        session_id: str,
        up_to_message_index: int | None = None,
        title: str | None = None,
        isolated_worktree: bool = False,
    ) -> AgentSession:
        """Clone an existing session up to a specific message index (optionally into an isolated worktree)."""
        source = await self.store.get_agent_session(session_id)
        if source is None:
            raise ValueError(f"Session '{session_id}' not found.")

        new_id = f"ag_{uuid.uuid4().hex[:10]}"
        target_root = Path(source.workspace_root).resolve()
        wt_branch: str | None = None
        wt_path_str: str | None = None

        if isolated_worktree:
            wt = await self.worktrees.create(new_id)
            target_root = wt.path
            wt_branch = wt.branch
            wt_path_str = str(wt.path)

        msgs = list(source.messages)
        if up_to_message_index is not None and msgs:
            end_idx = max(0, min(up_to_message_index, len(msgs) - 1))
            # Never split an assistant(tool_calls) message from its trailing tool results
            while end_idx + 1 < len(msgs) and msgs[end_idx + 1].get("role") == "tool":
                end_idx += 1
            cloned_msgs = [dict(m) for m in msgs[: end_idx + 1]]
        else:
            cloned_msgs = [dict(m) for m in msgs]

        if not cloned_msgs or cloned_msgs[0].get("role") != "system":
            cloned_msgs.insert(
                0, {"role": "system", "content": build_static_system_prompt(target_root)}
            )

        fork_title = (title or f"Fork · {source.title}").strip()[:120]
        forked = AgentSession(
            session_id=new_id,
            title=fork_title,
            workspace_root=str(target_root),
            mode=source.mode,
            approval_mode=source.approval_mode,
            messages=cloned_msgs,
            plan_steps=list(source.plan_steps),
            session_allowlist=list(source.session_allowlist),
            worktree_branch=wt_branch,
            worktree_path=wt_path_str,
            source_research_id=source.source_research_id,
        )

        ckpt = await self.checkpoints.create(
            session_id=new_id,
            workspace_root=target_root,
            label=f"fork from {session_id[:10]}",
        )
        await self.store.save_checkpoint(ckpt)
        forked.active_checkpoint_id = ckpt.checkpoint_id
        await self.store.save_agent_session(forked)
        return forked

    async def edit_and_resend(
        self,
        session_id: str,
        message_index: int,
        content: str,
        tier: str = "reasoning",
    ) -> dict[str, Any]:
        """Rewind conversation history to message_index and re-run with edited user prompt."""
        clean = content.strip()
        if not clean:
            raise ValueError("Edited message content cannot be empty.")

        self.cancel(session_id)
        session = await self.store.get_agent_session(session_id)
        if session is None:
            raise ValueError(f"Session '{session_id}' not found.")
        if message_index < 0 or message_index >= len(session.messages):
            raise ValueError(f"Invalid message_index: {message_index}")
        if session.messages[message_index].get("role") != "user":
            raise ValueError("Only user messages can be edited and resent.")

        session.messages = list(session.messages[:message_index])
        session.pending_approvals = []
        session.error = None
        session.status = "idle"
        await self.store.save_agent_session(session)
        await self._emit(
            session_id,
            "history_rewound",
            {"message_index": message_index, "remaining_messages": len(session.messages)},
        )
        self.start_turn_background(session_id, clean, tier=tier)
        return {
            "session_id": session_id,
            "status": "running",
            "rewound_to": message_index,
            "stream_url": f"/api/sessions/{session_id}/stream",
        }

    async def undo(self, session_id: str, checkpoint_id: str | None = None) -> str:
        session = await self.store.get_agent_session(session_id)
        if session is None:
            raise ValueError(f"Session '{session_id}' not found.")
        target_id = checkpoint_id or session.active_checkpoint_id
        if not target_id:
            ckpts = await self.store.list_checkpoints(session_id)
            if not ckpts:
                raise ValueError("No checkpoint available to undo.")
            target_id = ckpts[0].checkpoint_id
        ckpt = await self.store.get_checkpoint(target_id)
        if ckpt is None:
            raise ValueError(f"Checkpoint '{target_id}' not found.")
        msg = await self.checkpoints.restore(ckpt)
        session.active_checkpoint_id = ckpt.checkpoint_id
        await self.store.save_agent_session(session)
        await self._emit(
            session_id,
            "checkpoint_restored",
            {"checkpoint_id": ckpt.checkpoint_id, "message": msg},
        )
        return msg

    # =====================================================================
    # Core Multi-Turn ReAct Execution Loop
    # =====================================================================

    def start_turn_background(
        self,
        session_id: str,
        user_input: str,
        tier: str = "reasoning",
        images: list[dict[str, Any]] | None = None,
    ) -> asyncio.Task[AgentSession]:
        task = asyncio.create_task(
            self.run_turn(session_id, user_input, tier=tier, images=images)
        )
        self._active_tasks[session_id] = task
        task.add_done_callback(lambda _t: self._active_tasks.pop(session_id, None))
        return task

    async def run_turn(
        self,
        session_id: str,
        user_input: str,
        tier: str = "reasoning",
        images: list[dict[str, Any]] | None = None,
    ) -> AgentSession:
        session = await self.store.get_agent_session(session_id)
        if session is None:
            raise ValueError(f"Session '{session_id}' not found.")

        cancel_event = asyncio.Event()
        self._cancel_events[session_id] = cancel_event
        turn_id = f"turn_{uuid.uuid4().hex[:8]}"

        sess_root, sess_tools, sess_policy, sess_plan_tool, sess_subagent_tool = (
            self._get_session_scope(session)
        )

        # Wire live callbacks for update_plan and invoke_subagent
        async def _on_plan(steps: list[PlanStep]) -> None:
            session.plan_steps = steps
            await self.store.save_agent_session(session)
            await self._emit(
                session_id,
                "plan_updated",
                {"steps": [s.model_dump() for s in steps]},
            )

        async def _on_subagent(payload: dict[str, Any]) -> None:
            await self._emit(session_id, "subagent_event", payload)

        sess_plan_tool.set_callback(_on_plan)
        sess_subagent_tool.set_event_callback(_on_subagent)

        if session.title == "New Session":
            clean_title = user_input.strip()
            if not clean_title and images:
                clean_title = f"[Image] {images[0].get('name', 'screenshot')}"
            if clean_title:
                session.title = clean_title[:60]

        # 1. Create non-invasive workspace checkpoint before turn mutations
        ckpt = await self.checkpoints.create(
            session_id=session_id,
            workspace_root=sess_root,
            label=(user_input.strip() or "image turn")[:80],
        )
        await self.store.save_checkpoint(ckpt)
        session.active_checkpoint_id = ckpt.checkpoint_id

        # 2. Append user message + dynamic runtime context note (supports multimodal images)
        env_note = get_workspace_snapshot_note(
            sess_root, session.mode, session.approval_mode
        )
        text_body = f"{env_note}\n{user_input.strip() or 'Please inspect the attached image(s).'}"
        valid_images = [
            img for img in (images or []) if str(img.get("data_url", "")).startswith("data:image/")
        ]
        if valid_images:
            multimodal_content: list[dict[str, Any]] = [{"type": "text", "text": text_body}]
            for img in valid_images:
                multimodal_content.append(
                    {
                        "type": "image_url",
                        "image_url": {"url": str(img["data_url"])},
                    }
                )
            session.messages.append({"role": "user", "content": multimodal_content})
        else:
            session.messages.append({"role": "user", "content": text_body})
        session.status = "running"
        session.error = None
        await self.store.save_agent_session(session)
        await self._emit(
            session_id,
            "turn_start",
            {
                "turn_id": turn_id,
                "checkpoint_id": ckpt.checkpoint_id,
                "user_input": user_input,
                "mode": session.mode,
                "approval_mode": session.approval_mode,
            },
        )

        doom = DoomLoopDetector(max_identical_calls=3, max_consecutive_errors=4)
        model_tier = "fast" if tier == "fast" else "reasoning"

        try:
            for step in range(1, self.settings.max_agent_steps + 1):
                if cancel_event.is_set():
                    raise asyncio.CancelledError("Cancelled before step.")

                # 3. Drain any user Steering messages queued mid-run
                steered = self._steering_queues.pop(session_id, [])
                for msg_text in steered:
                    session.messages.append(
                        {"role": "user", "content": f"[User Steering]: {msg_text}"}
                    )
                    await self._emit(session_id, "steering_injected", {"content": msg_text})

                # 4. Token-aware, tool-pair-safe L1/L2 compaction
                session.messages, comp_meta = await self.context_engine.prepare(
                    session.messages, self.router
                )
                if comp_meta:
                    await self.store.add_trace(
                        TraceRecord(
                            session_id=session_id,
                            agent_name="PrismAgent",
                            step_type="compaction",
                            detail=comp_meta,
                            status="ok",
                        )
                    )
                    await self._emit(session_id, "context_compacted", comp_meta)

                # 5. Filter tool schemas by active mode (plan mode disables write/exec)
                tool_schemas = sess_tools.openai_schemas(mode=session.mode)

                # 6. Stream LLM response (reasoning + text + tool calls)
                async def _on_reasoning(delta: str, cur_step: int = step) -> None:
                    await self._emit(
                        session_id, "reasoning_delta", {"delta": delta, "step": cur_step}
                    )

                async def _on_text(delta: str, cur_step: int = step) -> None:
                    await self._emit(
                        session_id, "text_delta", {"delta": delta, "step": cur_step}
                    )

                async def _on_tc_start(
                    call_id: str, tool_name: str, cur_step: int = step
                ) -> None:
                    await self._emit(
                        session_id,
                        "tool_call_start",
                        {"call_id": call_id, "tool": tool_name, "step": cur_step},
                    )

                resp = await self.router.complete_stream(
                    messages=session.messages,
                    tier=model_tier,
                    tools=tool_schemas,
                    callbacks=StreamCallbacks(
                        on_reasoning_delta=_on_reasoning,
                        on_text_delta=_on_text,
                        on_tool_call_start=_on_tc_start,
                    ),
                    cancel_event=cancel_event,
                )

                # Record token usage & trace
                session.total_tokens += resp.usage.total_tokens
                session.cached_tokens += resp.usage.cached_prompt_tokens
                session.estimated_cost_usd = round(
                    session.estimated_cost_usd + resp.usage.estimated_cost_usd, 6
                )
                await self.store.add_trace(
                    TraceRecord(
                        session_id=session_id,
                        agent_name="PrismAgent",
                        step_type="llm_call",
                        model=resp.model,
                        detail={
                            "step": step,
                            "cached_tokens": resp.usage.cached_prompt_tokens,
                            "tool_calls": [tc.name for tc in resp.tool_calls],
                        },
                        prompt_tokens=resp.usage.prompt_tokens,
                        completion_tokens=resp.usage.completion_tokens,
                        latency_ms=resp.latency_ms,
                        estimated_cost_usd=resp.usage.estimated_cost_usd,
                        status="ok",
                    )
                )

                # 7. Final answer when no tool calls
                if not resp.tool_calls:
                    session.messages.append({"role": "assistant", "content": resp.content})
                    break

                # 8. Doom-loop guardrail
                loop_reason = doom.record_calls(resp.tool_calls)
                if loop_reason:
                    await self.store.add_trace(
                        TraceRecord(
                            session_id=session_id,
                            agent_name="PrismAgent",
                            step_type="guardrail",
                            detail={"reason": loop_reason, "step": step},
                            status="fallback",
                        )
                    )
                    session.messages.append({"role": "assistant", "content": resp.content})
                    session.messages.append(
                        {
                            "role": "user",
                            "content": (
                                f"[System Guardrail]: {loop_reason} "
                                "Stop repeating that call and summarize your findings or try a different approach."
                            ),
                        }
                    )
                    continue

                # 9. Record assistant tool_calls message
                session.messages.append(
                    {
                        "role": "assistant",
                        "content": resp.content,
                        "tool_calls": [
                            {
                                "id": tc.id,
                                "type": "function",
                                "function": {
                                    "name": tc.name,
                                    "arguments": json.dumps(tc.arguments, ensure_ascii=False),
                                },
                            }
                            for tc in resp.tool_calls
                        ],
                    }
                )
                await self.store.save_agent_session(session)

                # 10. Policy check, HITL approvals, and batched tool execution
                results = await self._authorize_and_execute(
                    session, resp.tool_calls, cancel_event, sess_tools, sess_policy
                )
                for res in results:
                    await self.store.add_trace(
                        TraceRecord(
                            session_id=session_id,
                            agent_name="PrismAgent",
                            step_type="tool_call",
                            detail={
                                "tool": res.tool_name,
                                "ok": res.ok,
                                "artifact_id": res.artifact_id,
                                "error": res.error,
                            },
                            latency_ms=res.latency_ms,
                            status="ok" if res.ok else "error",
                        )
                    )
                    await self._emit(
                        session_id,
                        "tool_result",
                        {
                            "call_id": res.tool_call_id,
                            "tool": res.tool_name,
                            "ok": res.ok,
                            "latency_ms": res.latency_ms,
                            "artifact_id": res.artifact_id,
                            "diff": res.diff,
                            "output_preview": res.output[:600],
                        },
                    )
                    session.messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": res.tool_call_id,
                            "name": res.tool_name,
                            "content": res.output,
                        }
                    )

                await self.store.save_agent_session(session)
                outcome_reason = doom.record_outcome(any(r.ok for r in results))
                if outcome_reason:
                    session.messages.append(
                        {
                            "role": "user",
                            "content": (
                                f"[System Guardrail]: {outcome_reason} "
                                "Stop retrying failed tools and report the blocker clearly to the user."
                            ),
                        }
                    )

            session.status = "idle"
            await self.store.save_agent_session(session)
            await self._emit(
                session_id,
                "turn_done",
                {
                    "turn_id": turn_id,
                    "total_tokens": session.total_tokens,
                    "cached_tokens": session.cached_tokens,
                    "estimated_cost_usd": session.estimated_cost_usd,
                    "checkpoint_id": session.active_checkpoint_id,
                },
            )
            return session

        except asyncio.CancelledError:
            self._repair_dangling_tool_calls(session.messages)
            session.pending_approvals.clear()
            session.status = "cancelled"
            await self.store.save_agent_session(session)
            await self._emit(session_id, "turn_cancelled", {"turn_id": turn_id})
            session.status = "idle"
            await self.store.save_agent_session(session)
            return session

        except Exception as exc:  # noqa: BLE001
            self._repair_dangling_tool_calls(session.messages)
            session.pending_approvals.clear()
            session.status = "failed"
            session.error = f"{type(exc).__name__}: {exc}"
            await self.store.save_agent_session(session)
            await self._emit(session_id, "error", {"error": session.error})
            return session

        finally:
            self._cancel_events.pop(session_id, None)
            sess_plan_tool.set_callback(None)
            sess_subagent_tool.set_event_callback(None)

    async def _authorize_and_execute(
        self,
        session: AgentSession,
        calls: list[ToolCallRequest],
        cancel_event: asyncio.Event,
        tools_reg: ToolRegistry | None = None,
        policy_eng: PolicyEngine | None = None,
    ) -> list[ToolExecutionResult]:
        active_tools = tools_reg or self.tools
        active_policy = policy_eng or self.policy
        approved_calls: list[ToolCallRequest] = []
        pre_denied: dict[str, ToolExecutionResult] = {}

        for tc in calls:
            if cancel_event.is_set():
                raise asyncio.CancelledError("Cancelled during authorization.")

            tool = active_tools.get(tc.name)
            if tool is None:
                approved_calls.append(tc)
                continue

            # Emit tool call detail with full parsed arguments
            await self._emit(
                session.session_id,
                "tool_call",
                {
                    "call_id": tc.id,
                    "tool": tc.name,
                    "arguments": tc.arguments,
                    "risk_level": tool.risk_level,
                },
            )

            persistent_rules = await self.store.list_approval_rules(str(self.workspace_root))
            decision = active_policy.evaluate(
                tool_name=tc.name,
                risk_level=tool.risk_level,
                arguments=tc.arguments,
                approval_mode=session.approval_mode,
                session_allowlist=session.session_allowlist,
                persistent_rules=persistent_rules,
            )

            if decision.action == "deny":
                pre_denied[tc.id] = ToolExecutionResult(
                    tool_call_id=tc.id,
                    tool_name=tc.name,
                    ok=False,
                    output=f"Policy denied '{tc.name}': {decision.reason}",
                    error="policy_denied",
                )
                continue

            if decision.action == "ask":
                suggested_rule = active_policy.suggest_rule_pattern(tc.name, tc.arguments)
                pending = PendingApproval(
                    call_id=tc.id,
                    tool_name=tc.name,
                    arguments=tc.arguments,
                    risk_level=tool.risk_level,
                    reason=decision.reason,
                    preview_diff=tool.preview_diff(tc.arguments),
                    suggested_rule=suggested_rule,
                )
                session.pending_approvals.append(pending)
                session.status = "awaiting_approval"
                await self.store.save_agent_session(session)
                await self._emit(
                    session.session_id,
                    "approval_required",
                    pending.model_dump(),
                )

                loop = asyncio.get_running_loop()
                fut: asyncio.Future[tuple[ApprovalDecision, str]] = loop.create_future()
                self._approval_futures[(session.session_id, tc.id)] = fut
                try:
                    user_decision, reject_reason = await fut
                finally:
                    self._approval_futures.pop((session.session_id, tc.id), None)
                    session.pending_approvals = [
                        p for p in session.pending_approvals if p.call_id != tc.id
                    ]
                    session.status = "running"
                    await self.store.save_agent_session(session)

                await self._emit(
                    session.session_id,
                    "approval_resolved",
                    {"call_id": tc.id, "decision": user_decision, "reason": reject_reason},
                )

                if user_decision == "reject":
                    msg = f"User rejected '{tc.name}'."
                    if reject_reason:
                        msg += f" Reason: {reject_reason}"
                    pre_denied[tc.id] = ToolExecutionResult(
                        tool_call_id=tc.id,
                        tool_name=tc.name,
                        ok=False,
                        output=msg,
                        error="user_rejected",
                    )
                    continue
                if user_decision == "approve_rule":
                    pat = (reject_reason or suggested_rule or "").strip()
                    if pat:
                        await self.add_approval_rule(
                            pattern=pat, effect="allow", scope="workspace"
                        )
                elif (
                    user_decision == "approve_session"
                    and decision.allowlist_key
                    and decision.allowlist_key not in session.session_allowlist
                ):
                    session.session_allowlist.append(decision.allowlist_key)
                    await self.store.save_agent_session(session)

            approved_calls.append(tc)

        async def _stream_out(stream_name: str, chunk: str) -> None:
            await self._emit(
                session.session_id,
                "tool_output_delta",
                {"stream": stream_name, "chunk": chunk},
            )

        executed_list = await active_tools.execute_batched(approved_calls, on_output=_stream_out)
        executed_map = {r.tool_call_id: r for r in executed_list}

        # Preserve exact original tool_call order
        ordered_results: list[ToolExecutionResult] = []
        for tc in calls:
            if tc.id in pre_denied:
                ordered_results.append(pre_denied[tc.id])
            elif tc.id in executed_map:
                ordered_results.append(executed_map[tc.id])
        return ordered_results

    @staticmethod
    def _repair_dangling_tool_calls(messages: list[dict[str, Any]]) -> None:
        """
        Ensure protocol invariant: every assistant(tool_calls) message has a matching
        role='tool' response for every tool_call_id (crucial after mid-run cancellation).
        """
        if not messages:
            return
        # Scan backwards from the tail for an incomplete assistant(tool_calls) turn
        responded_ids: set[str] = set()
        for idx in range(len(messages) - 1, -1, -1):
            msg = messages[idx]
            if msg.get("role") == "tool":
                responded_ids.add(str(msg.get("tool_call_id", "")))
                continue
            if msg.get("role") == "assistant" and msg.get("tool_calls"):
                for tc in msg["tool_calls"]:
                    tc_id = str(tc.get("id", ""))
                    if tc_id and tc_id not in responded_ids:
                        fn_name = (tc.get("function") or {}).get("name", "tool")
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": tc_id,
                                "name": fn_name,
                                "content": "Cancelled before tool completed.",
                            }
                        )
            break
