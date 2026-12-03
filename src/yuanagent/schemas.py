from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


class Evidence(BaseModel):
    """A single verifiable piece of evidence collected by a researcher sub-agent."""

    id: str
    title: str
    url: str
    snippet: str
    key_facts: list[str] = Field(default_factory=list)
    subtask_id: str = ""
    artifact_id: str | None = None


class SubTask(BaseModel):
    """An orthogonal sub-question assigned to an isolated ResearcherSubAgent."""

    id: str
    question: str
    search_queries: list[str] = Field(default_factory=list)
    status: Literal["pending", "running", "completed", "failed"] = "pending"
    summary: str = ""
    evidences: list[Evidence] = Field(default_factory=list)
    error: str | None = None


class ResearchPlan(BaseModel):
    """Structured output from PlannerAgent."""

    topic: str
    objective: str
    subtasks: list[SubTask]


class ToolCallRequest(BaseModel):
    id: str
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class ToolExecutionResult(BaseModel):
    tool_call_id: str
    tool_name: str
    ok: bool
    output: str
    artifact_id: str | None = None
    latency_ms: float = 0.0
    error: str | None = None


class TokenUsage(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    estimated_cost_usd: float = 0.0


class TraceRecord(BaseModel):
    """Observability record stored per LLM or tool execution step."""

    session_id: str
    agent_name: str
    step_type: Literal["llm_call", "tool_call", "compaction", "guardrail", "verification"]
    model: str | None = None
    detail: dict[str, Any] = Field(default_factory=dict)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: float = 0.0
    estimated_cost_usd: float = 0.0
    status: Literal["ok", "error", "fallback"] = "ok"
    created_at: str = Field(default_factory=utc_now_iso)


class VerificationResult(BaseModel):
    """Online reflection & citation/fact audit result from VerifierAgent."""

    passed: bool = True
    hallucinated_citations: list[str] = Field(default_factory=list)
    unsupported_claims: list[str] = Field(default_factory=list)
    revised: bool = False
    summary: str = ""


class FollowUpTurn(BaseModel):
    """A targeted follow-up deep dive appended to a completed research session."""

    id: str
    question: str
    answer: str
    new_evidence_ids: list[str] = Field(default_factory=list)
    created_at: str = Field(default_factory=utc_now_iso)


class ResearchSession(BaseModel):
    """Persistent state of an end-to-end research session."""

    session_id: str
    topic: str
    status: Literal[
        "created",
        "planning",
        "awaiting_approval",
        "researching",
        "synthesizing",
        "verifying",
        "completed",
        "failed",
    ] = "created"
    require_approval: bool = False
    plan: ResearchPlan | None = None
    final_report: str = ""
    evidences: list[Evidence] = Field(default_factory=list)
    verification: VerificationResult | None = None
    follow_ups: list[FollowUpTurn] = Field(default_factory=list)
    total_tokens: int = 0
    estimated_cost_usd: float = 0.0
    error: str | None = None
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)


class SSEEvent(BaseModel):
    """Real-time event streamed to clients over Server-Sent Events."""

    event: str
    session_id: str
    data: dict[str, Any] = Field(default_factory=dict)
    timestamp: str = Field(default_factory=utc_now_iso)
