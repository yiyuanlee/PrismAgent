import type {
  AgentDiffResponse,
  AgentEventRecord,
  AgentSession,
  AgentSessionSummary,
  ApprovalDecision,
  ApprovalMode,
  ApprovalRule,
  ArenaRunDetail,
  ArenaRunSummary,
  BrowseResponse,
  CheckpointRecord,
  DiffFileEntry,
  ExtensionsResponse,
  HealthInfo,
  ImageAttachment,
  LearnResponse,
  PlanStep,
  ProbeModelsResponse,
  ResearchSession,
  RuleEffect,
  RuleScope,
  RuntimeSettings,
  SessionMode,
  SessionSummary,
  SubTask,
  TerminalExecResult,
  ToolMetadata,
  TracesResponse,
  WorkspaceFileContent,
  WorkspaceFilesResponse,
  WorkspacesResponse,
} from "./types";

export function getApiBaseUrl(): string {
  if (process.env.NEXT_PUBLIC_API_BASE_URL) {
    return process.env.NEXT_PUBLIC_API_BASE_URL.replace(/\/$/, "");
  }
  if (typeof window !== "undefined" && window.location.port !== "3000") {
    return window.location.origin;
  }
  return "http://127.0.0.1:8000";
}

export const API_BASE_URL = "http://127.0.0.1:8000";

async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${getApiBaseUrl()}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers || {}),
    },
  });
  if (!resp.ok) {
    const detail = await resp.text();
    throw new Error(`API ${resp.status}: ${detail}`);
  }
  return (await resp.json()) as T;
}

// =====================================================================
// System & Workspace Explorer APIs
// =====================================================================

export async function getHealth(): Promise<HealthInfo> {
  return apiFetch<HealthInfo>("/health");
}

export async function getRuntimeSettings(): Promise<RuntimeSettings> {
  return apiFetch<RuntimeSettings>("/api/settings");
}

