from __future__ import annotations

import json
import uuid
from collections import Counter
from pathlib import Path
from typing import Any

from prismagent.llm.client import ModelRouter
from prismagent.schemas import ToolCallRequest


class DoomLoopDetector:
    """Detects repeated identical tool calls or consecutive failures to prevent infinite loops."""

    def __init__(self, max_identical_calls: int = 2, max_consecutive_errors: int = 3) -> None:
        self.max_identical_calls = max_identical_calls
        self.max_consecutive_errors = max_consecutive_errors
        self._call_counts: Counter[str] = Counter()
        self._consecutive_errors = 0

    def record_calls(self, calls: list[ToolCallRequest]) -> str | None:
        for c in calls:
            sig = f"{c.name}:{json.dumps(c.arguments, sort_keys=True, ensure_ascii=False)}"
            self._call_counts[sig] += 1
            if self._call_counts[sig] > self.max_identical_calls:
                return f"Doom-loop detected: repeated identical tool call ({c.name})."
        return None

    def record_outcome(self, any_success: bool) -> str | None:
        if any_success:
            self._consecutive_errors = 0
            return None
        self._consecutive_errors += 1
        if self._consecutive_errors >= self.max_consecutive_errors:
            return f"Doom-loop detected: {self._consecutive_errors} consecutive failed tool rounds."
        return None


def _stringify_content_for_text(content: Any) -> str:
    """Safely extract text from either string or multimodal list message content."""
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if not isinstance(item, dict):
                continue
            if item.get("type") == "text":
                parts.append(str(item.get("text", "")))
            elif item.get("type") == "image_url":
                parts.append("[image attached]")
        return "\n".join(parts)
    return str(content or "")


def estimate_messages_tokens(messages: list[dict[str, Any]]) -> int:
    """Fast conservative token estimator (~3.5 chars/token, ~1000 tokens per attached image)."""
    total_chars = 0
    image_tokens = 0
    for m in messages:
        content = m.get("content", "")
        if isinstance(content, list):
            for item in content:
                if not isinstance(item, dict):
                    continue
                if item.get("type") == "text":
                    total_chars += len(str(item.get("text", "")))
                elif item.get("type") == "image_url":
                    image_tokens += 1000
        else:
            total_chars += len(str(content))
        if m.get("tool_calls"):
            total_chars += len(json.dumps(m["tool_calls"], ensure_ascii=False))
    return max(1, int(total_chars / 3.5) + image_tokens)


