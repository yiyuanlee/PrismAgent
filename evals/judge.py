from __future__ import annotations

import json
import re
from typing import Any

from pydantic import BaseModel, Field

from prismagent.llm.client import ModelRouter
from prismagent.schemas import Evidence

CITATION_RE = re.compile(r"\[(\d+)\]")


class CitationAudit(BaseModel):
    cited_ids: list[str] = Field(default_factory=list)
    valid_citations: list[str] = Field(default_factory=list)
    hallucinated_citations: list[str] = Field(default_factory=list)
    evidence_utilization_rate: float = 0.0
    has_hallucinated_citations: bool = False


class JudgeScore(BaseModel):
    factual_grounding: float = Field(..., ge=1.0, le=5.0)
    citation_accuracy: float = Field(..., ge=1.0, le=5.0)
    depth_and_structure: float = Field(..., ge=1.0, le=5.0)
    completeness: float = Field(..., ge=1.0, le=5.0)
    rationale: str = ""

    @property
    def overall(self) -> float:
        return round(
            (
                self.factual_grounding
                + self.citation_accuracy
                + self.depth_and_structure
                + self.completeness
            )
            / 4.0,
            2,
        )


def audit_citations(report: str, evidences: list[Evidence]) -> CitationAudit:
    """Deterministic check verifying every inline [n] citation exists in the evidence catalog."""
    valid_pool = {ev.id for ev in evidences}
    found_unique = sorted(set(CITATION_RE.findall(report)), key=int)
    valid = [cid for cid in found_unique if cid in valid_pool]
    hallucinated = [cid for cid in found_unique if cid not in valid_pool]
    utilization = round(len(valid) / len(valid_pool), 3) if valid_pool else 0.0
    return CitationAudit(
        cited_ids=found_unique,
        valid_citations=valid,
        hallucinated_citations=hallucinated,
        evidence_utilization_rate=utilization,
        has_hallucinated_citations=len(hallucinated) > 0,
    )


def _parse_json(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        cleaned = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:]).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        cleaned = cleaned[start : end + 1]
    return json.loads(cleaned)


async def evaluate_report_with_judge(
    router: ModelRouter,
    topic: str,
    report: str,
    evidences: list[Evidence],
) -> JudgeScore:
    """LLM-as-a-Judge grading report quality on 4 rubric dimensions (1.0 - 5.0)."""
    evidence_text = "\n".join(
        f"[{ev.id}] {ev.title} ({ev.url}): {ev.snippet}" for ev in evidences
    )
    messages = [
        {
            "role": "system",
            "content": (
                "You are EVAL_JUDGE, a strict technical benchmark evaluator. "
                "Score the Deep Research report from 1.0 to 5.0 on four criteria:\n"
                "1) factual_grounding: claims are supported by the evidence catalog.\n"
                "2) citation_accuracy: inline [n] citations match real evidence entries.\n"
                "3) depth_and_structure: clear executive summary, trade-offs, technical rigor.\n"
                "4) completeness: thoroughly answers the research topic.\n"
                "Return strict JSON: "
                '{"factual_grounding": 4.5, "citation_accuracy": 5.0, '
                '"depth_and_structure": 4.0, "completeness": 4.2, "rationale": "..."}'
            ),
        },
        {
            "role": "user",
            "content": (
                f"Topic: {topic}\n\n"
                f"## Evidence Catalog\n{evidence_text or '(none)'}\n\n"
                f"## Report to Evaluate\n{report[:16000]}"
            ),
        },
    ]
    resp = await router.complete(messages, tier="reasoning", temperature=0.0, json_mode=True)
    try:
        raw = _parse_json(resp.content)
        return JudgeScore.model_validate(raw)
    except Exception:  # noqa: BLE001
        return JudgeScore(
            factual_grounding=1.0,
            citation_accuracy=1.0,
            depth_and_structure=1.0,
            completeness=1.0,
            rationale="Judge failed to parse structured score JSON.",
        )