export async function updateRuntimeSettings(payload: {
  llm_provider?: "openai_compatible" | "mock";
  api_key?: string;
  base_url?: string;
  fast_model?: string;
  reasoning_model?: string;
  approval_mode?: ApprovalMode;
  persist_env?: boolean;
}): Promise<RuntimeSettings> {
  return apiFetch<RuntimeSettings>("/api/settings", {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function probeProviderModels(payload?: {
  base_url?: string;
  api_key?: string;
}): Promise<ProbeModelsResponse> {
  return apiFetch<ProbeModelsResponse>("/api/settings/models", {
    method: "POST",
    body: JSON.stringify(payload || {}),
  });
}

export async function getMountedTools(): Promise<{
  mcp_servers: string[];
  tools: ToolMetadata[];
}> {
  return apiFetch("/api/tools");
}

export async function listWorkspaces(): Promise<WorkspacesResponse> {
  return apiFetch<WorkspacesResponse>("/api/workspaces");
}

export async function switchWorkspace(
  path: string
): Promise<{ ok: boolean; workspace_root: string; workspace_name: string; is_git: boolean }> {
  return apiFetch("/api/workspaces/switch", {
    method: "POST",
    body: JSON.stringify({ path }),
  });
}

export async function browseDirectories(path?: string): Promise<BrowseResponse> {
  const qs = path ? `?path=${encodeURIComponent(path)}` : "";
  return apiFetch<BrowseResponse>(`/api/workspaces/browse${qs}`);
}

export async function listWorkspaceFiles(
  path = ".",
  maxEntries = 300
): Promise<WorkspaceFilesResponse> {
  const params = new URLSearchParams({ path, max_entries: String(maxEntries) });
  return apiFetch<WorkspaceFilesResponse>(`/api/workspace/files?${params.toString()}`);
}

export async function readWorkspaceFile(path: string): Promise<WorkspaceFileContent> {
  const params = new URLSearchParams({ path });
  return apiFetch<WorkspaceFileContent>(`/api/workspace/file?${params.toString()}`);
}

// =====================================================================
// v2 Agent Workspace Session APIs (/api/sessions/*)
// =====================================================================

export async function createAgentSession(params?: {
  title?: string;
  mode?: SessionMode;
  approval_mode?: ApprovalMode;
  isolated_worktree?: boolean;
}): Promise<{
  session_id: string;
  status: string;
  workspace_root: string;
  mode: SessionMode;
  approval_mode: ApprovalMode;
  worktree_branch?: string | null;
  worktree_path?: string | null;
  stream_url: string;
}> {
  return apiFetch("/api/sessions", {
    method: "POST",
    body: JSON.stringify({
      title: params?.title || "New Session",
      mode: params?.mode || "code",
      approval_mode: params?.approval_mode || null,
      isolated_worktree: Boolean(params?.isolated_worktree),
    }),
  });
}

export async function mergeSessionWorktree(
  sessionId: string,
  commitMessage?: string
): Promise<{ session_id: string; merged: string; branch: string; commit_sha?: string; message: string }> {
  return apiFetch(`/api/sessions/${sessionId}/worktree/merge`, {
    method: "POST",
    body: JSON.stringify({ commit_message: commitMessage ?? null }),
  });
}

export async function deleteSessionWorktree(
  sessionId: string
): Promise<{ session_id: string; message: string }> {
  return apiFetch(`/api/sessions/${sessionId}/worktree`, {
    method: "DELETE",
  });
}

export async function learnFromSession(
  sessionId: string,
  target: "skill" | "instructions" = "skill",
  name?: string
): Promise<LearnResponse> {
  return apiFetch<LearnResponse>(`/api/sessions/${sessionId}/learn`, {
    method: "POST",
    body: JSON.stringify({ target, name: name ?? null }),
  });
}

// =====================================================================
// v0.4 Extensions APIs (PRISM.md, Skills, Live MCP Hot-Mount)
// =====================================================================

export async function getExtensions(): Promise<ExtensionsResponse> {
  return apiFetch<ExtensionsResponse>("/api/extensions");
}

export async function saveInstructions(
  content: string
): Promise<{ ok: boolean; filename: string; size_bytes: number }> {
  return apiFetch("/api/extensions/instructions", {
    method: "PUT",
    body: JSON.stringify({ content }),
  });
}

export async function saveWorkspaceSkill(payload: {
  name: string;
  description: string;
  body: string;
}): Promise<{ ok: boolean; name: string; description: string; path: string }> {
  return apiFetch("/api/extensions/skills", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function deleteWorkspaceSkill(
  name: string
): Promise<{ ok: boolean; deleted: string }> {
  return apiFetch(`/api/extensions/skills/${encodeURIComponent(name)}`, {
    method: "DELETE",
  });
}

export async function connectMcpServer(payload: {
  name: string;
  command: string;
  args: string[];
  env?: Record<string, string>;
}): Promise<{ ok: boolean; server: string; mounted_tools: string[]; connected_servers: string[] }> {
  return apiFetch("/api/extensions/mcp", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function applyResearchToWorkspace(
  researchSessionId: string,
  params?: { instruction?: string; mode?: SessionMode; isolated_worktree?: boolean }
): Promise<{
  session_id: string;
  source_research_id: string;
  mode: SessionMode;
  worktree_branch?: string | null;
  status: string;
}> {
  return apiFetch(`/api/research/${researchSessionId}/apply-to-workspace`, {
    method: "POST",
    body: JSON.stringify({
      instruction: params?.instruction || "",
      mode: params?.mode || "plan",
      isolated_worktree: Boolean(params?.isolated_worktree),
    }),
  });
}

export async function listAgentSessions(
  limit = 30,
  workspaceRoot?: string
): Promise<AgentSessionSummary[]> {
  const params = new URLSearchParams({ limit: String(limit) });
  if (workspaceRoot) {
    params.set("workspace_root", workspaceRoot);
  }
  const data = await apiFetch<{ sessions: AgentSessionSummary[] }>(
    `/api/sessions?${params.toString()}`
  );
  return data.sessions;
}

export async function getAgentSession(sessionId: string): Promise<AgentSession> {
  return apiFetch<AgentSession>(`/api/sessions/${sessionId}`);
}

export async function patchAgentSession(
  sessionId: string,
  updates: { mode?: SessionMode; approval_mode?: ApprovalMode; title?: string }
): Promise<AgentSession> {
  return apiFetch<AgentSession>(`/api/sessions/${sessionId}`, {
    method: "PATCH",
    body: JSON.stringify(updates),
  });
}

export async function deleteAgentSession(
  sessionId: string
): Promise<{ ok: boolean; deleted: string }> {
  return apiFetch(`/api/sessions/${sessionId}`, { method: "DELETE" });
}

export async function sendAgentMessage(
  sessionId: string,
  content: string,
  tier: "fast" | "reasoning" = "reasoning",
  images: ImageAttachment[] = []
): Promise<{ session_id: string; status: string }> {
  return apiFetch(`/api/sessions/${sessionId}/messages`, {
    method: "POST",
    body: JSON.stringify({ content, tier, images }),
  });
}

export async function resolveToolApproval(
  sessionId: string,
  callId: string,
  decision: ApprovalDecision,
  reason = ""
): Promise<{ session_id: string; call_id: string; decision: ApprovalDecision }> {
  return apiFetch(`/api/sessions/${sessionId}/approvals/${callId}`, {
    method: "POST",
    body: JSON.stringify({ decision, reason }),
  });
}

export async function cancelAgentSession(
  sessionId: string
): Promise<{ session_id: string; cancelled: boolean }> {
  return apiFetch(`/api/sessions/${sessionId}/cancel`, { method: "POST" });
}

export async function compactAgentSession(
  sessionId: string
): Promise<{ session_id: string; compaction: Record<string, unknown> }> {
  return apiFetch(`/api/sessions/${sessionId}/compact`, { method: "POST" });
}

export async function getAgentDiff(sessionId: string): Promise<AgentDiffResponse> {
  return apiFetch<AgentDiffResponse>(`/api/sessions/${sessionId}/diff`);
}

export async function undoAgentSession(
  sessionId: string,
  checkpointId?: string
): Promise<{ session_id: string; message: string }> {
  return apiFetch(`/api/sessions/${sessionId}/undo`, {
    method: "POST",
    body: JSON.stringify({ checkpoint_id: checkpointId ?? null }),
  });
}

export async function undoAgentFile(
  sessionId: string,
  path: string,
  checkpointId?: string
): Promise<{ session_id: string; path: string; message: string }> {
  return apiFetch(`/api/sessions/${sessionId}/undo-file`, {
    method: "POST",
    body: JSON.stringify({ path, checkpoint_id: checkpointId ?? null }),
  });
}

export async function commitAgentWorkspace(
  sessionId: string,
  message: string,
  paths?: string[]
): Promise<{ session_id: string; commit_sha: string; message: string; output: string }> {
  return apiFetch(`/api/sessions/${sessionId}/commit`, {
    method: "POST",
    body: JSON.stringify({ message, paths: paths ?? null }),
  });
}

export async function generateCommitMessage(
  sessionId: string
): Promise<{ session_id: string; message: string }> {
  return apiFetch(`/api/sessions/${sessionId}/commit-message`, { method: "POST" });
}

export async function createPullRequest(
  sessionId: string,
  payload: { title: string; body?: string; base?: string }
): Promise<{ session_id: string; branch: string; title: string; url: string }> {
  return apiFetch(`/api/sessions/${sessionId}/pr`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function listSessionCheckpoints(
  sessionId: string
): Promise<CheckpointRecord[]> {
  const data = await apiFetch<{ checkpoints: CheckpointRecord[] }>(
    `/api/sessions/${sessionId}/checkpoints`
  );
  return data.checkpoints;
}

export async function forkAgentSession(
  sessionId: string,
  payload?: {
    up_to_message_index?: number;
    title?: string;
    isolated_worktree?: boolean;
  }
): Promise<AgentSession & { stream_url: string }> {
  return apiFetch(`/api/sessions/${sessionId}/fork`, {
    method: "POST",
    body: JSON.stringify({
      up_to_message_index: payload?.up_to_message_index ?? null,
      title: payload?.title ?? null,
      isolated_worktree: Boolean(payload?.isolated_worktree),
    }),
  });
}

export async function editResendMessage(
  sessionId: string,
  payload: { message_index: number; content: string; tier?: "fast" | "reasoning" }
): Promise<{ session_id: string; status: string; rewound_to: number; stream_url: string }> {
  return apiFetch(`/api/sessions/${sessionId}/edit-resend`, {
    method: "POST",
    body: JSON.stringify({
      message_index: payload.message_index,
      content: payload.content,
      tier: payload.tier || "reasoning",
    }),
  });
}

export async function updateSessionPlan(
  sessionId: string,
  steps: PlanStep[]
): Promise<AgentSession> {
  return apiFetch<AgentSession>(`/api/sessions/${sessionId}/plan`, {
    method: "PUT",
    body: JSON.stringify({ steps }),
  });
}

export async function execTerminalCommand(payload: {
  command: string;
  cwd?: string;
  session_id?: string | null;
}): Promise<TerminalExecResult> {
  return apiFetch<TerminalExecResult>("/api/terminal/exec", {
    method: "POST",
    body: JSON.stringify({
      command: payload.command,
      cwd: payload.cwd || ".",
      session_id: payload.session_id ?? null,
    }),
  });
}

export async function listSecurityRules(): Promise<ApprovalRule[]> {
  const data = await apiFetch<{ rules: ApprovalRule[] }>("/api/security/rules");
  return data.rules;
}

export async function createSecurityRule(payload: {
  pattern: string;
  effect: RuleEffect;
  scope: RuleScope;
}): Promise<ApprovalRule> {
  return apiFetch<ApprovalRule>("/api/security/rules", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function deleteSecurityRule(
  ruleId: string
): Promise<{ ok: boolean; deleted: string }> {
  return apiFetch(`/api/security/rules/${encodeURIComponent(ruleId)}`, {
    method: "DELETE",
  });
}

// =====================================================================
// v0.8 Best-of-N Parallel Worktree Arena APIs (/api/arena/*)
// =====================================================================

export async function listArenaRuns(limit = 20): Promise<ArenaRunSummary[]> {
  const data = await apiFetch<{ arenas: ArenaRunSummary[] }>(`/api/arena?limit=${limit}`);
  return data.arenas;
}

export async function startArenaRun(payload: {
  prompt: string;
  title?: string;
  verify_command?: string;
  candidates?: Array<{
    label: string;
    tier: "reasoning" | "fast";
    extra_instruction?: string;
  }>;
}): Promise<ArenaRunDetail> {
  return apiFetch<ArenaRunDetail>("/api/arena", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function getArenaDetail(arenaId: string): Promise<ArenaRunDetail> {
  return apiFetch<ArenaRunDetail>(`/api/arena/${encodeURIComponent(arenaId)}`);
}

export async function verifyArenaRun(
  arenaId: string,
  command?: string
): Promise<ArenaRunDetail> {
  return apiFetch<ArenaRunDetail>(`/api/arena/${encodeURIComponent(arenaId)}/verify`, {
    method: "POST",
    body: JSON.stringify({ command: command ?? null }),
  });
}

export async function pickArenaWinner(
  arenaId: string,
  payload: {
    winner_session_id: string;
    commit_message?: string;
    cleanup_losers?: boolean;
  }
): Promise<{
  arena_id: string;
  winner_session_id: string;
  merge: Record<string, string>;
  cleaned_losers: string[];
}> {
  return apiFetch(`/api/arena/${encodeURIComponent(arenaId)}/pick`, {
    method: "POST",
    body: JSON.stringify({
      winner_session_id: payload.winner_session_id,
      commit_message: payload.commit_message ?? null,
      cleanup_losers: payload.cleanup_losers ?? true,
    }),
  });
}

export async function deleteArenaRun(
  arenaId: string
): Promise<{ ok: boolean; deleted: string }> {
  return apiFetch(`/api/arena/${encodeURIComponent(arenaId)}`, { method: "DELETE" });
}

export async function getAgentEvents(
  sessionId: string,
  after = 0
): Promise<AgentEventRecord[]> {
  const data = await apiFetch<{ events: AgentEventRecord[] }>(
    `/api/sessions/${sessionId}/events?after=${after}`
  );
  return data.events;
}

export async function getAgentTraces(sessionId: string): Promise<TracesResponse> {
  return apiFetch<TracesResponse>(`/api/sessions/${sessionId}/traces`);
}

export function getAgentStreamUrl(sessionId: string): string {
  return `${getApiBaseUrl()}/api/sessions/${sessionId}/stream`;
}

// =====================================================================
// v1 Deep Research APIs (/api/research/* — Preserved)
// =====================================================================

export async function startResearch(
  topic: string,
  requireApproval: boolean
): Promise<{ session_id: string; status: string; stream_url: string }> {
  return apiFetch("/api/research", {
    method: "POST",
    body: JSON.stringify({ topic, require_approval: requireApproval }),
  });
}

export async function listSessions(limit = 20): Promise<SessionSummary[]> {
  const data = await apiFetch<{ sessions: SessionSummary[] }>(`/api/research?limit=${limit}`);
  return data.sessions;
}

export async function getSession(sessionId: string): Promise<ResearchSession> {
  return apiFetch<ResearchSession>(`/api/research/${sessionId}`);
}

export async function approvePlan(
  sessionId: string,
  subtasks?: SubTask[]
): Promise<{ session_id: string; status: string }> {
  return apiFetch(`/api/research/${sessionId}/approve`, {
    method: "POST",
    body: JSON.stringify({ subtasks: subtasks ?? null }),
  });
}

export async function startFollowUp(
  sessionId: string,
  question: string
): Promise<{ session_id: string; status: string; stream_url: string }> {
  return apiFetch(`/api/research/${sessionId}/followup`, {
    method: "POST",
    body: JSON.stringify({ question }),
  });
}

export async function getTraces(sessionId: string): Promise<TracesResponse> {
  return apiFetch<TracesResponse>(`/api/research/${sessionId}/traces`);
}

export function getStreamUrl(sessionId: string): string {
  return `${getApiBaseUrl()}/api/research/${sessionId}/stream`;
}
