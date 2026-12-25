from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from httpx import ASGITransport, AsyncClient

from prismagent.api.server import create_app
from prismagent.config import Settings
from prismagent.core.context import ContextEngine, group_atomic_turns
from prismagent.core.store import StateStore
from prismagent.llm.client import BaseLLMClient, LLMResponse, MockLLMClient, ModelRouter
from prismagent.runtime.engine import AgentRuntime
from prismagent.schemas import TokenUsage, ToolCallRequest
from prismagent.skills.loader import discover_instructions, discover_skills


class ApprovalTestLLM(BaseLLMClient):
    """Emits a run_command call requiring approval, then finishes once tool result returns."""

    async def chat(
        self,
        messages: list[dict[str, Any]],
        model: str,
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.2,
        json_mode: bool = False,
    ) -> LLMResponse:
        tool_msgs = [m for m in messages if m.get("role") == "tool"]
        if not tool_msgs:
            return LLMResponse(
                content="",
                tool_calls=[
                    ToolCallRequest(
                        id="call_shell_1",
                        name="run_command",
                        arguments={"command": "echo APPROVED_RUN"},
                    )
                ],
                usage=TokenUsage(prompt_tokens=40, completion_tokens=15, total_tokens=55),
                model=model,
            )
        return LLMResponse(
            content=f"Command outcome: {tool_msgs[-1]['content']}",
            tool_calls=[],
            usage=TokenUsage(prompt_tokens=60, completion_tokens=20, total_tokens=80),
            model=model,
        )


async def test_agent_runtime_approval_pause_and_resume(tmp_path: Path) -> None:
    settings = Settings(
        llm_provider="mock",
        workspace_root=tmp_path,
        approval_mode="suggest",
        db_path=tmp_path / "test.db",
        artifacts_dir=tmp_path / "artifacts",
    )
    store = StateStore(settings.db_path)
    await store.init()
    router = ModelRouter(ApprovalTestLLM(), "mock-fast", "mock-reasoning")
    runtime = AgentRuntime(settings=settings, router=router, store=store, workspace_root=tmp_path)

    sess = await runtime.create_session(title="Approval Test", approval_mode="suggest")
    queue = runtime.subscribe(sess.session_id)

    turn_task = runtime.start_turn_background(sess.session_id, "Run echo command")

    # Wait for approval_required event
    approval_call_id = ""
    for _ in range(20):
        evt = await asyncio.wait_for(queue.get(), timeout=5.0)
        if evt.event == "approval_required":
            approval_call_id = evt.data["call_id"]
            break

    assert approval_call_id == "call_shell_1"
    resolved = await runtime.resolve_approval(
        sess.session_id, approval_call_id, decision="approve_session"
    )
    assert resolved is True

    final_sess = await asyncio.wait_for(turn_task, timeout=10.0)
    assert final_sess.status == "idle"
    assert "exec:echo" in final_sess.session_allowlist
    assert any(
        "APPROVED_RUN" in str(m.get("content", ""))
        for m in final_sess.messages
        if m.get("role") == "assistant"
    )
    runtime.unsubscribe(sess.session_id, queue)
    await runtime.shutdown()


async def test_context_engine_tool_pair_safety_and_l1_l2_compaction(tmp_path: Path) -> None:
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": "STATIC_SYSTEM_PROMPT"},
        {"role": "user", "content": "Inspect codebase"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}],
        },
        {"role": "tool", "tool_call_id": "c1", "name": "read_file", "content": "X" * 3000},
        {"role": "assistant", "content": "Found details."},
        {"role": "user", "content": "Next question 1"},
        {"role": "assistant", "content": "Answer 1"},
        {"role": "user", "content": "Next question 2"},
        {"role": "assistant", "content": "Answer 2"},
        {"role": "user", "content": "Latest question"},
    ]

    groups = group_atomic_turns(messages)
    # The assistant(tool_calls) + tool message must be grouped together atomically
    tool_group = next(g for g in groups if len(g) == 2)
    assert tool_group[0]["role"] == "assistant"
    assert tool_group[1]["role"] == "tool"

    router = ModelRouter(MockLLMClient(), "mock-fast", "mock-reasoning")
    engine = ContextEngine(
        artifacts_dir=tmp_path / "artifacts",
        max_tokens=900,
        l1_ratio=0.5,
        l2_ratio=0.85,
        keep_recent_groups=3,
    )
    compacted, meta = await engine.prepare(messages, router)
    assert meta is not None
    assert compacted[0]["content"] == "STATIC_SYSTEM_PROMPT"
    # L1 micro-compaction should offload the 3000-char tool output
    assert any("[Micro-compacted:" in str(m.get("content", "")) for m in compacted)

    # Forced L2 compaction keeps system prompt and intact tail groups
    l2_msgs, l2_meta = await engine.prepare(compacted, router, force_l2=True)
    assert l2_meta is not None and l2_meta["level"] == "L2"
    assert l2_msgs[0]["content"] == "STATIC_SYSTEM_PROMPT"
    assert "[Compacted Conversation Handoff]" in l2_msgs[1]["content"]


