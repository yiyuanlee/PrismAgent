from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field

from yuanagent.config import Settings
from yuanagent.schemas import TokenUsage, ToolCallRequest

ModelTier = Literal["fast", "reasoning"]

# Approximate per-1M-token USD pricing for cost estimation
MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "MiniMax-M2.5-highspeed": (0.30, 1.20),
    "MiniMax-M2.5": (0.30, 1.20),
    "MiniMax-M2.7-highspeed": (0.35, 1.40),
    "MiniMax-M2.7": (0.35, 1.40),
    "MiniMax-M3.1-Flash": (0.20, 0.80),
    "MiniMax-M3": (0.50, 2.00),
    "deepseek-chat": (0.27, 1.10),
    "deepseek-reasoner": (0.55, 2.19),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "qwen-plus": (0.40, 1.20),
    "qwen-turbo": (0.10, 0.30),
    "qwen-max": (1.60, 6.40),
    "moonshot-v1-8k": (0.50, 1.50),
    "mock-fast": (0.10, 0.30),
    "mock-reasoning": (0.50, 1.50),
}

RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}
THINK_TAG_RE = re.compile(r"<think>(.*?)</think>", re.DOTALL)


def split_think_tags(content: str, existing_reasoning: str = "") -> tuple[str, str]:
    """Strip inline <think>...</think> blocks (e.g. MiniMax-M2.5) into reasoning_content."""
    thoughts = [m.strip() for m in THINK_TAG_RE.findall(content) if m.strip()]
    cleaned = THINK_TAG_RE.sub("", content).strip()
    combined_reasoning = "\n".join(filter(None, [existing_reasoning.strip(), *thoughts]))
    return cleaned, combined_reasoning


class ThinkTagStreamFilter:
    """Stateful incremental filter that strips <think>...</think> during token streaming."""

    def __init__(self) -> None:
        self._buf = ""
        self._in_think = False
        self.reasoning_parts: list[str] = []

    def feed(self, chunk: str) -> str:
        self._buf += chunk
        out: list[str] = []
        while self._buf:
            if not self._in_think:
                idx = self._buf.find("<think>")
                if idx != -1:
                    if idx > 0:
                        out.append(self._buf[:idx])
                    self._buf = self._buf[idx + len("<think>") :]
                    self._in_think = True
                else:
                    # Keep trailing partial "<think>" prefix buffered
                    keep = 0
                    for k in range(1, min(len("<think>"), len(self._buf) + 1)):
                        if "<think>".startswith(self._buf[-k:]):
                            keep = k
                    if keep:
                        out.append(self._buf[:-keep])
                        self._buf = self._buf[-keep:]
                    else:
                        out.append(self._buf)
                        self._buf = ""
                    break
            else:
                idx = self._buf.find("</think>")
                if idx != -1:
                    self.reasoning_parts.append(self._buf[:idx])
                    self._buf = self._buf[idx + len("</think>") :]
                    self._in_think = False
                else:
                    keep = 0
                    for k in range(1, min(len("</think>"), len(self._buf) + 1)):
                        if "</think>".startswith(self._buf[-k:]):
                            keep = k
                    if keep:
                        self.reasoning_parts.append(self._buf[:-keep])
                        self._buf = self._buf[-keep:]
                    else:
                        self.reasoning_parts.append(self._buf)
                        self._buf = ""
                    break
        return "".join(out)

    def flush(self) -> str:
        rem = self._buf
        self._buf = ""
        if self._in_think:
            self.reasoning_parts.append(rem)
            return ""
        return rem


DeltaCallback = Callable[[str], Awaitable[None]]


