from __future__ import annotations

import json
import os
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from pydantic import BaseModel, Field

from prismagent.tools.base import BaseTool, ToolRegistry


class MCPServerConfig(BaseModel):
    name: str
    command: str
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)


class MCPToolAdapter(BaseTool):
    """Wraps a dynamically discovered MCP tool so ToolRegistry can execute it natively."""

    def __init__(
        self,
        session: ClientSession,
        server_name: str,
        remote_name: str,
        description: str,
        input_schema: dict[str, Any],
        registered_name: str | None = None,
    ) -> None:
        self._session = session
        self._remote_name = remote_name
        self._input_schema = input_schema or {"type": "object", "properties": {}}
        self.name = registered_name or f"mcp_{server_name}__{remote_name}"
        self.description = f"[MCP:{server_name}] {description or remote_name}"
        self.source = f"mcp:{server_name}"
        self.risk_level = "network"
        self.is_concurrency_safe = False

    def parameters_schema(self) -> dict[str, Any]:
        return self._input_schema

    async def run(self, **kwargs: Any) -> tuple[str, str | None]:
        result = await self._session.call_tool(self._remote_name, arguments=kwargs)
        parts: list[str] = []
        for item in result.content:
            text = getattr(item, "text", None)
            if text is not None:
                parts.append(str(text))
            else:
                parts.append(str(item))
        output = "\n".join(parts)
        if getattr(result, "is_error", False) or getattr(result, "isError", False):
            raise RuntimeError(output or f"MCP tool '{self._remote_name}' returned error")
        return output, None


class MCPManager:
    """Manages lifecycle of stdio MCP server connections and mounts discovered tools."""

    def __init__(self) -> None:
        self._stack = AsyncExitStack()
        self._connected_servers: list[str] = []

    @property
    def connected_servers(self) -> list[str]:
        return list(self._connected_servers)

    async def connect_server(
        self,
        config: MCPServerConfig,
        registry: ToolRegistry,
        prefix_tools: bool = True,
    ) -> list[str]:
        merged_env = {**os.environ, **config.env} if config.env else None
        server_params = StdioServerParameters(
            command=config.command,
            args=config.args,
            env=merged_env,
        )
        read_stream, write_stream = await self._stack.enter_async_context(
            stdio_client(server_params)
        )
        session = await self._stack.enter_async_context(ClientSession(read_stream, write_stream))
        await session.initialize()

        listed = await session.list_tools()
        mounted_names: list[str] = []
        for tool in listed.tools:
            reg_name = f"mcp_{config.name}__{tool.name}" if prefix_tools else tool.name
            raw_schema = getattr(tool, "input_schema", None) or getattr(tool, "inputSchema", None)
            adapter = MCPToolAdapter(
                session=session,
                server_name=config.name,
                remote_name=tool.name,
                description=tool.description or "",
                input_schema=dict(raw_schema or {}),
                registered_name=reg_name,
            )
            registry.register(adapter)
            mounted_names.append(adapter.name)

        self._connected_servers.append(config.name)
        return mounted_names

    async def load_from_file(self, path: Path, registry: ToolRegistry) -> dict[str, list[str]]:
        if not path.exists():
            return {}
        raw = json.loads(path.read_text(encoding="utf-8"))
        mounted: dict[str, list[str]] = {}
        for entry in raw.get("servers", []):
            cfg = MCPServerConfig.model_validate(entry)
            mounted[cfg.name] = await self.connect_server(cfg, registry)
        return mounted

    async def close(self) -> None:
        await self._stack.aclose()
        self._connected_servers.clear()
