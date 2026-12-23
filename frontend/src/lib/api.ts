import type {
  AgentDiffResponse,
  AgentEventRecord,
  AgentSession,
  AgentSessionSummary,
  ApprovalDecision,
  ApprovalMode,
  HealthInfo,
  ResearchSession,
  SessionMode,
  SessionSummary,
  SubTask,
  ToolMetadata,
  TracesResponse,
  WorkspaceFileContent,
  WorkspaceFilesResponse,
} from "./types";

export const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_BASE_URL?.replace(/\/$/, "") || "http://127.0.0.1:8000";

async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${API_BASE_URL}${path}`, {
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

export async function getMountedTools(): Promise<{
  mcp_servers: string[];
  tools: ToolMetadata[];
}> {
  return apiFetch("/api/tools");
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
}): Promise<{
  session_id: string;
  status: string;
  workspace_root: string;
  mode: SessionMode;
  approval_mode: ApprovalMode;
  stream_url: string;
}> {
  return apiFetch("/api/sessions", {
    method: "POST",
    body: JSON.stringify({
      title: params?.title || "New Session",
      mode: params?.mode || "code",
      approval_mode: params?.approval_mode || null,
    }),
  });
}

export async function listAgentSessions(limit = 30): Promise<AgentSessionSummary[]> {
  const data = await apiFetch<{ sessions: AgentSessionSummary[] }>(
    `/api/sessions?limit=${limit}`
  );
  return data.sessions;
}

export async function getAgentSession(sessionId: string): Promise<AgentSession> {
  return apiFetch<AgentSession>(`/api/sessions/${sessionId}`);
}

export async function patchAgentSession(
  sessionId: string,
  updates: { mode?: SessionMode; approval_mode?: ApprovalMode }
): Promise<AgentSession> {
  return apiFetch<AgentSession>(`/api/sessions/${sessionId}`, {
    method: "PATCH",
    body: JSON.stringify(updates),
  });
}

export async function sendAgentMessage(
  sessionId: string,
  content: string,
  tier: "fast" | "reasoning" = "reasoning"
): Promise<{ session_id: string; status: string }> {
  return apiFetch(`/api/sessions/${sessionId}/messages`, {
    method: "POST",
    body: JSON.stringify({ content, tier }),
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
  return `${API_BASE_URL}/api/sessions/${sessionId}/stream`;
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
  return `${API_BASE_URL}/api/research/${sessionId}/stream`;
}
