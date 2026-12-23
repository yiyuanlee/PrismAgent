from __future__ import annotations

from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from prismagent.agents.orchestrator import DeepResearchOrchestrator
from prismagent.api.server import create_app
from prismagent.config import Settings
from prismagent.core.context import ContextManager, DoomLoopDetector
from prismagent.core.store import StateStore
from prismagent.llm.client import MockLLMClient, ModelRouter, build_llm_router
from prismagent.schemas import ToolCallRequest
from prismagent.tools.research_tools import build_default_tool_registry


@pytest.fixture
def test_settings(tmp_path: Path) -> Settings:
    return Settings(
        llm_provider="mock",
        db_path=tmp_path / "test.db",
        artifacts_dir=tmp_path / "artifacts",
    )


async def test_end_to_end_research_flow(test_settings: Settings) -> None:
    store = StateStore(test_settings.db_path)
    await store.init()
    router = build_llm_router(test_settings)
    tools = build_default_tool_registry(test_settings)
    orchestrator = DeepResearchOrchestrator(test_settings, router, tools, store)

    session = await orchestrator.create_session("Multi-Agent Systems", require_approval=False)
    final = await orchestrator.run_until_pause_or_done(session.session_id)

    assert final.status == "completed"
    assert final.plan is not None
    assert len(final.plan.subtasks) == 3
    assert all(st.status == "completed" for st in final.plan.subtasks)
    assert len(final.evidences) >= 1
    assert "[1]" in final.final_report
    assert final.total_tokens > 0

    traces = await store.get_traces(session.session_id)
    assert any(t.agent_name == "PlannerAgent" for t in traces)
    assert any(t.step_type == "tool_call" for t in traces)
    assert any(t.agent_name == "SynthesizerAgent" for t in traces)


async def test_hitl_pause_and_resume(test_settings: Settings) -> None:
    store = StateStore(test_settings.db_path)
    await store.init()
    router = build_llm_router(test_settings)
    tools = build_default_tool_registry(test_settings)
    orchestrator = DeepResearchOrchestrator(test_settings, router, tools, store)

    session = await orchestrator.create_session("MCP Architecture", require_approval=True)
    paused = await orchestrator.run_until_pause_or_done(session.session_id)

    assert paused.status == "awaiting_approval"
    assert paused.plan is not None
    assert paused.final_report == ""

    # User approves only the first 2 subtasks
    resumed = await orchestrator.approve_and_resume(
        session.session_id, updated_subtasks=paused.plan.subtasks[:2]
    )
    assert resumed.status == "completed"
    assert resumed.plan is not None
    assert len(resumed.plan.subtasks) == 2
    assert "Deep Research Report" in resumed.final_report


async def test_context_compaction_and_doom_loop() -> None:
    router = ModelRouter(MockLLMClient(), "mock-fast", "mock-reasoning")
    cm = ContextManager(max_chars=200, keep_recent_messages=2)
    messages = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "topic"},
        {"role": "assistant", "content": "A" * 300},
        {"role": "tool", "content": "B" * 300},
        {"role": "assistant", "content": "recent1"},
        {"role": "tool", "content": "recent2"},
    ]
    compacted, did_compact = await cm.compact_if_needed(messages, router)
    assert did_compact is True
    assert len(compacted) == 5
    assert "[Compacted Earlier Findings]" in compacted[2]["content"]

    detector = DoomLoopDetector(max_identical_calls=2, max_consecutive_errors=2)
    call = ToolCallRequest(id="1", name="web_search", arguments={"query": "same"})
    assert detector.record_calls([call]) is None
    assert detector.record_calls([call]) is None
    assert detector.record_calls([call]) is not None

    assert detector.record_outcome(False) is None
    assert detector.record_outcome(False) is not None


async def test_fastapi_endpoints(test_settings: Settings) -> None:
    api = create_app(test_settings)
    await api.state.store.init()
    transport = ASGITransport(app=api)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        health = await client.get("/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"

        created = await client.post(
            "/api/research", json={"topic": "Agent Eval Benchmarks", "require_approval": False}
        )
        assert created.status_code == 200
        session_id = created.json()["session_id"]

        # Wait briefly for background mock task to finish
        for _ in range(20):
            resp = await client.get(f"/api/research/{session_id}")
            if resp.json()["status"] == "completed":
                break
            import asyncio

            await asyncio.sleep(0.05)

        final_resp = await client.get(f"/api/research/{session_id}")
        assert final_resp.json()["status"] == "completed"

        traces_resp = await client.get(f"/api/research/{session_id}/traces")
        assert traces_resp.status_code == 200
        assert traces_resp.json()["summary"]["llm_calls"] > 0


async def test_online_verifier_and_followup_deep_dive(test_settings: Settings) -> None:
    store = StateStore(test_settings.db_path)
    await store.init()
    router = build_llm_router(test_settings)
    tools = build_default_tool_registry(test_settings)
    orchestrator = DeepResearchOrchestrator(test_settings, router, tools, store)

    session = await orchestrator.create_session("AI Agent Sandboxing", require_approval=False)
    final = await orchestrator.run_until_pause_or_done(session.session_id)

    assert final.status == "completed"
    assert final.verification is not None
    assert final.verification.passed is True
    assert final.verification.revised is False

    traces = await store.get_traces(session.session_id)
    assert any(t.step_type == "verification" for t in traces)

    # Trigger targeted Follow-up Deep Dive
    updated = await orchestrator.run_followup(
        session.session_id, "Compare Firecracker vs Docker cold start latency"
    )
    assert updated.status == "completed"
    assert len(updated.follow_ups) == 1
    assert "Follow-up Deep Dive #1" in updated.final_report
    assert "Targeted Deep-Dive Findings" in updated.final_report


async def test_verifier_triggers_self_correction_on_hallucinated_citation(
    test_settings: Settings,
) -> None:
    class HallucinatingMockClient(MockLLMClient):
        async def chat(self, messages, model, tools=None, temperature=0.2, json_mode=False):  # type: ignore[override]
            sys_prompt = messages[0].get("content", "") if messages else ""
            if "SYNTHESIZER_AGENT" in sys_prompt and "self-correction" not in sys_prompt:
                resp = await super().chat(messages, model, tools, temperature, json_mode)
                resp.content += "\nUnsupported fabricated claim [99]."
                return resp
            return await super().chat(messages, model, tools, temperature, json_mode)

    store = StateStore(test_settings.db_path)
    await store.init()
    router = ModelRouter(HallucinatingMockClient(), "mock-fast", "mock-reasoning")
    tools = build_default_tool_registry(test_settings)
    orchestrator = DeepResearchOrchestrator(test_settings, router, tools, store)

    session = await orchestrator.create_session("Citation Grounding", require_approval=False)
    final = await orchestrator.run_until_pause_or_done(session.session_id)

    assert final.status == "completed"
    assert final.verification is not None
    assert final.verification.revised is True
    assert final.verification.passed is True
    assert "[99]" not in final.final_report
