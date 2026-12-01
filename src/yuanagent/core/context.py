from __future__ import annotations

import json
from collections import Counter
from typing import Any

from yuanagent.llm.client import ModelRouter
from yuanagent.schemas import ToolCallRequest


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


class ContextManager:
    """Monitors message history size and performs LLM-backed compaction when over budget."""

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