def group_atomic_turns(messages: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """
    Partition messages into atomic groups so an assistant(tool_calls) message
    is NEVER separated from its matching tool response messages during compaction.
    """
    groups: list[list[dict[str, Any]]] = []
    i = 0
    while i < len(messages):
        msg = messages[i]
        if msg.get("role") == "assistant" and msg.get("tool_calls"):
            group = [msg]
            i += 1
            while i < len(messages) and messages[i].get("role") == "tool":
                group.append(messages[i])
                i += 1
            groups.append(group)
        else:
            groups.append([msg])
            i += 1
    return groups


class ContextManager:
    """Legacy character-based compactor preserved for DeepResearchOrchestrator compatibility."""

    def __init__(self, max_chars: int = 24_000, keep_recent_messages: int = 4) -> None:
        self.max_chars = max_chars
        self.keep_recent_messages = keep_recent_messages

    @staticmethod
    def total_chars(messages: list[dict[str, Any]]) -> int:
        return sum(len(str(m.get("content", ""))) for m in messages)

    async def compact_if_needed(
        self,
        messages: list[dict[str, Any]],
        router: ModelRouter,
    ) -> tuple[list[dict[str, Any]], bool]:
        if self.total_chars(messages) <= self.max_chars:
            return messages, False
        if len(messages) <= self.keep_recent_messages + 2:
            return messages, False

        system_msg = messages[0]
        user_msg = messages[1]
        middle = messages[2 : -self.keep_recent_messages]
        tail = messages[-self.keep_recent_messages :]

        middle_text = "\n".join(
            f"[{m.get('role')}]: {str(m.get('content', ''))[:1500]}" for m in middle
        )
        compaction_prompt = [
            {
                "role": "system",
                "content": (
                    "You are CONTEXT_COMPACTOR. Compress the following intermediate tool logs "
                    "into a concise bullet list preserving all discovered URLs, artifact IDs, "
                    "metrics, and verified facts."
                ),
            },
            {"role": "user", "content": middle_text},
        ]
        resp = await router.complete(compaction_prompt, tier="fast", temperature=0.0)
        compacted_msg = {
            "role": "assistant",
            "content": f"[Compacted Earlier Findings]\n{resp.content}",
        }
        return [system_msg, user_msg, compacted_msg, *tail], True


class ContextEngine:
    """
    Token-aware, Prompt-Cache-friendly, Tool-Pair-safe context manager:
      - L1 Micro-Compaction (zero LLM cost): offloads old large tool outputs to artifacts.
      - L2 Structured Compaction (fast LLM): summarizes middle TurnGroups while keeping
        messages[0] (System Prompt) immutable and keeping recent atomic groups intact.
    """

    def __init__(
        self,
        artifacts_dir: Path,
        max_tokens: int = 96_000,
        l1_ratio: float = 0.60,
        l2_ratio: float = 0.80,
        keep_recent_groups: int = 4,
    ) -> None:
        self.artifacts_dir = artifacts_dir
        self.max_tokens = max_tokens
        self.l1_ratio = l1_ratio
        self.l2_ratio = l2_ratio
        self.keep_recent_groups = keep_recent_groups

    def _micro_compact(
        self, groups: list[list[dict[str, Any]]], min_tool_chars: int = 1200
    ) -> tuple[list[list[dict[str, Any]]], int]:
        """Collapse oversized tool outputs in older groups into artifact pointers."""
        if len(groups) <= self.keep_recent_groups + 1:
            return groups, 0

        collapsed_count = 0
        cutoff = len(groups) - self.keep_recent_groups
        new_groups: list[list[dict[str, Any]]] = [groups[0]]
        for grp in groups[1:cutoff]:
            new_grp: list[dict[str, Any]] = []
            for m in grp:
                content = str(m.get("content", ""))
                if (
                    m.get("role") == "tool"
                    and len(content) > min_tool_chars
                    and not content.startswith("[Micro-compacted:")
                ):
                    self.artifacts_dir.mkdir(parents=True, exist_ok=True)
                    art_id = f"art_{uuid.uuid4().hex[:10]}"
                    (self.artifacts_dir / f"{art_id}.txt").write_text(content, encoding="utf-8")
                    tool_name = m.get("name", "tool")
                    new_m = {
                        **m,
                        "content": (
                            f"[Micro-compacted: {tool_name} returned {len(content)} chars, "
                            f"saved to artifact_id={art_id}. Use read_artifact if needed.]"
                        ),
                    }
                    new_grp.append(new_m)
                    collapsed_count += 1
                else:
                    new_grp.append(m)
            new_groups.append(new_grp)
        new_groups.extend(groups[cutoff:])
        return new_groups, collapsed_count

    async def prepare(
        self,
        messages: list[dict[str, Any]],
        router: ModelRouter,
        force_l2: bool = False,
    ) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        if len(messages) <= 2:
            return messages, None

        before_tokens = estimate_messages_tokens(messages)
        if not force_l2 and before_tokens < int(self.max_tokens * self.l1_ratio):
            return messages, None

        groups = group_atomic_turns(messages)

        # Level 1: Zero-cost micro-compaction of old large tool outputs
        groups, collapsed = self._micro_compact(groups)
        flattened = [m for grp in groups for m in grp]
        after_l1 = estimate_messages_tokens(flattened)

        if not force_l2 and after_l1 < int(self.max_tokens * self.l2_ratio):
            if collapsed > 0:
                return flattened, {
                    "level": "L1",
                    "collapsed_tools": collapsed,
                    "before_tokens": before_tokens,
                    "after_tokens": after_l1,
                }
            return flattened, None

        # Level 2: Tool-pair-safe LLM structured summarization
        if len(groups) <= self.keep_recent_groups + 2:
            return flattened, None

        head = groups[0]  # System prompt stays 100% immutable for Prompt Cache
        middle_groups = groups[1 : -self.keep_recent_groups]
        tail_groups = groups[-self.keep_recent_groups :]

        middle_lines: list[str] = []
        for grp in middle_groups:
            for m in grp:
                role = m.get("role", "unknown")
                name = m.get("name", "")
                label = f"{role}({name})" if name else role
                middle_lines.append(
                    f"[{label}]: {_stringify_content_for_text(m.get('content', ''))[:1200]}"
                )

        compaction_prompt = [
            {
                "role": "system",
                "content": (
                    "You are CONTEXT_COMPACTOR. Compress the following coding/research agent "
                    "history into a concise structured handoff with these exact bullets:\n"
                    "- Completed Goals\n"
                    "- Modified Files & Checkpoints\n"
                    "- Key Findings, Paths & Artifact IDs\n"
                    "- Open Blockers & Next Steps"
                ),
            },
            {"role": "user", "content": "\n".join(middle_lines)[:24_000]},
        ]
        resp = await router.complete(compaction_prompt, tier="fast", temperature=0.0)
        summary_msg = {
            "role": "user",
            "content": f"[Compacted Conversation Handoff]\n{resp.content}",
        }
        result_messages = [*head, summary_msg, *[m for grp in tail_groups for m in grp]]
        after_l2 = estimate_messages_tokens(result_messages)
        return result_messages, {
            "level": "L2",
            "collapsed_tools": collapsed,
            "before_tokens": before_tokens,
            "after_tokens": after_l2,
        }
