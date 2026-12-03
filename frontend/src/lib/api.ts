import type { ResearchSession, SessionSummary, SubTask, TracesResponse } from "./types";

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
