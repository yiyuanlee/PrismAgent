from __future__ import annotations

import json
import uuid
from collections.abc import Awaitable, Callable
from typing import Any, Literal

from pydantic import BaseModel, Field

from prismagent.agents.orchestrator import DeepResearchOrchestrator
from prismagent.config import Settings
from prismagent.core.context import DoomLoopDetector
from prismagent.llm.client import ModelRouter
from prismagent.tools.base import BaseTool, ToolRegistry

SubagentEventCallback = Callable[[dict[str, Any]], Awaitable[None]]


class InvokeSubagentArgs(BaseModel):
    role: str = Field(..., min_length=2, description="Short role name, e.g. 'Codebase Explorer'.")
    prompt: str = Field(..., min_length=5, description="Clear self-contained task and expected output.")
    mode: Literal["read_only", "research"] = Field(
        default="read_only",
        description="read_only: workspace inspection tools; research: workspace + web tools.",
    )
    tier: Literal["fast", "reasoning"] = Field(default="fast")


class InvokeSubagentTool(BaseTool):
    name = "invoke_subagent"
    description = (
        "Spawn a context-isolated sub-agent to investigate files, search code, or gather "
        "web documentation without bloating the main conversation context."
    )
    risk_level = "read"
    is_concurrency_safe = True
    args_schema = InvokeSubagentArgs

    def __init__(
        self,
        settings: Settings,
        router: ModelRouter,
        parent_tools: ToolRegistry,
        on_event: SubagentEventCallback | None = None,
    ) -> None:
        self.settings = settings
        self.router = router
        self.parent_tools = parent_tools
        self._on_event = on_event

    def set_event_callback(self, on_event: SubagentEventCallback | None) -> None:
        self._on_event = on_event

    async def run(
        self,
        role: str,
        prompt: str,
        mode: str = "read_only",
        tier: str = "fast",
    ) -> tuple[str, str | None]:
        sub_id = f"sub_{uuid.uuid4().hex[:8]}"
        allowed_risks = {"read"} if mode == "read_only" else {"read", "network"}
        sub_registry = self.parent_tools.subset(allowed_risks=allowed_risks)
        # Prevent recursive subagent spawning from inside subagent
        sub_registry._tools.pop("invoke_subagent", None)
        sub_registry._tools.pop("update_plan", None)

        if self._on_event:
            await self._on_event(
                {"subagent_id": sub_id, "role": role, "status": "running", "prompt": prompt[:140]}
            )

        messages: list[dict[str, Any]] = [
            {
                "role": "system",
                "content": (
                    f"You are a focused read-only sub-agent acting as '{role}'. "
                    "Use the provided inspection tools to answer the parent agent's task concisely, "
                    "citing exact file paths, line numbers, or URLs. Stop calling tools as soon as "
                    "you have enough verified facts."
                ),
            },
            {"role": "user", "content": prompt},
        ]
        tool_schemas = sub_registry.openai_schemas()
        doom = DoomLoopDetector(max_identical_calls=2, max_consecutive_errors=3)

        final_text = ""
        for _ in range(self.settings.max_subagent_steps):
            resp = await self.router.complete(
                messages,
                tier="reasoning" if tier == "reasoning" else "fast",
                tools=tool_schemas,
            )
            if not resp.tool_calls:
                final_text = resp.content
                break

            if doom.record_calls(resp.tool_calls):
                break

            messages.append(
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
            results = await sub_registry.execute_parallel(resp.tool_calls)
            for res in results:
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": res.tool_call_id,
                        "name": res.tool_name,
                        "content": res.output,
                    }
                )
            if doom.record_outcome(any(r.ok for r in results)):
                break

        if not final_text:
            messages.append(
                {"role": "user", "content": "Stop calling tools and summarize all verified findings."}
            )
            fallback = await self.router.complete(messages, tier="fast")
            final_text = fallback.content

        if self._on_event:
            await self._on_event(
                {
                    "subagent_id": sub_id,
                    "role": role,
                    "status": "completed",
                    "summary": final_text[:200],
                }
            )
        return f"[Subagent {role} ({sub_id})]\n{final_text}", None


class DeepResearchArgs(BaseModel):
    topic: str = Field(..., min_length=3, description="Complex research topic requiring multi-source synthesis.")


class DeepResearchTool(BaseTool):
    name = "deep_research"
    description = (
        "Run PrismAgent's multi-agent Deep Research pipeline (Planner -> parallel Researchers -> "
        "Synthesizer -> Verifier) to produce a citation-grounded technical report."
    )
    risk_level = "network"
    is_concurrency_safe = True
    args_schema = DeepResearchArgs

    def __init__(self, orchestrator: DeepResearchOrchestrator) -> None:
        self.orchestrator = orchestrator

    async def run(self, topic: str) -> tuple[str, str | None]:
        sess = await self.orchestrator.create_session(topic=topic, require_approval=False)
        done = await self.orchestrator.run_until_pause_or_done(sess.session_id)
        if done.status != "completed":
            return f"Deep research failed: {done.error}", None
        return (
            f"[Deep Research completed: session_id={done.session_id}, "
            f"evidences={len(done.evidences)}]\n\n{done.final_report}"
        ), None
