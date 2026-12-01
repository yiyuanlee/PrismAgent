from __future__ import annotations

import asyncio
import time
from abc import ABC, abstractmethod
from typing import Any

from pydantic import BaseModel

from yuanagent.schemas import ToolCallRequest, ToolExecutionResult


class BaseTool(ABC):
    """Base interface for all tools exposed to agents (and MCP)."""

    name: str
    description: str
    args_schema: type[BaseModel]

    def to_openai_schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.args_schema.model_json_schema(),
            },
        }

    @abstractmethod
    async def run(self, **kwargs: Any) -> tuple[str, str | None]:
        """Execute tool and return (output_text, optional_artifact_id)."""
        raise NotImplementedError


class ToolRegistry:
    """Manages tool schemas, validation, timeout protection, and parallel execution."""

    def __init__(self, timeout_seconds: float = 15.0) -> None:
        self._tools: dict[str, BaseTool] = {}
        self.timeout_seconds = timeout_seconds

    def register(self, tool: BaseTool) -> None:
        self._tools[tool.name] = tool

    def get(self, name: str) -> BaseTool | None:
        return self._tools.get(name)

    def openai_schemas(self) -> list[dict[str, Any]]:
        return [t.to_openai_schema() for t in self._tools.values()]

    async def execute_one(self, call: ToolCallRequest) -> ToolExecutionResult:
        start = time.perf_counter()
        tool = self._tools.get(call.name)
        if tool is None:
            return ToolExecutionResult(
                tool_call_id=call.id,
                tool_name=call.name,
                ok=False,
                output=f"Error: Unknown tool '{call.name}'. Available tools: {list(self._tools)}",
                latency_ms=round((time.perf_counter() - start) * 1000, 2),
                error="unknown_tool",
            )

        try:
            validated = tool.args_schema(**call.arguments)
            output, artifact_id = await asyncio.wait_for(
                tool.run(**validated.model_dump()),
                timeout=self.timeout_seconds,
            )
            return ToolExecutionResult(
                tool_call_id=call.id,
                tool_name=call.name,
                ok=True,
                output=output,
                artifact_id=artifact_id,
                latency_ms=round((time.perf_counter() - start) * 1000, 2),
            )
        except TimeoutError:
            return ToolExecutionResult(
                tool_call_id=call.id,
                tool_name=call.name,
                ok=False,
                output=(
                    f"Error: Tool '{call.name}' timed out after {self.timeout_seconds}s. "
                    "Try a narrower query or another source."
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
