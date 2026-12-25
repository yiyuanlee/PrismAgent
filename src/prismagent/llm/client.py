from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field

from prismagent.config import Settings
from prismagent.schemas import TokenUsage, ToolCallRequest

ModelTier = Literal["fast", "reasoning"]

# Approximate per-1M-token USD pricing (input, output) for cost estimation
MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "MiniMax-M4": (0.60, 2.40),
    "MiniMax-M4-Highspeed": (1.20, 4.80),
    "MiniMax-M3.1-Flash": (0.20, 0.80),
    "MiniMax-M3": (0.50, 2.00),
    "MiniMax-M2.7-highspeed": (0.35, 1.40),
    "MiniMax-M2.7": (0.35, 1.40),
    "MiniMax-M2.5-highspeed": (0.30, 1.20),
    "MiniMax-M2.5": (0.30, 1.20),
    "MiniMax-Text-01": (0.20, 1.10),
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

DeltaCallback = Callable[[str], Awaitable[None]]
ToolCallStartCallback = Callable[[str, str], Awaitable[None]]
ToolCallDeltaCallback = Callable[[str, str], Awaitable[None]]


@dataclass
class StreamCallbacks:
    """Fine-grained streaming callbacks for reasoning, visible text, and tool call construction."""

    on_reasoning_delta: DeltaCallback | None = None
    on_text_delta: DeltaCallback | None = None
    on_tool_call_start: ToolCallStartCallback | None = None
    on_tool_call_delta: ToolCallDeltaCallback | None = None


def split_think_tags(content: str, existing_reasoning: str = "") -> tuple[str, str]:
    """Strip inline <think>...</think> blocks (e.g. MiniMax-M2.5) into reasoning_content."""
    thoughts = [m.strip() for m in THINK_TAG_RE.findall(content) if m.strip()]
    cleaned = THINK_TAG_RE.sub("", content).strip()
    combined_reasoning = "\n".join(filter(None, [existing_reasoning.strip(), *thoughts]))
    return cleaned, combined_reasoning


class ThinkTagStreamFilter:
    """Stateful incremental filter that splits <think>...</think> during token streaming."""

    def __init__(self) -> None:
        self._buf = ""
        self._in_think = False
        self.reasoning_parts: list[str] = []

    def feed_split(self, chunk: str) -> tuple[str, str]:
        """Feed chunk and return (visible_text_delta, reasoning_delta)."""
        self._buf += chunk
        visible_out: list[str] = []
        reasoning_out: list[str] = []

        while self._buf:
            if not self._in_think:
                idx = self._buf.find("<think>")
                if idx != -1:
                    if idx > 0:
                        visible_out.append(self._buf[:idx])
                    self._buf = self._buf[idx + len("<think>") :]
                    self._in_think = True
                else:
                    keep = 0
                    for k in range(1, min(len("<think>"), len(self._buf) + 1)):
                        if "<think>".startswith(self._buf[-k:]):
                            keep = k
                    if keep:
                        visible_out.append(self._buf[:-keep])
                        self._buf = self._buf[-keep:]
                    else:
                        visible_out.append(self._buf)
                        self._buf = ""
                    break
            else:
                idx = self._buf.find("</think>")
                if idx != -1:
                    seg = self._buf[:idx]
                    self.reasoning_parts.append(seg)
                    reasoning_out.append(seg)
                    self._buf = self._buf[idx + len("</think>") :]
                    self._in_think = False
                else:
                    keep = 0
                    for k in range(1, min(len("</think>"), len(self._buf) + 1)):
                        if "</think>".startswith(self._buf[-k:]):
                            keep = k
                    if keep:
                        seg = self._buf[:-keep]
                        if seg:
                            self.reasoning_parts.append(seg)
                            reasoning_out.append(seg)
                        self._buf = self._buf[-keep:]
                    else:
                        self.reasoning_parts.append(self._buf)
                        reasoning_out.append(self._buf)
                        self._buf = ""
                    break
        return "".join(visible_out), "".join(reasoning_out)

    def feed(self, chunk: str) -> str:
        visible, _ = self.feed_split(chunk)
        return visible

    def flush_split(self) -> tuple[str, str]:
        rem = self._buf
        self._buf = ""
        if self._in_think:
            if rem:
                self.reasoning_parts.append(rem)
            return "", rem
        return rem, ""

    def flush(self) -> str:
        visible, _ = self.flush_split()
        return visible


