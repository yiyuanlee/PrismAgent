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
    PendingApproval,
    PlanStep,
    SessionMode,
    ToolCallRequest,
    ToolExecutionResult,
    TraceRecord,
)
from prismagent.security.policy import PolicyEngine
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
        self.context_engine = ContextEngine(
            artifacts_dir=self.settings.artifacts_dir,
            max_tokens=self.settings.max_context_tokens,
        )
        self.file_state = WorkspaceFileState()
        self.task_manager = TaskManager()
        self.plan_tool = UpdatePlanTool()
        self.tools = self._build_tool_registry(extra_tools)

        # In-memory reactive primitives per session
        self._event_queues: dict[str, list[asyncio.Queue[AgentEvent]]] = {}
        self._cancel_events: dict[str, asyncio.Event] = {}
        self._steering_queues: dict[str, list[str]] = {}
        self._approval_futures: dict[tuple[str, str], asyncio.Future[tuple[ApprovalDecision, str]]] = {}
        self._active_tasks: dict[str, asyncio.Task[AgentSession]] = {}

    def _build_tool_registry(self, extra_tools: ToolRegistry | None = None) -> ToolRegistry:
        reg = ToolRegistry(timeout_seconds=self.settings.tool_timeout_seconds)
        offline_mock = self.settings.llm_provider == "mock"

        # Workspace tools
        reg.register(ReadFileTool(self.workspace_root, self.file_state))
        reg.register(WriteFileTool(self.workspace_root, self.file_state))
        reg.register(EditFileTool(self.workspace_root, self.file_state))
        reg.register(GlobFilesTool(self.workspace_root))
        reg.register(GrepSearchTool(self.workspace_root, self.settings.artifacts_dir))
        reg.register(
            RunCommandTool(
                workspace_root=self.workspace_root,
                artifacts_dir=self.settings.artifacts_dir,
                sandbox=self.sandbox,
                task_manager=self.task_manager,
                allow_network=self.settings.allow_sandbox_network,
            )
        )
        reg.register(ManageTaskTool(self.task_manager))
        reg.register(self.plan_tool)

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
        self.subagent_tool = InvokeSubagentTool(
            settings=self.settings,
            router=self.router,
            parent_tools=reg,
        )
        reg.register(self.subagent_tool)
        return reg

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
    ) -> AgentSession:
        sys_prompt = build_static_system_prompt(self.workspace_root)
        session = AgentSession(
            session_id=f"ag_{uuid.uuid4().hex[:10]}",
            title=title,
            workspace_root=str(self.workspace_root),
            mode=mode,
            approval_mode=approval_mode or self.settings.approval_mode,
            messages=[{"role": "system", "content": sys_prompt}],
        )
        await self.store.save_agent_session(session)
        return session

    async def update_session_settings(
        self,
        session_id: str,
        mode: SessionMode | None = None,
        approval_mode: ApprovalMode | None = None,
    ) -> AgentSession:
        session = await self.store.get_agent_session(session_id)
        if session is None:
            raise ValueError(f"Session '{session_id}' not found.")
        if mode is not None:
            session.mode = mode
        if approval_mode is not None:
            session.approval_mode = approval_mode
        await self.store.save_agent_session(session)
        return session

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
        await self._emit(
            session_id,
            "checkpoint_restored",
            {"checkpoint_id": ckpt.checkpoint_id, "message": msg},
        )
        return msg

    # =====================================================================
    # Core Multi-Turn ReAct Execution Loop
    # =====================================================================

    def start_turn_background(self, session_id: str, user_input: str) -> asyncio.Task[AgentSession]:
        task = asyncio.create_task(self.run_turn(session_id, user_input))
        self._active_tasks[session_id] = task
        task.add_done_callback(lambda _t: self._active_tasks.pop(session_id, None))
        return task

    async def run_turn(
        self,
        session_id: str,
        user_input: str,
        tier: str = "reasoning",
    ) -> AgentSession:
        session = await self.store.get_agent_session(session_id)
        if session is None:
            raise ValueError(f"Session '{session_id}' not found.")

        cancel_event = asyncio.Event()
        self._cancel_events[session_id] = cancel_event
        turn_id = f"turn_{uuid.uuid4().hex[:8]}"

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

        self.plan_tool.set_callback(_on_plan)
        self.subagent_tool.set_event_callback(_on_subagent)

        if session.title == "New Session" and user_input.strip():
            session.title = user_input.strip()[:60]

        # 1. Create non-invasive workspace checkpoint before turn mutations
        ckpt = await self.checkpoints.create(
            session_id=session_id,
            workspace_root=self.workspace_root,
            label=user_input.strip()[:80],
        )
        await self.store.save_checkpoint(ckpt)
        session.active_checkpoint_id = ckpt.checkpoint_id

        # 2. Append user message + dynamic runtime context note (keeps messages[0] cacheable)
        env_note = get_workspace_snapshot_note(
            self.workspace_root, session.mode, session.approval_mode
        )
        session.messages.append({"role": "user", "content": f"{env_note}\n{user_input}"})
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
                tool_schemas = self.tools.openai_schemas(mode=session.mode)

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
                results = await self._authorize_and_execute(session, resp.tool_calls, cancel_event)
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
            self.plan_tool.set_callback(None)
            self.subagent_tool.set_event_callback(None)

    async def _authorize_and_execute(
        self,
        session: AgentSession,
        calls: list[ToolCallRequest],
        cancel_event: asyncio.Event,
    ) -> list[ToolExecutionResult]:
        approved_calls: list[ToolCallRequest] = []
        pre_denied: dict[str, ToolExecutionResult] = {}

        for tc in calls:
            if cancel_event.is_set():
                raise asyncio.CancelledError("Cancelled during authorization.")

            tool = self.tools.get(tc.name)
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

            decision = self.policy.evaluate(
                tool_name=tc.name,
                risk_level=tool.risk_level,
                arguments=tc.arguments,
                approval_mode=session.approval_mode,
                session_allowlist=session.session_allowlist,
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
                pending = PendingApproval(
                    call_id=tc.id,
                    tool_name=tc.name,
                    arguments=tc.arguments,
                    risk_level=tool.risk_level,
                    reason=decision.reason,
                    preview_diff=tool.preview_diff(tc.arguments),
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
                if (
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

        executed_list = await self.tools.execute_batched(approved_calls, on_output=_stream_out)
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
