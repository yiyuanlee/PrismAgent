from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from prismagent.llm.client import OpenAICompatibleClient, StreamCallbacks


def _sse_bytes(chunks: list[dict | str]) -> bytes:
    lines: list[str] = []
    for item in chunks:
        if isinstance(item, str):
            lines.append(f"data: {item}\n\n")
        else:
            lines.append(f"data: {json.dumps(item)}\n\n")
    return "".join(lines).encode("utf-8")


async def test_streaming_tool_calls_think_tags_and_cached_tokens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sse_payload = _sse_bytes(
        [
            {"choices": [{"delta": {"content": "<thi"}}]},
            {"choices": [{"delta": {"content": "nk>check file</think>Inspecting now."}}]},
            {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "id": "call_abc",
                                    "type": "function",
                                    "function": {"name": "read_file", "arguments": '{"path": '},
                                }
                            ]
                        }
                    }
                ]
            },
            {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "function": {"arguments": '"README.md", "start_line": 1}'},
                                }
                            ]
                        }
                    }
                ]
            },
            {
                "choices": [],
                "usage": {
                    "prompt_tokens": 1000,
                    "completion_tokens": 120,
                    "total_tokens": 1120,
                    "prompt_tokens_details": {"cached_tokens": 600},
                },
            },
            "[DONE]",
        ]
    )

    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, content=sse_payload, request=request)
    )
    orig_async_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda *args, **kwargs: orig_async_client(transport=transport, timeout=10.0),
    )

    reasoning_chunks: list[str] = []
    text_chunks: list[str] = []
    started_tools: list[tuple[str, str]] = []

    async def _on_r(d: str) -> None:
        reasoning_chunks.append(d)

    async def _on_t(d: str) -> None:
        text_chunks.append(d)

    async def _on_tc(cid: str, name: str) -> None:
        started_tools.append((cid, name))

    client = OpenAICompatibleClient(api_key="sk-test", base_url="https://api.minimaxi.com/v1")
    resp = await client.chat_stream(
        messages=[{"role": "user", "content": "read readme"}],
        model="MiniMax-M2.5",
        tools=[{"type": "function", "function": {"name": "read_file", "parameters": {}}}],
        callbacks=StreamCallbacks(
            on_reasoning_delta=_on_r,
            on_text_delta=_on_t,
            on_tool_call_start=_on_tc,
        ),
    )

    assert resp.content == "Inspecting now."
    assert resp.reasoning_content == "check file"
    assert "".join(reasoning_chunks) == "check file"
    assert "".join(text_chunks) == "Inspecting now."
    assert started_tools == [("call_abc", "read_file")]
    assert len(resp.tool_calls) == 1
    assert resp.tool_calls[0].name == "read_file"
    assert resp.tool_calls[0].arguments == {"path": "README.md", "start_line": 1}
    assert resp.usage.cached_prompt_tokens == 600


async def test_minimax_payload_sanitization_and_cancel() -> None:
    client = OpenAICompatibleClient(api_key="sk-test", base_url="https://api.minimaxi.com/v1")
    payload = client._build_payload(
        messages=[{"role": "user", "content": "hi"}],
        model="MiniMax-M2.5",
        tools=None,
        temperature=0.0,
        json_mode=True,
    )
    assert payload["temperature"] == 0.01
    assert "response_format" not in payload

    cancel_ev = asyncio.Event()
    cancel_ev.set()
    with pytest.raises(asyncio.CancelledError):
        await client.chat_stream(
            messages=[{"role": "user", "content": "hi"}],
            model="MiniMax-M2.5",
            cancel_event=cancel_ev,
        )