def estimate_cost(
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
    cached_prompt_tokens: int = 0,
) -> float:
    in_price, out_price = MODEL_PRICING_PER_1M.get(model, (0.50, 1.50))
    uncached = max(0, prompt_tokens - cached_prompt_tokens)
    # Prompt cache hits typically cost ~10% of standard input price
    cached_cost = cached_prompt_tokens * (in_price * 0.1)
    total = (uncached * in_price + cached_cost + completion_tokens * out_price) / 1_000_000
    return round(total, 6)


def is_reasoning_only_model(model: str) -> bool:
    """Models like deepseek-reasoner / o1 / o3 disallow custom temperature or json_mode."""
    lower = model.lower()
    return "reasoner" in lower or lower.startswith(("o1", "o3", "o4-mini"))


def _extract_cached_tokens(raw_usage: dict[str, Any]) -> int:
    details = raw_usage.get("prompt_tokens_details")
    if isinstance(details, dict) and details.get("cached_tokens") is not None:
        return int(details["cached_tokens"])
    if raw_usage.get("prompt_cache_hit_tokens") is not None:
        return int(raw_usage["prompt_cache_hit_tokens"])
    return 0


def _parse_tool_arguments(raw_args: Any) -> dict[str, Any]:
    if isinstance(raw_args, dict):
        return dict(raw_args)
    if not isinstance(raw_args, str) or not raw_args.strip():
        return {}
    try:
        parsed = json.loads(raw_args)
        return parsed if isinstance(parsed, dict) else {"value": parsed}
    except json.JSONDecodeError as exc:
        return {"_parse_error": str(exc), "_raw": raw_args}


def _content_text(content: Any) -> str:
    if isinstance(content, list):
        return "\n".join(
            str(p.get("text", ""))
            for p in content
            if isinstance(p, dict) and p.get("type") == "text"
        )
    return str(content or "")


def _count_images(content: Any) -> int:
    if not isinstance(content, list):
        return 0
    return sum(1 for p in content if isinstance(p, dict) and p.get("type") == "image_url")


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
        tools: list[dict[str, Any]] | None = None,
        callbacks: StreamCallbacks | None = None,
        cancel_event: asyncio.Event | None = None,
    ) -> LLMResponse:
        if cancel_event and cancel_event.is_set():
            raise asyncio.CancelledError("LLM call cancelled before start.")
        resp = await self.chat(
            messages=messages, model=model, tools=tools, temperature=temperature
        )
        if callbacks and callbacks.on_reasoning_delta and resp.reasoning_content:
            await callbacks.on_reasoning_delta(resp.reasoning_content)
        if resp.content:
            if on_delta:
                await on_delta(resp.content)
            if callbacks and callbacks.on_text_delta:
                await callbacks.on_text_delta(resp.content)
        if callbacks and callbacks.on_tool_call_start:
            for tc in resp.tool_calls:
                await callbacks.on_tool_call_start(tc.id, tc.name)
        return resp


