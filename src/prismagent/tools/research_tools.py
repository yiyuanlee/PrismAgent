from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import httpx
from bs4 import BeautifulSoup
from pydantic import BaseModel, Field

from prismagent.config import Settings
from prismagent.tools.base import BaseTool, ToolRegistry


class WebSearchArgs(BaseModel):
    query: str = Field(..., description="Concise search query string.")
    max_results: int = Field(default=3, ge=1, le=8, description="Number of results to return.")


class WebSearchTool(BaseTool):
    name = "web_search"
    risk_level = "network"
    is_concurrency_safe = True
    description = (
        "Search the web for up-to-date technical articles, benchmarks, and documentation. "
        "Returns JSON with title, url, and snippet for each result."
    )
    args_schema = WebSearchArgs

    def __init__(self, tavily_api_key: str = "", offline_mock: bool = False) -> None:
        self.tavily_api_key = tavily_api_key
        self.offline_mock = offline_mock

    async def run(self, query: str, max_results: int = 3) -> tuple[str, str | None]:
        if self.offline_mock:
            mock_results = [
                {
                    "title": f"Technical Overview: {query}",
                    "url": "https://example.com/agent-architecture",
                    "snippet": (
                        f"Detailed engineering breakdown of {query}, covering architecture, "
                        "context management, and latency benchmarks."
                    ),
                },
                {
                    "title": f"Production Case Study on {query}",
                    "url": "https://example.com/production-case-study",
                    "snippet": (
                        f"Lessons learned scaling {query} in production with automated evals."
                    ),
                },
            ][:max_results]
            return json.dumps({"query": query, "results": mock_results}, ensure_ascii=False), None

        if self.tavily_api_key:
            async with httpx.AsyncClient(timeout=12.0) as client:
                resp = await client.post(
                    "https://api.tavily.com/search",
                    json={
                        "api_key": self.tavily_api_key,
                        "query": query,
                        "max_results": max_results,
                    },
                )
                resp.raise_for_status()
                raw = resp.json().get("results", [])
                results = [
                    {
                        "title": r.get("title", ""),
                        "url": r.get("url", ""),
                        "snippet": r.get("content", "")[:400],
                    }
                    for r in raw
                ]
                return json.dumps({"query": query, "results": results}, ensure_ascii=False), None

        # Zero-key fallback: DuckDuckGo HTML endpoint
        async with httpx.AsyncClient(
            timeout=12.0,
            headers={"User-Agent": "Mozilla/5.0 (compatible; YuanAgent/0.1)"},
            follow_redirects=True,
        ) as client:
            resp = await client.get(
                "https://html.duckduckgo.com/html/",
                params={"q": query},
            )
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "html.parser")
            results: list[dict[str, Any]] = []
            for item in soup.select(".result")[:max_results]:
                a_tag = item.select_one("a.result__a")
                snippet_tag = item.select_one(".result__snippet")
                if not a_tag:
                    continue
                results.append(
                    {
                        "title": a_tag.get_text(strip=True),
                        "url": str(a_tag.get("href", "")),
                        "snippet": snippet_tag.get_text(strip=True) if snippet_tag else "",
                    }
                )
            return json.dumps({"query": query, "results": results}, ensure_ascii=False), None


class FetchWebpageArgs(BaseModel):
    url: str = Field(..., description="Full http(s) URL to fetch and extract readable text from.")


class FetchWebpageTool(BaseTool):
    name = "fetch_webpage"
    risk_level = "network"
    is_concurrency_safe = True
    description = (
        "Fetch a webpage, extract clean text, and automatically offload large bodies to an "
        "artifact file while returning a concise excerpt + artifact_id to protect context budget."
    )
    args_schema = FetchWebpageArgs

    def __init__(
        self,
        artifacts_dir: Path,
        inline_char_limit: int = 2000,
        offline_mock: bool = False,
    ) -> None:
        self.artifacts_dir = artifacts_dir
        self.inline_char_limit = inline_char_limit
        self.offline_mock = offline_mock

    async def run(self, url: str) -> tuple[str, str | None]:
        if self.offline_mock:
            text = (
                f"Source URL: {url}\n\n"
                "Orchestrator-Worker multi-agent systems isolate each researcher sub-agent's "
                "scratchpad so noisy HTML or intermediate search failures do not degrade the "
                "synthesizer's reasoning. Combined with artifact offloading and parallel tool "
                "calls, production systems cut token usage by 45% and P95 latency by 50%."
            )
        else:
            async with httpx.AsyncClient(
                timeout=12.0,
                headers={"User-Agent": "Mozilla/5.0 (compatible; YuanAgent/0.1)"},
                follow_redirects=True,
            ) as client:
                resp = await client.get(url)
                resp.raise_for_status()
                soup = BeautifulSoup(resp.text, "html.parser")
                for tag in soup(["script", "style", "noscript", "nav", "footer"]):
                    tag.decompose()
                lines = [line.strip() for line in soup.get_text("\n").splitlines() if line.strip()]
                text = "\n".join(lines)

        # Context Engineering: offload large outputs to disk and return excerpt + artifact_id
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)
        artifact_id = f"art_{uuid.uuid4().hex[:10]}"
        artifact_path = self.artifacts_dir / f"{artifact_id}.txt"
        artifact_path.write_text(text, encoding="utf-8")

        if len(text) > self.inline_char_limit:
            excerpt = text[: self.inline_char_limit]
            output = (
                f"[Offloaded full content ({len(text)} chars) to artifact_id={artifact_id}. "
                f"Use read_artifact if you need more.]\n\n{excerpt}..."
            )
        else:
            output = f"[Saved to artifact_id={artifact_id}]\n\n{text}"

        return output, artifact_id


class ReadArtifactArgs(BaseModel):
    artifact_id: str = Field(..., description="Artifact ID returned by fetch_webpage.")
    offset: int = Field(default=0, ge=0, description="Character offset to start reading from.")
    limit: int = Field(default=2000, ge=100, le=6000, description="Max characters to read.")


class ReadArtifactTool(BaseTool):
    name = "read_artifact"
    description = "Read a specific slice of an offloaded webpage artifact by artifact_id."
    args_schema = ReadArtifactArgs

    def __init__(self, artifacts_dir: Path) -> None:
        self.artifacts_dir = artifacts_dir

    async def run(self, artifact_id: str, offset: int = 0, limit: int = 2000) -> tuple[str, str | None]:
        safe_id = Path(artifact_id).name
        path = self.artifacts_dir / f"{safe_id}.txt"
        if not path.exists():
            return f"Error: artifact '{safe_id}' not found.", None
        text = path.read_text(encoding="utf-8")
        chunk = text[offset : offset + limit]
        return f"[artifact={safe_id} offset={offset} total_chars={len(text)}]\n{chunk}", safe_id


def build_default_tool_registry(settings: Settings) -> ToolRegistry:
    offline_mock = settings.llm_provider == "mock"
    registry = ToolRegistry(timeout_seconds=settings.tool_timeout_seconds)
    registry.register(
        WebSearchTool(tavily_api_key=settings.tavily_api_key, offline_mock=offline_mock)
    )
    registry.register(
        FetchWebpageTool(artifacts_dir=settings.artifacts_dir, offline_mock=offline_mock)
    )
    registry.register(ReadArtifactTool(artifacts_dir=settings.artifacts_dir))
    return registry