def estimate_cost(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    in_price, out_price = MODEL_PRICING_PER_1M.get(model, (0.50, 1.50))
    return round((prompt_tokens * in_price + completion_tokens * out_price) / 1_000_000, 6)


def is_reasoning_only_model(model: str) -> bool:
    """Models like deepseek-reasoner / o1 / o3 disallow custom temperature or json_mode."""
    lower = model.lower()
    return "reasoner" in lower or lower.startswith(("o1", "o3", "o4-mini"))


class LLMResponse(BaseModel):
    content: str = ""
    reasoning_content: str = ""
    tool_calls: list[ToolCallRequest] = Field(default_factory=list)
    usage: TokenUsage = Field(default_factory=TokenUsage)
    model: str = ""
    latency_ms: float = 0.0


class BaseLLMClient(ABC):
    @abstractmethod
    async def chat(
        self,
        messages: list[dict[str, Any]],
        model: str,
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.2,
        json_mode: bool = False,
    ) -> LLMResponse:
        raise NotImplementedError

    async def chat_stream(
        self,
        messages: list[dict[str, Any]],
        model: str,
        on_delta: DeltaCallback | None = None,
        temperature: float = 0.2,
    ) -> LLMResponse:
        resp = await self.chat(messages=messages, model=model, temperature=temperature)
        if on_delta and resp.content:
            await on_delta(resp.content)
        return resp


class OpenAICompatibleClient(BaseLLMClient):
    """
    Production async client compatible with DeepSeek, Qwen (DashScope), OpenAI, Moonshot,
    OpenRouter, and local vLLM/Ollama servers. Includes exponential backoff retry on 429/5xx.
    """

    def __init__(
        self,
        api_key: str,
        base_url: str,
        timeout: float = 90.0,
        max_retries: int = 5,
        base_backoff: float = 2.0,
        max_concurrent_requests: int = 3,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_retries = max_retries
        self.base_backoff = base_backoff
        self._sem = asyncio.Semaphore(max_concurrent_requests)

    def _build_payload(
        self,
        messages: list[dict[str, Any]],
        model: str,
        tools: list[dict[str, Any]] | None,
        temperature: float,
        json_mode: bool,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
        }
        if not is_reasoning_only_model(model):
            # MiniMax OpenAI-compatible endpoints require temperature in (0.0, 1.0]
            if "minimax" in model.lower() or "minimax" in self.base_url.lower():
                payload["temperature"] = max(0.01, min(1.0, temperature))
            else:
                payload["temperature"] = temperature
            if json_mode and "minimax" not in model.lower():
                payload["response_format"] = {"type": "json_object"}
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        return payload

    async def chat(
        self,
        messages: list[dict[str, Any]],
        model: str,
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.2,
        json_mode: bool = False,
    ) -> LLMResponse:
        payload = self._build_payload(messages, model, tools, temperature, json_mode)
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        last_err: Exception | None = None
        start = time.perf_counter()
        data: dict[str, Any] | None = None

        for attempt in range(self.max_retries + 1):
            try:
                async with self._sem, httpx.AsyncClient(timeout=self.timeout) as client:
                    resp = await client.post(
                        f"{self.base_url}/chat/completions",
                        headers=headers,
                        json=payload,
                    )
                if resp.status_code in RETRYABLE_STATUS_CODES and attempt < self.max_retries:
                    retry_after = resp.headers.get("Retry-After")
                    delay = (
                        float(retry_after)
                        if retry_after and retry_after.replace(".", "", 1).isdigit()
                        else self.base_backoff * (2**attempt)
                    )
                    await asyncio.sleep(min(delay, 30.0))
                    continue
                resp.raise_for_status()
                data = resp.json()
                break
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_err = exc
                if attempt < self.max_retries:
                    await asyncio.sleep(self.base_backoff * (2**attempt))
                    continue
                raise

        if data is None:
            raise RuntimeError(f"LLM request failed after retries: {last_err}")

        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        choice = data["choices"][0]["message"]
        raw_content = choice.get("content") or ""
        raw_reasoning = choice.get("reasoning_content") or ""
        content, reasoning_content = split_think_tags(raw_content, raw_reasoning)
        raw_tool_calls = choice.get("tool_calls") or []

        parsed_tool_calls: list[ToolCallRequest] = []
        for tc in raw_tool_calls:
            fn = tc.get("function", {})
            raw_args = fn.get("arguments", "{}")
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            except json.JSONDecodeError:
                args = {"_raw": raw_args}
            parsed_tool_calls.append(
                ToolCallRequest(
                    id=tc.get("id") or f"call_{uuid.uuid4().hex[:8]}",
                    name=fn.get("name", ""),
                    arguments=args,
                )
            )

        raw_usage = data.get("usage") or {}
        prompt_tokens = int(raw_usage.get("prompt_tokens", 0))
        completion_tokens = int(raw_usage.get("completion_tokens", 0))
        total_tokens = int(raw_usage.get("total_tokens", prompt_tokens + completion_tokens))
        usage = TokenUsage(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            estimated_cost_usd=estimate_cost(model, prompt_tokens, completion_tokens),
        )

        return LLMResponse(
            content=content,
            reasoning_content=reasoning_content,
            tool_calls=parsed_tool_calls,
            usage=usage,
            model=model,
            latency_ms=latency_ms,
        )

    async def chat_stream(
        self,
        messages: list[dict[str, Any]],
        model: str,
        on_delta: DeltaCallback | None = None,
        temperature: float = 0.2,
    ) -> LLMResponse:
        payload = self._build_payload(
            messages=messages,
            model=model,
            tools=None,
            temperature=temperature,
            json_mode=False,
        )
        payload["stream"] = True
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        start = time.perf_counter()
        think_filter = ThinkTagStreamFilter()
        content_parts: list[str] = []
        reasoning_parts: list[str] = []
        prompt_tokens = 0
        completion_tokens = 0

        for attempt in range(self.max_retries + 1):
            try:
                async with (
                    self._sem,
                    httpx.AsyncClient(timeout=self.timeout) as client,
                    client.stream(
                        "POST",
                        f"{self.base_url}/chat/completions",
                        headers=headers,
                        json=payload,
                    ) as resp,
                ):
                    if resp.status_code in RETRYABLE_STATUS_CODES and attempt < self.max_retries:
                        await resp.aread()
                        await asyncio.sleep(min(self.base_backoff * (2**attempt), 30.0))
                        continue
                    resp.raise_for_status()

                    async for line in resp.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        raw_data = line[5:].strip()
                        if not raw_data or raw_data == "[DONE]":
                            continue
                        try:
                            chunk_obj = json.loads(raw_data)
                        except json.JSONDecodeError:
                            continue

                        if chunk_obj.get("usage"):
                            u = chunk_obj["usage"]
                            prompt_tokens = int(u.get("prompt_tokens", prompt_tokens))
                            completion_tokens = int(u.get("completion_tokens", completion_tokens))

                        choices = chunk_obj.get("choices") or []
                        if not choices:
                            continue
                        delta = choices[0].get("delta") or {}
                        if delta.get("reasoning_content"):
                            reasoning_parts.append(str(delta["reasoning_content"]))
                        raw_delta = delta.get("content")
                        if raw_delta:
                            visible = think_filter.feed(str(raw_delta))
                            if visible:
                                content_parts.append(visible)
                                if on_delta:
                                    await on_delta(visible)
                    break
            except (httpx.TimeoutException, httpx.TransportError):
                if attempt < self.max_retries and not content_parts:
                    await asyncio.sleep(self.base_backoff * (2**attempt))
                    continue
                raise

        tail = think_filter.flush()
        if tail:
            content_parts.append(tail)
            if on_delta:
                await on_delta(tail)

        full_content = "".join(content_parts).strip()
        full_reasoning = "".join([*reasoning_parts, *think_filter.reasoning_parts]).strip()
        if prompt_tokens == 0:
            prompt_tokens = max(50, sum(len(str(m.get("content", ""))) for m in messages) // 4)
        if completion_tokens == 0:
            completion_tokens = max(20, (len(full_content) + len(full_reasoning)) // 4)

        usage = TokenUsage(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
            estimated_cost_usd=estimate_cost(model, prompt_tokens, completion_tokens),
        )
        return LLMResponse(
            content=full_content,
            reasoning_content=full_reasoning,
            tool_calls=[],
            usage=usage,
            model=model,
            latency_ms=round((time.perf_counter() - start) * 1000, 2),
        )


class MockLLMClient(BaseLLMClient):
    """Deterministic offline LLM client for local development, tests, and evals."""

    async def chat(
        self,
        messages: list[dict[str, Any]],
        model: str,
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.2,
        json_mode: bool = False,
    ) -> LLMResponse:
        start = time.perf_counter()
        system_prompt = messages[0].get("content", "") if messages else ""
        user_prompt = next((m.get("content", "") for m in messages if m.get("role") == "user"), "")
        tool_messages = [m for m in messages if m.get("role") == "tool"]

        prompt_chars = sum(len(str(m.get("content", ""))) for m in messages)
        prompt_tokens = max(50, prompt_chars // 4)

        # 0) LLM-as-a-Judge evaluation call
        if "EVAL_JUDGE" in system_prompt:
            judge_payload = {
                "factual_grounding": 4.5,
                "citation_accuracy": 5.0,
                "depth_and_structure": 4.2,
                "completeness": 4.4,
                "rationale": (
                    "Report is well-structured, stays grounded in the provided evidence catalog, "
                    "and uses valid inline citations without unsupported claims."
                ),
            }
            return self._finish(
                model, json.dumps(judge_payload, ensure_ascii=False), [], prompt_tokens, start
            )

        # 0b) Online VerifierAgent reflection call
        if "VERIFIER_AGENT" in system_prompt:
            verify_payload = {
                "passed": True,
                "unsupported_claims": [],
                "summary": "All inline citations and factual claims verified against the evidence catalog.",
            }
            return self._finish(
                model, json.dumps(verify_payload, ensure_ascii=False), [], prompt_tokens, start
            )

        # 0c) Follow-up deep dive synthesis call
        if "FOLLOWUP_SYNTHESIZER" in system_prompt:
            addendum = (
                "### Targeted Deep-Dive Findings\n"
                "Based on newly collected evidence and the existing report context, "
                "parallel sub-agent isolation combined with tiered routing delivers predictable "
                "latency and cost trade-offs in production [1].\n"
            )
            return self._finish(model, addendum, [], prompt_tokens, start)

        # 1) PlannerAgent response
        if "PLANNER_AGENT" in system_prompt:
            topic = user_prompt.replace("Research Topic:", "").strip() or "AI Agent Architecture"
            plan_payload = {
                "topic": topic,
                "objective": f"Produce an evidence-backed technical analysis of {topic}.",
                "subtasks": [
                    {
                        "id": "sub_1",
                        "question": f"Core architecture patterns and industry benchmarks for {topic}",
                        "search_queries": [f"{topic} architecture best practices"],
                    },
                    {
                        "id": "sub_2",
                        "question": f"Production challenges, latency, and cost trade-offs in {topic}",
                        "search_queries": [f"{topic} production latency cost optimization"],
                    },
                    {
                        "id": "sub_3",
                        "question": f"Evaluation frameworks and reliability guardrails for {topic}",
                        "search_queries": [f"{topic} evaluation benchmark guardrails"],
                    },
                ],
            }
            content = json.dumps(plan_payload, ensure_ascii=False)
            return self._finish(model, content, [], prompt_tokens, start)

        # 2) Compaction call
        if "CONTEXT_COMPACTOR" in system_prompt:
            content = "Compacted summary: retained key search results, URLs, and extracted facts."
            return self._finish(model, content, [], prompt_tokens, start)

        # 3) ResearcherSubAgent ReAct loop (step 1: search -> step 2: fetch -> step 3: summarize)
        if "RESEARCHER_SUBAGENT" in system_prompt:
            if len(tool_messages) == 0 and tools:
                query = user_prompt[:80].strip()
                tc = ToolCallRequest(
                    id=f"call_{uuid.uuid4().hex[:8]}",
                    name="web_search",
                    arguments={"query": query, "max_results": 2},
                )
                return self._finish(model, "", [tc], prompt_tokens, start)

            if len(tool_messages) == 1 and tools:
                first_url = "https://example.com/agent-architecture"
                try:
                    search_data = json.loads(tool_messages[0].get("content", "{}"))
                    results = search_data.get("results", [])
                    if results:
                        first_url = results[0].get("url", first_url)
                except json.JSONDecodeError:
                    pass
                tc = ToolCallRequest(
                    id=f"call_{uuid.uuid4().hex[:8]}",
                    name="fetch_webpage",
                    arguments={"url": first_url},
                )
                return self._finish(model, "", [tc], prompt_tokens, start)

            findings = {
                "summary": f"Completed isolated investigation for: {user_prompt[:100]}",
                "evidences": [
                    {
                        "title": "Industry Deep Research Engineering Guide",
                        "url": "https://example.com/agent-architecture",
                        "snippet": "Orchestrator-worker isolation prevents context pollution across subtasks.",
                        "key_facts": [
                            "Sub-agent context isolation reduces prompt token growth by 40-60%.",
                            "Parallel tool execution cuts P95 research latency significantly.",
                        ],
                    }
                ],
            }
            return self._finish(
                model, json.dumps(findings, ensure_ascii=False), [], prompt_tokens, start
            )

        # 4) SynthesizerAgent response
        if "SYNTHESIZER_AGENT" in system_prompt:
            report = (
                "# Deep Research Report\n\n"
                "## Executive Summary\n"
                "This report synthesizes evidence gathered across parallel, context-isolated "
                "researcher sub-agents [1].\n\n"
                "## Key Findings\n"
                "1. **Architecture & Context Isolation**: Separating planning, parallel research, "
                "and synthesis prevents context degradation on long-horizon tasks [1].\n"
                "2. **Latency & Cost Engineering**: Tiered model routing paired with parallel tool "
                "execution lowers P95 latency while controlling token spend [1].\n"
                "3. **Reliability & Verification**: Automated evals, doom-loop detection, and "
                "artifact offloading ensure predictable production behavior [1].\n\n"
                "## References\n"
                "- [1] Industry Deep Research Engineering Guide — https://example.com/agent-architecture\n"
            )
            return self._finish(model, report, [], prompt_tokens, start)

        return self._finish(model, "Mock response completed.", [], prompt_tokens, start)

    def _finish(
        self,
        model: str,
        content: str,
        tool_calls: list[ToolCallRequest],
        prompt_tokens: int,
        start: float,
    ) -> LLMResponse:
        completion_tokens = max(20, (len(content) + len(str(tool_calls))) // 4)
        usage = TokenUsage(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
            estimated_cost_usd=estimate_cost(model, prompt_tokens, completion_tokens),
        )
        return LLMResponse(
            content=content,
            tool_calls=tool_calls,
            usage=usage,
            model=model,
            latency_ms=round((time.perf_counter() - start) * 1000, 2),
        )


class ModelRouter:
    """Routes requests to fast or reasoning model tiers."""

    def __init__(self, client: BaseLLMClient, fast_model: str, reasoning_model: str) -> None:
        self.client = client
        self.fast_model = fast_model
        self.reasoning_model = reasoning_model

    def resolve_model(self, tier: ModelTier) -> str:
        return self.fast_model if tier == "fast" else self.reasoning_model

    async def complete(
        self,
        messages: list[dict[str, Any]],
        tier: ModelTier = "fast",
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.2,
        json_mode: bool = False,
    ) -> LLMResponse:
        model = self.resolve_model(tier)
        return await self.client.chat(
            messages=messages,
            model=model,
            tools=tools,
            temperature=temperature,
            json_mode=json_mode,
        )

    async def complete_stream(
        self,
        messages: list[dict[str, Any]],
        tier: ModelTier = "reasoning",
        on_delta: DeltaCallback | None = None,
        temperature: float = 0.2,
    ) -> LLMResponse:
        model = self.resolve_model(tier)
        return await self.client.chat_stream(
            messages=messages,
            model=model,
            on_delta=on_delta,
            temperature=temperature,
        )


def build_llm_router(settings: Settings) -> ModelRouter:
    if settings.llm_provider == "openai_compatible" and settings.api_key:
        client: BaseLLMClient = OpenAICompatibleClient(
            api_key=settings.api_key,
            base_url=settings.base_url,
        )
        return ModelRouter(
            client=client,
            fast_model=settings.fast_model,
            reasoning_model=settings.reasoning_model,
        )
    return ModelRouter(
        client=MockLLMClient(),
        fast_model="mock-fast",
        reasoning_model="mock-reasoning",
    )
