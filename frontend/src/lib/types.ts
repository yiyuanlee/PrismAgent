export type SessionStatus =
  | "created"
  | "planning"
  | "awaiting_approval"
  | "researching"
  | "synthesizing"
  | "verifying"
  | "completed"
  | "failed";

export interface VerificationResult {
  passed: boolean;
  hallucinated_citations: string[];
  unsupported_claims: string[];
  revised: boolean;
  summary: string;
}

export interface FollowUpTurn {
  id: string;
  question: string;
  answer: string;
  new_evidence_ids: string[];
  created_at: string;
}

export interface Evidence {
  id: string;
  title: string;
  url: string;
  snippet: string;
  key_facts: string[];
  subtask_id: string;
  artifact_id?: string | null;
}

export interface SubTask {
  id: string;
  question: string;
  search_queries: string[];
  status: "pending" | "running" | "completed" | "failed";
  summary: string;
  evidences: Evidence[];
  error?: string | null;
}

export interface ResearchPlan {
  topic: string;
  objective: string;
  subtasks: SubTask[];
}

export interface ResearchSession {
  session_id: string;
  topic: string;
  status: SessionStatus;
  require_approval: boolean;
  plan: ResearchPlan | null;
  final_report: string;
  evidences: Evidence[];
  verification?: VerificationResult | null;
  follow_ups?: FollowUpTurn[];
  total_tokens: number;
  estimated_cost_usd: number;
  error?: string | null;
  created_at: string;
  updated_at: string;
}

export interface SessionSummary {
  session_id: string;
  topic: string;
  status: SessionStatus;
  created_at: string;
  updated_at: string;
}

export interface TraceRecord {
  session_id: string;
  agent_name: string;
  step_type: "llm_call" | "tool_call" | "compaction" | "guardrail" | "verification";
  model?: string | null;
  detail: Record<string, unknown>;
  prompt_tokens: number;
  completion_tokens: number;
  latency_ms: number;
  estimated_cost_usd: number;
  status: "ok" | "error" | "fallback";
  created_at: string;
}

export interface TracesResponse {
  session_id: string;
  summary: {
    total_steps: number;
    llm_calls: number;
    tool_calls: number;
    compactions: number;
    guardrails: number;
    total_tokens: number;
    estimated_cost_usd: number;
  };
  traces: TraceRecord[];
}

export interface LiveEventItem {
  id: string;
  event: string;
  data: Record<string, unknown>;
  receivedAt: string;
}
