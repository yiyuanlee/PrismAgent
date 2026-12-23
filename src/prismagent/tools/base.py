from __future__ import annotations

import asyncio
import time
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from typing import Any

from pydantic import BaseModel

from prismagent.schemas import RiskLevel, SessionMode, ToolCallRequest, ToolExecutionResult

OutputCallback = Callable[[str, str], Awaitable[None]]  # (stream_name, chunk)


class BaseTool(ABC):
    """Base interface for all built-in, workspace, and dynamically mounted MCP tools."""

    name: str
    description: str
    source: str = "builtin"
    risk_level: RiskLevel = "read"
    is_concurrency_safe: bool = True
    args_schema: type[BaseModel] | None = None

    def parameters_schema(self) -> dict[str, Any]:
        if self.args_schema is not None:
            return self.args_schema.model_json_schema()
        return {"type": "object", "properties": {}}

    def validate_arguments(self, arguments: dict[str, Any]) -> dict[str, Any]:
        if "_parse_error" in arguments:
            raise ValueError(
                f"Malformed JSON arguments ({arguments['_parse_error']}). "
                f"Raw input: {str(arguments.get('_raw', ''))[:200]}"
            )
        if self.args_schema is not None:
            return self.args_schema(**arguments).model_dump()
        return arguments

    def to_openai_schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters_schema(),
            },
        }

    def preview_diff(self, arguments: dict[str, Any]) -> str | None:
        """Optional pre-execution unified diff preview for HITL approval UI."""
        return None

    def last_diff(self) -> str | None:
        """Optional unified diff produced by the most recent run()."""
        return None

    @abstractmethod
    async def run(self, **kwargs: Any) -> tuple[str, str | None]:
        """Execute tool and return (output_text, optional_artifact_id)."""
        raise NotImplementedError


class ToolRegistry:
    """Manages tool schemas, validation, timeout protection, and batched execution."""

    def __init__(self, timeout_seconds: float = 60.0) -> None:
        self._tools: dict[str, BaseTool] = {}
        self.timeout_seconds = timeout_seconds

    def register(self, tool: BaseTool) -> None:
        self._tools[tool.name] = tool

    def get(self, name: str) -> BaseTool | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return sorted(self._tools.keys())

    def subset(self, allowed_risks: set[RiskLevel] | None = None) -> ToolRegistry:
        """Return a filtered shallow registry (e.g. read-only subset for explorer subagents)."""
        sub = ToolRegistry(timeout_seconds=self.timeout_seconds)
        for name in sorted(self._tools):
            tool = self._tools[name]
            if allowed_risks is None or tool.risk_level in allowed_risks:
                sub.register(tool)
        return sub

    def openai_schemas(self, mode: SessionMode | None = None) -> list[dict[str, Any]]:
        """Return deterministic, name-sorted OpenAI tool schemas (Prompt Cache friendly)."""
        schemas: list[dict[str, Any]] = []
        for name in sorted(self._tools):
            tool = self._tools[name]
            # Plan mode restricts agent to read-only inspection & planning tools
            if mode == "plan" and tool.risk_level in {"write", "exec"}:
                continue
            schemas.append(tool.to_openai_schema())
        return schemas

    def list_metadata(self) -> list[dict[str, Any]]:
        return [
            {
                "name": t.name,
                "description": t.description,
                "source": t.source,
                "risk_level": t.risk_level,
                "is_concurrency_safe": t.is_concurrency_safe,
                "parameters": t.parameters_schema(),
            }
            for t in (self._tools[k] for k in sorted(self._tools))
        ]

    async def execute_one(
        self,
        call: ToolCallRequest,
        on_output: OutputCallback | None = None,
    ) -> ToolExecutionResult:
        start = time.perf_counter()
        tool = self._tools.get(call.name)
        if tool is None:
            return ToolExecutionResult(
                tool_call_id=call.id,
                tool_name=call.name,
                ok=False,
                output=f"Error: Unknown tool '{call.name}'. Available tools: {sorted(self._tools)}",
                latency_ms=round((time.perf_counter() - start) * 1000, 2),
                error="unknown_tool",
            )

        try:
            validated_args = tool.validate_arguments(call.arguments)
            # Support optional streaming callback for shell/command tools
            if on_output is not None and hasattr(tool, "run_streaming"):
                output, artifact_id = await asyncio.wait_for(
                    tool.run_streaming(on_output=on_output, **validated_args),
                    timeout=self.timeout_seconds,
                )
            else:
                output, artifact_id = await asyncio.wait_for(
                    tool.run(**validated_args),
                    timeout=self.timeout_seconds,
                )
            diff_text = tool.last_diff()
            return ToolExecutionResult(
                tool_call_id=call.id,
                tool_name=call.name,
                ok=True,
                output=output,
                artifact_id=artifact_id,
                diff=diff_text,
                latency_ms=round((time.perf_counter() - start) * 1000, 2),
            )
        except TimeoutError:
            return ToolExecutionResult(
                tool_call_id=call.id,
                tool_name=call.name,
                ok=False,
                output=(
                    f"Error: Tool '{call.name}' timed out after {self.timeout_seconds}s. "
                    "Try a narrower query, smaller scope, or background execution."
                ),
                latency_ms=round((time.perf_counter() - start) * 1000, 2),
                error="timeout",
            )
        except Exception as exc:  # noqa: BLE001
            return ToolExecutionResult(
                tool_call_id=call.id,
                tool_name=call.name,
                ok=False,
                output=f"Error executing '{call.name}': {type(exc).__name__}: {exc}",
                latency_ms=round((time.perf_counter() - start) * 1000, 2),
                error=str(exc),
            )

    async def execute_parallel(self, calls: list[ToolCallRequest]) -> list[ToolExecutionResult]:
        if not calls:
            return []
        return list(await asyncio.gather(*(self.execute_one(c) for c in calls)))

    async def execute_batched(
        self,
        calls: list[ToolCallRequest],
        on_output: OutputCallback | None = None,
    ) -> list[ToolExecutionResult]:
        """Run consecutive concurrency-safe tools in parallel; run write/exec tools sequentially."""
        if not calls:
            return []
        results: list[ToolExecutionResult] = []
        batch: list[ToolCallRequest] = []

        async def _flush_batch() -> None:
            if not batch:
                return
            res_list = await asyncio.gather(*(self.execute_one(c, on_output) for c in batch))
            results.extend(res_list)
            batch.clear()

        for call in calls:
            tool = self._tools.get(call.name)
            if tool is not None and tool.is_concurrency_safe:
                batch.append(call)
            else:
                await _flush_batch()
                results.append(await self.execute_one(call, on_output))
        await _flush_batch()
        return results
