from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "evals"))

from judge import audit_citations, evaluate_report_with_judge
from run_eval import compare_reports

from prismagent.llm.client import (
    MockLLMClient,
    ModelRouter,
    OpenAICompatibleClient,
    ThinkTagStreamFilter,
    is_reasoning_only_model,
)
from prismagent.schemas import Evidence


def test_reasoning_model_payload_sanitization() -> None:
    client = OpenAICompatibleClient(api_key="test", base_url="https://api.deepseek.com/v1")

    assert is_reasoning_only_model("deepseek-reasoner") is True
    assert is_reasoning_only_model("deepseek-chat") is False

    reasoner_payload = client._build_payload(
        messages=[{"role": "user", "content": "hi"}],
        model="deepseek-reasoner",
        tools=None,
        temperature=0.2,
        json_mode=True,
    )
    assert "temperature" not in reasoner_payload
    assert "response_format" not in reasoner_payload

    chat_payload = client._build_payload(
        messages=[{"role": "user", "content": "hi"}],
        model="deepseek-chat",
        tools=None,
        temperature=0.2,
        json_mode=True,
    )
    assert chat_payload["temperature"] == 0.2
    assert chat_payload["response_format"] == {"type": "json_object"}


def test_citation_hallucination_detection() -> None:
    evidences = [
        Evidence(id="1", title="Src A", url="https://a.example", snippet="fact A"),
        Evidence(id="2", title="Src B", url="https://b.example", snippet="fact B"),
    ]
    clean_report = "Claim supported by [1] and corroborated by [2]."
    clean_audit = audit_citations(clean_report, evidences)
    assert clean_audit.has_hallucinated_citations is False
    assert clean_audit.valid_citations == ["1", "2"]
    assert clean_audit.evidence_utilization_rate == 1.0

    hallucinated_report = "Claim cites [1] and a nonexistent source [99]."
    bad_audit = audit_citations(hallucinated_report, evidences)
    assert bad_audit.has_hallucinated_citations is True
    assert bad_audit.hallucinated_citations == ["99"]
    assert bad_audit.valid_citations == ["1"]


async def test_llm_as_a_judge_and_diff_comparison(tmp_path: Path) -> None:
    router = ModelRouter(MockLLMClient(), "mock-fast", "mock-reasoning")
    evidences = [Evidence(id="1", title="Guide", url="https://example.com", snippet="snippet")]
    score = await evaluate_report_with_judge(
        router=router,
        topic="Agent Eval",
        report="# Report\nSupported claim [1].",
        evidences=evidences,
    )
    assert 1.0 <= score.overall <= 5.0
    assert score.citation_accuracy == 5.0

    base = tmp_path / "base.json"
    cand = tmp_path / "cand.json"
    base.write_text(
        json.dumps(
            {
                "tag": "baseline",
                "pass_rate_pct": 60.0,
                "citation_hallucination_rate_pct": 20.0,
                "avg_judge_score": 3.4,
                "p95_latency_ms": 2500.0,
                "avg_tokens": 8000.0,
                "total_cost_usd": 0.05,
            }
        ),
        encoding="utf-8",
    )
    cand.write_text(
        json.dumps(
            {
                "tag": "v2",
                "pass_rate_pct": 90.0,
                "citation_hallucination_rate_pct": 5.0,
                "avg_judge_score": 4.4,
                "p95_latency_ms": 1400.0,
                "avg_tokens": 5200.0,
                "total_cost_usd": 0.03,
            }
        ),
        encoding="utf-8",
    )
    diff_md = compare_reports(base, cand)
    assert "+30.0% (improved)" in diff_md
    assert "-15.0% (improved)" in diff_md


def test_think_tag_stream_filter_across_chunk_boundaries() -> None:
    flt = ThinkTagStreamFilter()
    chunks = ["<thi", "nk>internal", " reasoning</th", "ink>Hello ", "world!"]
    visible = "".join(flt.feed(c) for c in chunks) + flt.flush()
    assert visible == "Hello world!"
    assert "".join(flt.reasoning_parts) == "internal reasoning"
