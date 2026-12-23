from __future__ import annotations

import json
import sys
from pathlib import Path

from prismagent.mcp.client import MCPManager, MCPServerConfig
from prismagent.schemas import ToolCallRequest
from prismagent.tools.base import ToolRegistry


async def test_mcp_stdio_server_and_dynamic_client_roundtrip(tmp_path: Path) -> None:
    """Real end-to-end MCP stdio test: spawn PrismAgent MCP Server and mount via MCPManager."""
    registry = ToolRegistry(timeout_seconds=15.0)
    manager = MCPManager()

    cfg = MCPServerConfig(
        name="prism",
        command=sys.executable,
        args=["-m", "prismagent.mcp.server"],
        env={
            "PRISM_LLM_PROVIDER": "mock",
            "PRISM_ARTIFACTS_DIR": str(tmp_path / "mcp_artifacts"),
        },
    )

    try:
        mounted = await manager.connect_server(cfg, registry, prefix_tools=True)
        assert "mcp_prism__web_search" in mounted
        assert "mcp_prism__fetch_webpage" in mounted
        assert "mcp_prism__read_artifact" in mounted
        assert manager.connected_servers == ["prism"]

        metadata = {m["name"]: m for m in registry.list_metadata()}
        assert metadata["mcp_prism__web_search"]["source"] == "mcp:prism"

        # Execute two MCP tools in parallel through ToolRegistry
        results = await registry.execute_parallel(
            [
                ToolCallRequest(
                    id="c1",
                    name="mcp_prism__web_search",
                    arguments={"query": "Model Context Protocol", "max_results": 2},
                ),
                ToolCallRequest(
                    id="c2",
                    name="mcp_prism__fetch_webpage",
                    arguments={"url": "https://example.com/mcp"},
                ),
            ]
        )
        assert len(results) == 2
        assert all(r.ok for r in results)

        search_payload = json.loads(results[0].output)
        assert search_payload["query"] == "Model Context Protocol"
        assert len(search_payload["results"]) == 2
        assert "artifact_id=" in results[1].output
    finally:
        await manager.close()
        assert manager.connected_servers == []
