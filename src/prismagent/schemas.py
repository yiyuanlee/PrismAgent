from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


# =====================================================================
# Shared & Tool Schemas
# =====================================================================

RiskLevel = Literal["read", "write", "exec", "network"]
ApprovalMode = Literal["suggest", "auto-edit", "full-auto"]
SessionMode = Literal["code", "plan", "research"]
AgentSessionStatus = Literal["idle", "running", "awaiting_approval", "cancelled", "failed"]
ApprovalDecision = Literal["approve", "approve_session", "approve_rule", "reject"]
RuleEffect = Literal["allow", "deny"]
RuleScope = Literal["workspace", "global"]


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
    diff: str | None = None
    latency_ms: float = 0.0
    error: str | None = None


class TokenUsage(BaseModel):
    prompt_tokens: int = 0
    cached_prompt_tokens: int = 0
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


# =====================================================================
# v2 General Coding/Autonomous Agent Runtime Schemas
# =====================================================================


class PlanStep(BaseModel):
    """A structured progress item maintained by the agent via update_plan."""

    title: str
    status: Literal["pending", "in_progress", "done", "skipped", "failed"] = "pending"


class PendingApproval(BaseModel):
    """Represents a tool call paused for human-in-the-loop approval."""

    call_id: str
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    risk_level: RiskLevel = "exec"
    reason: str = ""
    preview_diff: str | None = None
    suggested_rule: str | None = None
    created_at: str = Field(default_factory=utc_now_iso)


class ApprovalRule(BaseModel):
    """Persistent fine-grained command allow/deny rule."""

    rule_id: str
    pattern: str
    effect: RuleEffect = "allow"
    scope: RuleScope = "workspace"
    workspace_root: str = ""
    created_at: str = Field(default_factory=utc_now_iso)


class ArenaCandidate(BaseModel):
    """One isolated worktree contestant inside a Best-of-N Arena run."""

    label: str
    session_id: str
    tier: Literal["reasoning", "fast"] = "reasoning"
    extra_instruction: str = ""
    worktree_branch: str | None = None
    verify_result: dict[str, Any] | None = None


class ArenaRun(BaseModel):
    """Parallel Best-of-N coding competition across isolated Git worktrees."""

    arena_id: str
    title: str
    prompt: str
    workspace_root: str
    verify_command: str = ""
    status: Literal["running", "ready", "completed", "failed"] = "running"
    candidates: list[ArenaCandidate] = Field(default_factory=list)
    winner_session_id: str | None = None
    winner_merge_message: str | None = None
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)


class CheckpointRecord(BaseModel):
    """Workspace snapshot metadata enabling safe /undo rollback."""

    checkpoint_id: str
    session_id: str
    workspace_root: str
    backend: Literal["git_tree", "file_backup"]
    ref_value: str
    label: str = ""
    created_at: str = Field(default_factory=utc_now_iso)


class AgentSession(BaseModel):
    """Persistent state of a general multi-turn PrismAgent session."""

    session_id: str
    title: str = "New Session"
    workspace_root: str = "."
    mode: SessionMode = "code"
    approval_mode: ApprovalMode = "auto-edit"
    status: AgentSessionStatus = "idle"
    messages: list[dict[str, Any]] = Field(default_factory=list)
    plan_steps: list[PlanStep] = Field(default_factory=list)
    session_allowlist: list[str] = Field(default_factory=list)
    pending_approvals: list[PendingApproval] = Field(default_factory=list)
    active_checkpoint_id: str | None = None
    worktree_branch: str | None = None
    worktree_path: str | None = None
    source_research_id: str | None = None
    total_tokens: int = 0
    cached_tokens: int = 0
    estimated_cost_usd: float = 0.0
    error: str | None = None
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)


class AgentEvent(BaseModel):
    """Persisted and streamed event emitted by AgentRuntime."""

    id: int = 0
    event: str
    session_id: str
    data: dict[str, Any] = Field(default_factory=dict)
    timestamp: str = Field(default_factory=utc_now_iso)


# =====================================================================
# v1 Deep Research Pipeline Schemas (Preserved for Backwards Compatibility)
# =====================================================================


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