def test_repair_dangling_tool_calls() -> None:
    msgs: list[dict[str, Any]] = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "do it"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "a", "arguments": "{}"}},
                {"id": "c2", "type": "function", "function": {"name": "b", "arguments": "{}"}},
            ],
        },
        {"role": "tool", "tool_call_id": "c1", "name": "a", "content": "ok"},
    ]
    AgentRuntime._repair_dangling_tool_calls(msgs)
    assert len(msgs) == 5
    assert msgs[-1]["role"] == "tool"
    assert msgs[-1]["tool_call_id"] == "c2"
    assert "Cancelled" in msgs[-1]["content"]


def test_skills_and_instructions_discovery(tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_text("Always run pytest before finishing.\n")
    skill_dir = tmp_path / ".prism" / "skills" / "deploy-check"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: deploy-check\ndescription: Verify production rollout checklist\n---\n# Steps\n"
    )

    instr = discover_instructions(tmp_path)
    assert "Always run pytest" in instr
    skills = discover_skills(tmp_path)
    assert any(s.name == "deploy-check" and "rollout" in s.description for s in skills)


async def test_v2_sessions_api_and_event_persistence(tmp_path: Path) -> None:
    settings = Settings(
        llm_provider="mock",
        workspace_root=tmp_path,
        db_path=tmp_path / "api.db",
        artifacts_dir=tmp_path / "artifacts",
    )
    api = create_app(settings)
    await api.state.store.init()

    transport = ASGITransport(app=api)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post("/api/sessions", json={"title": "API Test", "mode": "code"})
        assert resp.status_code == 200
        sid = resp.json()["session_id"]

        send = await client.post(
            f"/api/sessions/{sid}/messages", json={"content": "Inspect workspace files"}
        )
        assert send.status_code == 200

        for _ in range(30):
            st = await client.get(f"/api/sessions/{sid}")
            if st.json()["status"] == "idle" and len(st.json()["messages"]) >= 3:
                break
            await asyncio.sleep(0.05)

        final_state = (await client.get(f"/api/sessions/{sid}")).json()
        assert final_state["status"] == "idle"
        assert final_state["total_tokens"] > 0

        events = await api.state.store.get_events_after(sid, last_event_id=0)
        event_types = [e.event for e in events]
        assert "turn_start" in event_types
        assert "turn_done" in event_types

        # Verify workspace explorer, patch, and traces endpoints for Web Console
        (tmp_path / "sample.py").write_text("print('hi')\n")
        files_resp = await client.get("/api/workspace/files")
        assert files_resp.status_code == 200
        assert any(e["path"] == "sample.py" for e in files_resp.json()["entries"])

        file_resp = await client.get("/api/workspace/file", params={"path": "sample.py"})
        assert file_resp.status_code == 200
        assert "print('hi')" in file_resp.json()["content"]

        # Path escape blocked on workspace file API
        escape_resp = await client.get("/api/workspace/file", params={"path": "../secret.txt"})
        assert escape_resp.status_code == 403

        patch_resp = await client.patch(
            f"/api/sessions/{sid}", json={"mode": "plan", "approval_mode": "suggest"}
        )
        assert patch_resp.status_code == 200
        assert patch_resp.json()["mode"] == "plan"
        assert patch_resp.json()["approval_mode"] == "suggest"

        traces_resp = await client.get(f"/api/sessions/{sid}/traces")
        assert traces_resp.status_code == 200
        assert traces_resp.json()["summary"]["llm_calls"] > 0

        # Verify multimodal image attachment turn via POST /api/sessions/{id}/messages
        prev_count = len((await client.get(f"/api/sessions/{sid}")).json()["messages"])
        tiny_png = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
        img_send = await client.post(
            f"/api/sessions/{sid}/messages",
            json={
                "content": "Check this UI screenshot",
                "tier": "reasoning",
                "images": [{"name": "ui.png", "data_url": tiny_png}],
            },
        )
        assert img_send.status_code == 200
        for _ in range(40):
            st2 = (await client.get(f"/api/sessions/{sid}")).json()
            if st2["status"] == "idle" and len(st2["messages"]) > prev_count:
                break
            await asyncio.sleep(0.05)
        msgs = (await client.get(f"/api/sessions/{sid}")).json()["messages"]
        assert any(
            isinstance(m.get("content"), list)
            and any(p.get("type") == "image_url" for p in m["content"])
            for m in msgs
        )

        # Verify GET/PATCH /api/settings hot-updates runtime models
        s_get = await client.get("/api/settings")
        assert s_get.status_code == 200
        assert s_get.json()["llm_provider"] == "mock"

        s_patch = await client.patch(
            "/api/settings",
            json={
                "reasoning_model": "MiniMax-M4",
                "fast_model": "MiniMax-M3.1-Flash",
                "persist_env": False,
            },
        )
        assert s_patch.status_code == 200
        assert s_patch.json()["reasoning_model"] == "MiniMax-M4"
        assert s_patch.json()["fast_model"] == "MiniMax-M3.1-Flash"
