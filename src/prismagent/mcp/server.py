"""
Standard Model Context Protocol (MCP) Server exposing PrismAgent's research tools over stdio.

Run directly:
    uv run python -m prismagent.mcp.server
"""

from __future__ import annotations

from mcp.server.mcpserver import MCPServer

from prismagent.config import get_settings
from prismagent.tools.research_tools import (
    FetchWebpageTool,
    ReadArtifactTool,
    WebSearchTool,
)


def create_mcp_server() -> MCPServer:
    settings = get_settings()
    offline_mock = settings.llm_provider == "mock"

    search_tool = WebSearchTool(
        tavily_api_key=settings.tavily_api_key,
        offline_mock=offline_mock,
    )
    fetch_tool = FetchWebpageTool(
        artifacts_dir=settings.artifacts_dir,
        offline_mock=offline_mock,
    )
    read_tool = ReadArtifactTool(artifacts_dir=settings.artifacts_dir)

    server = MCPServer("prismagent-research")

    @server.tool()
    async def web_search(query: str, max_results: int = 3) -> str:
        """Search the web for technical articles, benchmarks, and documentation."""
        output, _ = await search_tool.run(query=query, max_results=max_results)
        return output

    @server.tool()
    async def fetch_webpage(url: str) -> str:
        """Fetch a webpage, extract clean text, and offload full content to an artifact file."""
        output, _ = await fetch_tool.run(url=url)
        return output

    @server.tool()
    async def read_artifact(artifact_id: str, offset: int = 0, limit: int = 2000) -> str:
        """Read a specific character slice of an offloaded webpage artifact by artifact_id."""
        output, _ = await read_tool.run(artifact_id=artifact_id, offset=offset, limit=limit)
        return output

    return server


def main() -> None:
    mcp_server = create_mcp_server()
    mcp_server.run(transport="stdio")


if __name__ == "__main__":
    main()
