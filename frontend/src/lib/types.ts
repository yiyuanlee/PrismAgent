// =====================================================================
// v1 Deep Research Types (Preserved)
// =====================================================================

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
    cached_tokens?: number;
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

// =====================================================================
// v2 Antigravity / Codex Workspace Console Types
// =====================================================================

export type RiskLevel = "read" | "write" | "exec" | "network";
export type ApprovalMode = "suggest" | "auto-edit" | "full-auto";
export type SessionMode = "code" | "plan" | "research";
export type AgentSessionStatus =
  | "idle"
  | "running"
  | "awaiting_approval"
  | "cancelled"
  | "failed";
export type ApprovalDecision = "approve" | "approve_session" | "approve_rule" | "reject";
export type RuleEffect = "allow" | "deny";
export type RuleScope = "workspace" | "global";

export interface HealthInfo {
  status: string;
  version: string;
  provider: string;
  fast_model?: string;
  reasoning_model?: string;
  sandbox: string;
  workspace: string;
}

export interface ToolMetadata {
  name: string;
  description: string;
  source: string;
  risk_level: RiskLevel;
  is_concurrency_safe: boolean;
}

export interface WorkspaceEntry {
  path: string;
  name: string;
  is_dir: boolean;
  depth: number;
}

export interface WorkspaceFilesResponse {
  workspace_root: string;
  workspace_name: string;
  entries: WorkspaceEntry[];
}

export interface WorkspaceFileContent {
  path: string;
  size_bytes: number;
  truncated: boolean;
  content: string;
}

export interface PlanStep {
  title: string;
  status: "pending" | "in_progress" | "done" | "skipped" | "failed";
}

export interface PendingApproval {
  call_id: string;
  tool_name: string;
  arguments: Record<string, unknown>;
  risk_level: RiskLevel;
  reason: string;
  preview_diff?: string | null;
  suggested_rule?: string | null;
  created_at: string;
}

export interface ApprovalRule {
  rule_id: string;
  pattern: string;
  effect: RuleEffect;
  scope: RuleScope;
  workspace_root: string;
  created_at: string;
}

export interface TerminalExecResult {
  command: string;
  cwd: string;
  exit_code: number;
  stdout: string;
  stderr: string;
  duration_ms: number;
}

export interface ImageAttachment {
  name: string;
  data_url: string;
}

export interface MultimodalContentPart {
  type: "text" | "image_url" | string;
  text?: string;
  image_url?: { url: string };
}

export interface AgentMessage {
  role: "system" | "user" | "assistant" | "tool";
  content: string | MultimodalContentPart[];
  name?: string;
  tool_call_id?: string;
  tool_calls?: Array<{
    id: string;
    type: string;
    function: { name: string; arguments: string };
  }>;
}

export interface AgentSession {
  session_id: string;
  title: string;
  workspace_root: string;
  mode: SessionMode;
  approval_mode: ApprovalMode;
  status: AgentSessionStatus;
  messages: AgentMessage[];
  plan_steps: PlanStep[];
  session_allowlist: string[];
  pending_approvals: PendingApproval[];
  active_checkpoint_id?: string | null;
  worktree_branch?: string | null;
  worktree_path?: string | null;
  source_research_id?: string | null;
  total_tokens: number;
  cached_tokens: number;
  estimated_cost_usd: number;
  context_tokens?: number;
  max_context_tokens?: number;
  context_pct?: number;
  error?: string | null;
  created_at: string;
  updated_at: string;
}

export interface AgentSessionSummary {
  session_id: string;
  title: string;
  workspace_root: string;
  mode: SessionMode;
  approval_mode: ApprovalMode;
  status: AgentSessionStatus;
  worktree_branch?: string | null;
  source_research_id?: string | null;
  created_at: string;
  updated_at: string;
}

export interface AgentEventRecord {
  id: number;
  event: string;
  session_id: string;
  data: Record<string, unknown>;
  timestamp: string;
}

export interface DiffFileEntry {
  path: string;
  status: "added" | "modified" | "deleted" | string;
  added: number;
  removed: number;
  diff: string;
}

export interface AgentDiffResponse {
  session_id: string;
  checkpoint_id: string | null;
  diff: string;
  files?: DiffFileEntry[];
}

export interface RuntimeSettings {
  llm_provider: "openai_compatible" | "mock";
  base_url: string;
  fast_model: string;
  reasoning_model: string;
  approval_mode: ApprovalMode;
  sandbox_backend: string;
  api_key_configured: boolean;
  api_key_masked: string;
  workspace_root: string;
}

export interface ProbeModelsResponse {
  ok: boolean;
  base_url: string;
  latency_ms: number;
  models: string[];
}

export interface SkillItem {
  name: string;
  description: string;
  path: string;
  scope: "workspace" | "global";
  content: string;
}

export interface ExtensionsResponse {
  instructions: {
    filename: string;
    exists: boolean;
    content: string;
  };
  skills: SkillItem[];
  mcp_servers: string[];
  mcp_tools: ToolMetadata[];
}

export interface LearnResponse {
  target: "skill" | "instructions";
  name: string;
  description?: string;
  path: string;
  body: string;
}

export interface WorkspaceRecord {
  path: string;
  name: string;
  last_used_at: string;
  exists: boolean;
  is_git: boolean;
}

export interface WorkspacesResponse {
  active_workspace: string;
  active_name: string;
  workspaces: WorkspaceRecord[];
}

export interface BrowseDirectoryEntry {
  name: string;
  path: string;
  is_git: boolean;
}

export interface BrowseResponse {
  current: string;
  parent: string | null;
  directories: BrowseDirectoryEntry[];
}

export interface TerminalChunk {
  id: string;
  stream: "stdout" | "stderr" | "system";
  text: string;
  timestamp: string;
}

export interface SubagentActivity {
  subagent_id: string;
  role: string;
  status: string;
  prompt?: string;
  summary?: string;
}

export interface CheckpointRecord {
  checkpoint_id: string;
  session_id: string;
  workspace_root: string;
  backend: "git_tree" | "file_backup" | string;
  ref_value: string;
  label: string;
  created_at: string;
  is_active?: boolean;
}

export interface ArenaCandidateDetail {
  label: string;
  session_id: string;
  tier: "reasoning" | "fast";
  extra_instruction: string;
  worktree_branch?: string | null;
  session_status: string;
  error?: string | null;
  total_tokens: number;
  cached_tokens?: number;
  estimated_cost_usd: number;
  summary: string;
  diff: string;
  files: DiffFileEntry[];
  added: number;
  removed: number;
  verify_result?: TerminalExecResult | null;
}

export interface ArenaRunSummary {
  arena_id: string;
  title: string;
  prompt: string;
  workspace_root: string;
  verify_command: string;
  status: "running" | "ready" | "completed" | "failed";
  winner_session_id?: string | null;
  winner_merge_message?: string | null;
  created_at: string;
  updated_at: string;
}

export interface ArenaRunDetail extends ArenaRunSummary {
  candidates: ArenaCandidateDetail[];
}