class OpenAICompatibleClient(BaseLLMClient):
    """
    Production async client compatible with MiniMax, DeepSeek, Qwen (DashScope), OpenAI,
    Moonshot, OpenRouter, and local vLLM/Ollama servers.
    Supports streaming tool calls, <think> separation, cancellation, and retry backoff.
    """

    def __init__(
        self,
        api_key: str,
        base_url: str,
        timeout: float = 120.0,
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

    def _is_minimax(self, model: str) -> bool:
        return "minimax" in model.lower() or "minimax" in self.base_url.lower()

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
            if self._is_minimax(model):
                payload["temperature"] = max(0.01, min(1.0, temperature))
            else:
                payload["temperature"] = temperature
            if json_mode and not self._is_minimax(model):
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
            parsed_tool_calls.append(
                ToolCallRequest(
                    id=tc.get("id") or f"call_{uuid.uuid4().hex[:8]}",
                    name=fn.get("name", ""),
                    arguments=_parse_tool_arguments(fn.get("arguments", "{}")),
                )
            )

        raw_usage = data.get("usage") or {}
        prompt_tokens = int(raw_usage.get("prompt_tokens", 0))
        cached_tokens = _extract_cached_tokens(raw_usage)
        completion_tokens = int(raw_usage.get("completion_tokens", 0))
        total_tokens = int(raw_usage.get("total_tokens", prompt_tokens + completion_tokens))
        usage = TokenUsage(
            prompt_tokens=prompt_tokens,
            cached_prompt_tokens=cached_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            estimated_cost_usd=estimate_cost(
                model, prompt_tokens, completion_tokens, cached_tokens
            ),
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
        tools: list[dict[str, Any]] | None = None,
        callbacks: StreamCallbacks | None = None,
        cancel_event: asyncio.Event | None = None,
    ) -> LLMResponse:
        if cancel_event and cancel_event.is_set():
            raise asyncio.CancelledError("LLM stream cancelled before start.")

        payload = self._build_payload(
            messages=messages,
            model=model,
            tools=tools,
            temperature=temperature,
            json_mode=False,
        )
        payload["stream"] = True
        # Request usage in final stream chunk where supported (OpenAI / DeepSeek / Qwen)
        if not self._is_minimax(model):
            payload["stream_options"] = {"include_usage": True}

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        start = time.perf_counter()
        think_filter = ThinkTagStreamFilter()
        content_parts: list[str] = []
        reasoning_parts: list[str] = []
        # Accumulate streaming tool calls keyed by delta index
        acc_calls: dict[int, dict[str, Any]] = {}
        prompt_tokens = 0
        cached_tokens = 0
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
                        retry_after = resp.headers.get("Retry-After")
                        delay = (
                            float(retry_after)
                            if retry_after and retry_after.replace(".", "", 1).isdigit()
                            else self.base_backoff * (2**attempt)
                        )
                        await asyncio.sleep(min(delay, 30.0))
                        continue
                    resp.raise_for_status()

                    async for line in resp.aiter_lines():
                        if cancel_event and cancel_event.is_set():
                            raise asyncio.CancelledError("LLM stream cancelled by user.")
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
                            cached_tokens = max(cached_tokens, _extract_cached_tokens(u))
                            completion_tokens = int(
                                u.get("completion_tokens", completion_tokens)
                            )

                        choices = chunk_obj.get("choices") or []
                        if not choices:
                            continue
                        delta = choices[0].get("delta") or {}

                        # 1) Native reasoning_content channel (DeepSeek / MiniMax)
                        if delta.get("reasoning_content"):
                            r_delta = str(delta["reasoning_content"])
                            reasoning_parts.append(r_delta)
                            if callbacks and callbacks.on_reasoning_delta:
                                await callbacks.on_reasoning_delta(r_delta)

                        # 2) Content channel (with inline <think>...</think> splitting)
                        raw_delta = delta.get("content")
                        if raw_delta:
                            visible, inline_reasoning = think_filter.feed_split(str(raw_delta))
                            if inline_reasoning and callbacks and callbacks.on_reasoning_delta:
                                await callbacks.on_reasoning_delta(inline_reasoning)
                            if visible:
                                content_parts.append(visible)
                                if on_delta:
                                    await on_delta(visible)
                                if callbacks and callbacks.on_text_delta:
                                    await callbacks.on_text_delta(visible)

                        # 3) Streaming Tool Calls channel
                        delta_tcs = delta.get("tool_calls") or []
                        for tc_delta in delta_tcs:
                            idx = int(tc_delta.get("index", 0))
                            slot = acc_calls.setdefault(
                                idx,
                                {
                                    "id": "",
                                    "name": "",
                                    "arguments": [],
                                    "started": False,
                                },
                            )
                            if tc_delta.get("id"):
                                slot["id"] = str(tc_delta["id"])
                            fn = tc_delta.get("function") or {}
                            if fn.get("name"):
                                slot["name"] += str(fn["name"])
                            if not slot["started"] and slot["name"]:
                                if not slot["id"]:
                                    slot["id"] = f"call_{uuid.uuid4().hex[:8]}"
                                slot["started"] = True
                                if callbacks and callbacks.on_tool_call_start:
                                    await callbacks.on_tool_call_start(slot["id"], slot["name"])
                            if fn.get("arguments"):
                                arg_chunk = str(fn["arguments"])
                                slot["arguments"].append(arg_chunk)
                                if callbacks and callbacks.on_tool_call_delta and slot["id"]:
                                    await callbacks.on_tool_call_delta(slot["id"], arg_chunk)
                    break
            except (httpx.TimeoutException, httpx.TransportError):
                if attempt < self.max_retries and not content_parts and not acc_calls:
                    await asyncio.sleep(self.base_backoff * (2**attempt))
                    continue
                raise

        tail_visible, tail_reasoning = think_filter.flush_split()
        if tail_reasoning and callbacks and callbacks.on_reasoning_delta:
            await callbacks.on_reasoning_delta(tail_reasoning)
        if tail_visible:
            content_parts.append(tail_visible)
            if on_delta:
                await on_delta(tail_visible)
            if callbacks and callbacks.on_text_delta:
                await callbacks.on_text_delta(tail_visible)

        parsed_tool_calls: list[ToolCallRequest] = []
        for idx in sorted(acc_calls):
            slot = acc_calls[idx]
            raw_args = "".join(slot["arguments"])
            parsed_tool_calls.append(
                ToolCallRequest(
                    id=slot["id"] or f"call_{uuid.uuid4().hex[:8]}",
                    name=slot["name"],
                    arguments=_parse_tool_arguments(raw_args),
                )
            )

        full_content = "".join(content_parts).strip()
        full_reasoning = "".join([*reasoning_parts, *think_filter.reasoning_parts]).strip()
        if prompt_tokens == 0:
            prompt_tokens = max(
                50,
                sum(
                    len(_content_text(m.get("content", ""))) // 4
                    + _count_images(m.get("content", "")) * 1000
                    for m in messages
                ),
            )
        if completion_tokens == 0:
            tc_chars = sum(len(tc.name) + len(str(tc.arguments)) for tc in parsed_tool_calls)
            completion_tokens = max(
                20, (len(full_content) + len(full_reasoning) + tc_chars) // 4
            )

        usage = TokenUsage(
            prompt_tokens=prompt_tokens,
            cached_prompt_tokens=cached_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
            estimated_cost_usd=estimate_cost(
                model, prompt_tokens, completion_tokens, cached_tokens
            ),
        )
        return LLMResponse(
            content=full_content,
            reasoning_content=full_reasoning,
            tool_calls=parsed_tool_calls,
            usage=usage,
            model=model,
            latency_ms=round((time.perf_counter() - start) * 1000, 2),
        )


class MockLLMClient(BaseLLMClient):
    """Deterministic offline LLM client for local development, TUI preview, tests, and evals."""

    async def chat(
        self,
        messages: list[dict[str, Any]],
        model: str,
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.2,
        json_mode: bool = False,
    ) -> LLMResponse:
        start = time.perf_counter()
        system_prompt = _content_text(messages[0].get("content", "")) if messages else ""
        user_messages = [
            _content_text(m.get("content", "")) for m in messages if m.get("role") == "user"
        ]
        user_image_count = sum(
            _count_images(m.get("content", "")) for m in messages if m.get("role") == "user"
        )
        user_prompt = user_messages[-1] if user_messages else ""
        first_user_prompt = user_messages[0] if user_messages else ""
        tool_messages = [m for m in messages if m.get("role") == "tool"]
        tool_names = {
            t.get("function", {}).get("name", "") for t in (tools or []) if isinstance(t, dict)
        }

        prompt_chars = sum(len(_content_text(m.get("content", ""))) for m in messages)
        prompt_tokens = max(50, prompt_chars // 4 + user_image_count * 1000)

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
                "summary": (
                    "All inline citations and factual claims verified against the evidence catalog."
                ),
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
            topic = first_user_prompt.replace("Research Topic:", "").strip() or "AI Agent Architecture"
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
            content = (
                "Compacted summary:\n"
                "- Completed Goals: inspected workspace files and ran verification checks.\n"
                "- Key Findings: retained discovered URLs, file paths, artifact IDs, and facts."
            )
            return self._finish(model, content, [], prompt_tokens, start)

        # 2b) /learn Skill distillation call
        if "PRISM_LEARNER" in system_prompt:
            learned = {
                "name": "verify-before-commit",
                "description": "Run ruff and pytest checks before committing workspace changes.",
                "body": "## Steps\n1. Run `ruff check src tests`.\n2. Run `pytest -v`.\n3. Verify clean diff before committing.",
            }
            return self._finish(
                model, json.dumps(learned, ensure_ascii=False), [], prompt_tokens, start
            )

        # 2c) AI Commit message generator
        if "PRISM_COMMIT_GEN" in system_prompt:
            return self._finish(
                model, "feat(workspace): refine module logic and tests", [], prompt_tokens, start
            )

        # 3) ResearcherSubAgent ReAct loop
        if "RESEARCHER_SUBAGENT" in system_prompt:
            if len(tool_messages) == 0 and tools:
                query = first_user_prompt[:80].strip()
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
                "summary": f"Completed isolated investigation for: {first_user_prompt[:100]}",
                "evidences": [
                    {
                        "title": "Industry Deep Research Engineering Guide",
                        "url": "https://example.com/agent-architecture",
                        "snippet": (
                            "Orchestrator-worker isolation prevents context pollution "
                            "across subtasks."
                        ),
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
                "- [1] Industry Deep Research Engineering Guide — "
                "https://example.com/agent-architecture\n"
            )
            return self._finish(model, report, [], prompt_tokens, start)

        # 5) General Coding Agent Runtime (PRISM_AGENT)
        if "PRISM_AGENT" in system_prompt:
            # Count tool messages since the latest user message
            recent_tools: list[dict[str, Any]] = []
            for m in reversed(messages):
                if m.get("role") == "user":
                    break
                if m.get("role") == "tool":
                    recent_tools.append(m)

            if not recent_tools and "glob_files" in tool_names:
                calls = [
                    ToolCallRequest(
                        id=f"call_{uuid.uuid4().hex[:8]}",
                        name="glob_files",
                        arguments={"pattern": "**/*", "max_results": 20},
                    )
                ]
                if "update_plan" in tool_names:
                    calls.insert(
                        0,
                        ToolCallRequest(
                            id=f"call_{uuid.uuid4().hex[:8]}",
                            name="update_plan",
                            arguments={
                                "steps": [
                                    {"title": "Inspect workspace files", "status": "in_progress"},
                                    {"title": "Synthesize answer", "status": "pending"},
                                ]
                            },
                        ),
                    )
                return self._finish(
                    model,
                    "",
                    calls,
                    prompt_tokens,
                    start,
                    reasoning="Let me inspect the workspace structure first.",
                )

            summary_reply = (
                f"I inspected the workspace for your request (`{user_prompt[:80].strip()}`).\n\n"
                "Everything is connected and ready. Configure `PRISM_LLM_PROVIDER=openai_compatible` "
                "and `PRISM_API_KEY` in `.env` to run live MiniMax reasoning & coding turns."
            )
            return self._finish(
                model,
                summary_reply,
                [],
                prompt_tokens,
                start,
                reasoning="I have the workspace overview and can answer directly.",
            )

        return self._finish(model, "Mock response completed.", [], prompt_tokens, start)

    async def chat_stream(
        self,
        messages: list[dict[str, Any]],
        model: str,
        on_delta: DeltaCallback | None = None,
        temperature: float = 0.2,
        tools: list[dict[str, Any]] | None = None,
        callbacks: StreamCallbacks | None = None,
        cancel_event: asyncio.Event | None = None,
    ) -> LLMResponse:
        if cancel_event and cancel_event.is_set():
            raise asyncio.CancelledError("Mock stream cancelled.")
        resp = await self.chat(
            messages=messages, model=model, tools=tools, temperature=temperature
        )
        if resp.reasoning_content and callbacks and callbacks.on_reasoning_delta:
            await callbacks.on_reasoning_delta(resp.reasoning_content)
        if resp.content:
            # Emit in small chunks so streaming UI/TUI can be observed realistically
            step = max(12, len(resp.content) // 6)
            for i in range(0, len(resp.content), step):
                if cancel_event and cancel_event.is_set():
                    raise asyncio.CancelledError("Mock stream cancelled.")
                piece = resp.content[i : i + step]
                if on_delta:
                    await on_delta(piece)
                if callbacks and callbacks.on_text_delta:
                    await callbacks.on_text_delta(piece)
        if callbacks and callbacks.on_tool_call_start:
            for tc in resp.tool_calls:
                await callbacks.on_tool_call_start(tc.id, tc.name)
        return resp

    def _finish(
        self,
        model: str,
        content: str,
        tool_calls: list[ToolCallRequest],
        prompt_tokens: int,
        start: float,
        reasoning: str = "",
    ) -> LLMResponse:
        completion_tokens = max(20, (len(content) + len(reasoning) + len(str(tool_calls))) // 4)
        usage = TokenUsage(
            prompt_tokens=prompt_tokens,
            cached_prompt_tokens=0,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
            estimated_cost_usd=estimate_cost(model, prompt_tokens, completion_tokens),
        )
        return LLMResponse(
            content=content,
            reasoning_content=reasoning,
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
        tools: list[dict[str, Any]] | None = None,
        callbacks: StreamCallbacks | None = None,
        cancel_event: asyncio.Event | None = None,
    ) -> LLMResponse:
        model = self.resolve_model(tier)
        return await self.client.chat_stream(
            messages=messages,
            model=model,
            on_delta=on_delta,
            temperature=temperature,
            tools=tools,
            callbacks=callbacks,
            cancel_event=cancel_event,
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
