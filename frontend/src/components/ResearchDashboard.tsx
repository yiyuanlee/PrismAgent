"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowRight, Check, Loader2, Play, Plus, ShieldCheck } from "lucide-react";
import {
  applyResearchToWorkspace,
  approvePlan,
  getSession,
  getStreamUrl,
  getTraces,
  listSessions,
  startFollowUp,
  startResearch,
} from "@/lib/api";
import type {
  LiveEventItem,
  ResearchSession,
  SessionStatus,
  SessionSummary,
  SubTask,
  TracesResponse,
} from "@/lib/types";
import { ActivityFeed } from "./ActivityFeed";
import { HitlPlanEditor } from "./HitlPlanEditor";
import { ReportViewer } from "./ReportViewer";
import { TracePanel } from "./TracePanel";

const SAMPLE_TOPICS = [
  "Multi-Agent Context Isolation vs Shared Scratchpad in Deep Research Systems",
  "Model Context Protocol (MCP) vs Function Calling for Enterprise Agents",
  "Sandboxing Strategies for Autonomous Coding Agents: Docker vs Firecracker vs E2B",
];

const PIPELINE_STEPS: { key: SessionStatus; label: string }[] = [
  { key: "planning", label: "Plan" },
  { key: "awaiting_approval", label: "HITL" },
  { key: "researching", label: "Sub-Agents" },
  { key: "synthesizing", label: "Synthesize" },
  { key: "verifying", label: "Verify" },
  { key: "completed", label: "Done" },
];

interface ResearchDashboardProps {
  onSwitchToWorkspace?: (sessionId?: string) => void;
  onSwitchToArena?: () => void;
}

export function ResearchDashboard({
  onSwitchToWorkspace,
  onSwitchToArena,
}: ResearchDashboardProps) {
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [activeSession, setActiveSession] = useState<ResearchSession | null>(null);
  const [streamingReport, setStreamingReport] = useState("");
  const [isStreamingReport, setIsStreamingReport] = useState(false);
  const [traces, setTraces] = useState<TracesResponse | null>(null);
  const [events, setEvents] = useState<LiveEventItem[]>([]);
  const [topic, setTopic] = useState("");
  const [requireApproval, setRequireApproval] = useState(true);
  const [activeTab, setActiveTab] = useState<"report" | "stream" | "traces">("report");
  const [loading, setLoading] = useState(false);
  const [approving, setApproving] = useState(false);
  const [followUpLoading, setFollowUpLoading] = useState(false);
  const [applyingToWorkspace, setApplyingToWorkspace] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const eventSourceRef = useRef<EventSource | null>(null);

  const closeStream = useCallback(() => {
    if (eventSourceRef.current) {
      eventSourceRef.current.close();
      eventSourceRef.current = null;
    }
  }, []);

  const refreshSessions = useCallback(async () => {
    try {
      const list = await listSessions(20);
      setSessions(list);
    } catch {
      // Backend might not be running yet
    }
  }, []);

  const syncSessionAndTraces = useCallback(async (sessionId: string) => {
    const [sess, traceData] = await Promise.all([getSession(sessionId), getTraces(sessionId)]);
    setActiveSession(sess);
    setTraces(traceData);
  }, []);

  const connectStream = useCallback(
    (sessionId: string) => {
      closeStream();
      const es = new EventSource(getStreamUrl(sessionId));
      eventSourceRef.current = es;

      const handleEvent = (eventName: string) => (ev: MessageEvent<string>) => {
        let parsed: Record<string, unknown> = {};
        try {
          parsed = JSON.parse(ev.data);
        } catch {
          parsed = { raw: ev.data };
        }
        setEvents((prev) => [
          ...prev,
          {
            id: `${Date.now()}-${Math.random().toString(16).slice(2, 6)}`,
            event: eventName,
            data: parsed,
            receivedAt: new Date().toLocaleTimeString(),
          },
        ]);

        void syncSessionAndTraces(sessionId);
        void refreshSessions();

        if (eventName === "done" || eventName === "error") {
          setIsStreamingReport(false);
          es.close();
          eventSourceRef.current = null;
          if (eventName === "done") {
            setActiveTab("report");
          }
        }
      };

      es.addEventListener("report_chunk", (ev: MessageEvent<string>) => {
        try {
          const parsed = JSON.parse(ev.data) as { delta?: string };
          if (parsed.delta) {
            setIsStreamingReport(true);
            setStreamingReport((prev) => prev + parsed.delta);
            setActiveTab("report");
          }
        } catch {
          // ignore malformed delta
        }
      });

      es.addEventListener("report_reset", () => {
        setStreamingReport("");
        setIsStreamingReport(true);
      });

      const eventTypes = [
        "status",
        "plan_ready",
        "subagent_start",
        "tool_call",
        "tool_result",
        "subagent_done",
        "verification",
        "followup_start",
        "followup_done",
        "done",
        "error",
      ];
      for (const et of eventTypes) {
        es.addEventListener(et, handleEvent(et));
      }

      es.onerror = () => {
        es.close();
        eventSourceRef.current = null;
      };
    },
    [closeStream, refreshSessions, syncSessionAndTraces]
  );

  useEffect(() => {
    void refreshSessions();
    return () => closeStream();
  }, [refreshSessions, closeStream]);

  const handleStart = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!topic.trim()) return;
    setErrorMsg(null);
    setLoading(true);
    setEvents([]);
    setStreamingReport("");
    setIsStreamingReport(false);
    setActiveTab("stream");
    try {
      const res = await startResearch(topic.trim(), requireApproval);
      await syncSessionAndTraces(res.session_id);
      await refreshSessions();
      connectStream(res.session_id);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to start research session.");
    } finally {
      setLoading(false);
    }
  };

  const handleSelectSession = async (sessionId: string) => {
    setErrorMsg(null);
    setEvents([]);
    setStreamingReport("");
    setIsStreamingReport(false);
    closeStream();
    try {
      await syncSessionAndTraces(sessionId);
      const sess = await getSession(sessionId);
      if (!["completed", "failed"].includes(sess.status)) {
        connectStream(sessionId);
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to load research session.");
    }
  };

  const handleApprove = async (subtasks: SubTask[]) => {
    if (!activeSession) return;
    setApproving(true);
    setErrorMsg(null);
    setActiveTab("stream");
    try {
      await approvePlan(activeSession.session_id, subtasks);
      connectStream(activeSession.session_id);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Approval failed");
    } finally {
      setApproving(false);
    }
  };

  const handleFollowUp = async (question: string) => {
    if (!activeSession) return;
    setFollowUpLoading(true);
    setErrorMsg(null);
    setStreamingReport(activeSession.final_report || "");
    setIsStreamingReport(false);
    try {
      await startFollowUp(activeSession.session_id, question);
      await syncSessionAndTraces(activeSession.session_id);
      connectStream(activeSession.session_id);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Follow-up failed");
    } finally {
      setFollowUpLoading(false);
    }
  };

  const handleApplyToWorkspace = async (isolatedWorktree: boolean) => {
    if (!activeSession) return;
    setApplyingToWorkspace(true);
    setErrorMsg(null);
    try {
      const res = await applyResearchToWorkspace(activeSession.session_id, {
        mode: "plan",
        isolated_worktree: isolatedWorktree,
      });
      onSwitchToWorkspace?.(res.session_id);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to bridge report to workspace");
    } finally {
      setApplyingToWorkspace(false);
    }
  };

  return (
    <div className="flex h-screen flex-col overflow-hidden bg-[#0a0a0a] text-[#f5f3ee]">
      {/* Unified Architectural 44px Top Bar */}
      <header className="flex h-11 shrink-0 items-center justify-between gap-4 border-b border-[#1f1e1c] bg-[#0a0a0a] px-4">
        <div className="flex items-center gap-5 min-w-0">
          <div className="flex items-center gap-2.5 shrink-0">
            <span className="grid grid-cols-2 gap-[2px] h-3.5 w-3.5" aria-hidden="true">
              <span className="border border-[#f5f3ee]/85" />
              <span className="border border-[#f5f3ee]/85" />
              <span className="border border-[#f5f3ee]/85" />
              <span className="border border-[#c4a97d]" />
            </span>
            <span className="text-[12px] font-semibold uppercase tracking-[0.26em] text-[#f5f3ee]">
              PRISM
            </span>
          </div>

          <span className="h-3.5 w-[1px] bg-[#242320]" />

          <nav className="flex items-center gap-4 text-[11px] uppercase tracking-[0.12em]">
            {onSwitchToWorkspace && (
              <button
                type="button"
                onClick={() => onSwitchToWorkspace()}
                className="py-3 text-[#7a7670] transition hover:text-[#f5f3ee]"
              >
                Workspace
              </button>
            )}
            <span className="relative py-3 font-medium text-[#f5f3ee]">
              Research
              <span className="absolute bottom-0 left-0 right-0 h-[1px] bg-[#f5f3ee]" />
            </span>
            {onSwitchToArena && (
              <button
                type="button"
                onClick={onSwitchToArena}
                className="py-3 text-[#7a7670] transition hover:text-[#f5f3ee]"
              >
                Arena
              </button>
            )}
          </nav>

          <span className="hidden md:inline font-mono-code text-[11px] text-[#59554f]">
            Orchestrator · Parallel Researchers · Verifier
          </span>
        </div>

        {activeSession && (
          <div className="flex items-center gap-2.5 font-mono-code text-[11px] text-[#7a7670]">
            <span>{activeSession.total_tokens.toLocaleString()} tok</span>
            <span className="text-[#2c2a26]">·</span>
            <span className="text-[#c4a97d]">
              ${activeSession.estimated_cost_usd.toFixed(5)}
            </span>
            <StatusPill status={activeSession.status} />
          </div>
        )}
      </header>

      <div className="flex flex-1 overflow-hidden">
        {/* Left Sidebar: Research Dossiers */}
        <aside className="hidden lg:flex w-60 shrink-0 flex-col border-r border-[#1f1e1c] bg-[#0d0d0c] p-3">
          <button
            type="button"
            onClick={() => {
              closeStream();
              setActiveSession(null);
              setTraces(null);
              setEvents([]);
              setTopic("");
            }}
            className="flex items-center justify-center gap-1.5 rounded-[5px] bg-[#f5f3ee] px-3 py-2 text-xs font-medium tracking-wide text-[#0a0a0a] transition hover:bg-[#e5e1d8]"
          >
            <Plus className="h-3.5 w-3.5 stroke-[2.2]" />
            New Research
          </button>

          <div className="mt-4 px-1 text-[10px] font-medium uppercase tracking-[0.16em] text-[#7a7670]">
            Dossiers · {sessions.length}
          </div>
          <div className="mt-2 flex-1 space-y-0.5 overflow-y-auto pr-0.5">
            {sessions.length === 0 ? (
              <div className="py-10 text-center text-xs text-[#59554f]">No research history</div>
            ) : (
              sessions.map((s) => {
                const active = activeSession?.session_id === s.session_id;
                return (
                  <button
                    key={s.session_id}
                    type="button"
                    onClick={() => handleSelectSession(s.session_id)}
                    className={`relative w-full rounded-[5px] px-2.5 py-2 text-left transition ${
                      active
                        ? "bg-[#171614] text-[#f5f3ee]"
                        : "text-[#9f9a91] hover:bg-[#131211] hover:text-[#e6e2da]"
                    }`}
                  >
                    {active && (
                      <span className="absolute bottom-1.5 left-0 top-1.5 w-[2px] bg-[#c4a97d]" />
                    )}
                    <div className="line-clamp-2 text-xs font-medium">{s.topic}</div>
                    <div className="mt-1.5 flex items-center justify-between font-mono-code text-[10px] text-[#59554f]">
                      <span>{s.session_id}</span>
                      <StatusPill status={s.status} />
                    </div>
                  </button>
                );
              })
            )}
          </div>
        </aside>

        {/* Main Research Canvas */}
        <main className="flex-1 flex flex-col min-w-0 overflow-hidden bg-[#0a0a0a]">
          {/* Topic Input Strip */}
          <div className="border-b border-[#1b1a18] bg-[#0c0c0b] px-6 py-4">
            <form onSubmit={handleStart} className="mx-auto max-w-5xl space-y-2.5">
              <div className="flex flex-col sm:flex-row gap-2">
                <input
                  type="text"
                  value={topic}
                  onChange={(e) => setTopic(e.target.value)}
                  placeholder="Enter a technical or architecture research topic..."
                  className="flex-1 rounded-[6px] border border-[#282623] bg-[#121211] px-3.5 py-2 text-sm text-[#f5f3ee] outline-none placeholder:text-[#59554f] focus:border-[#49443c]"
                />
                <button
                  type="submit"
                  disabled={loading || !topic.trim()}
                  className="inline-flex items-center justify-center gap-1.5 rounded-[6px] bg-[#f5f3ee] px-4 py-2 text-xs font-medium text-[#0a0a0a] transition hover:bg-[#e5e1d8] disabled:bg-[#242320] disabled:text-[#59554f]"
                >
                  {loading ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Play className="h-3.5 w-3.5" />
                  )}
                  Launch Research
                </button>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-3 text-[11px]">
                <label className="inline-flex items-center gap-2 cursor-pointer text-[#858078] hover:text-[#ccc8bf]">
                  <input
                    type="checkbox"
                    checked={requireApproval}
                    onChange={(e) => setRequireApproval(e.target.checked)}
                    className="accent-[#c4a97d]"
                  />
                  <ShieldCheck className="h-3.5 w-3.5 text-[#c4a97d]" />
                  Pause for Human-in-the-Loop plan review before dispatching researchers
                </label>

                <div className="flex flex-wrap gap-1.5">
                  {SAMPLE_TOPICS.map((sample, idx) => (
                    <button
                      key={idx}
                      type="button"
                      onClick={() => setTopic(sample)}
                      className="rounded-[4px] border border-[#242320] bg-[#121211] px-2 py-0.5 font-mono-code text-[10px] text-[#858078] transition hover:border-[#3a3732] hover:text-[#f5f3ee]"
                    >
                      Preset 0{idx + 1}
                    </button>
                  ))}
                </div>
              </div>
            </form>
          </div>

          <div className="flex-1 overflow-y-auto px-6 py-6">
            <div className="mx-auto w-full max-w-5xl space-y-6">
              {errorMsg && (
                <div className="rounded-[5px] border border-[#a61c28]/50 bg-[#1a0d0f] px-4 py-2.5 text-xs text-[#e5a2a8]">
                  {errorMsg}
                </div>
              )}

              {!activeSession ? (
                <div className="mx-auto mt-10 max-w-2xl space-y-7">
                  <div className="space-y-2.5">
                    <div className="font-mono-code text-[10px] uppercase tracking-[0.22em] text-[#c4a97d]">
                      Deep Research Engine · Citation Verified
                    </div>
                    <h1 className="font-editorial text-3xl font-normal tracking-tight text-[#f5f3ee]">
                      What shall we investigate?
                    </h1>
                    <p className="text-sm text-[#858078] leading-relaxed">
                      Decomposes complex engineering questions into orthogonal subtasks, runs
                      context-isolated researchers in parallel, and verifies every inline citation
                      against collected evidence.
                    </p>
                  </div>

                  <div className="divide-y divide-[#1d1c1a] border-y border-[#1d1c1a]">
                    {SAMPLE_TOPICS.map((sample, idx) => (
                      <button
                        key={idx}
                        type="button"
                        onClick={() => setTopic(sample)}
                        className="group flex w-full items-center justify-between py-3.5 text-left text-xs text-[#aba69d] transition hover:text-[#f5f3ee]"
                      >
                        <span>{sample}</span>
                        <ArrowRight className="h-3.5 w-3.5 shrink-0 text-[#47443f] transition group-hover:translate-x-0.5 group-hover:text-[#c4a97d]" />
                      </button>
                    ))}
                  </div>
                </div>
              ) : (
                <>
                  {/* Session Header & Stepper */}
                  <section className="rounded-[6px] border border-[#1f1e1c] bg-[#0e0e0d] p-4 space-y-4">
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div>
                        <div className="font-mono-code text-[10px] uppercase tracking-wider text-[#7a7670]">
                          {activeSession.session_id}
                        </div>
                        <h2 className="mt-0.5 font-editorial text-xl font-normal text-[#f5f3ee]">
                          {activeSession.topic}
                        </h2>
                      </div>
                      <StatusPill status={activeSession.status} />
                    </div>

                    <div className="grid grid-cols-3 sm:grid-cols-6 gap-1.5">
                      {PIPELINE_STEPS.map((step) => {
                        const isCurrent = activeSession.status === step.key;
                        const isDone = activeSession.status === "completed";
                        return (
                          <div
                            key={step.key}
                            className={`rounded-[4px] border px-2 py-1.5 text-center font-mono-code text-[10px] uppercase tracking-wider ${
                              isCurrent
                                ? "border-[#c4a97d] bg-[#1a1712] text-[#f5f3ee]"
                                : isDone
                                ? "border-[#242320] bg-[#121211] text-[#6fae8a]"
                                : "border-[#1b1a18] bg-[#0a0a0a] text-[#59554f]"
                            }`}
                          >
                            {step.label}
                          </div>
                        );
                      })}
                    </div>
                  </section>

                  {/* HITL Plan Approval */}
                  {activeSession.status === "awaiting_approval" && activeSession.plan && (
                    <HitlPlanEditor
                      plan={activeSession.plan}
                      submitting={approving}
                      onApprove={handleApprove}
                    />
                  )}

                  {/* Parallel Sub-Agents Status Grid */}
                  {activeSession.plan && activeSession.status !== "awaiting_approval" && (
                    <section className="space-y-2.5">
                      <div className="font-mono-code text-[10px] uppercase tracking-[0.16em] text-[#7a7670]">
                        Parallel Researchers · {activeSession.plan.subtasks.length}
                      </div>
                      <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5">
                        {activeSession.plan.subtasks.map((st) => (
                          <div
                            key={st.id}
                            className="rounded-[5px] border border-[#1f1e1c] bg-[#0e0e0d] p-3.5 space-y-2"
                          >
                            <div className="flex items-center justify-between">
                              <span className="font-mono-code text-[11px] text-[#c4a97d]">
                                {st.id}
                              </span>
                              <span
                                className={`inline-flex items-center gap-1 font-mono-code text-[10px] uppercase ${
                                  st.status === "completed"
                                    ? "text-[#6fae8a]"
                                    : st.status === "running"
                                    ? "text-[#c4a97d]"
                                    : "text-[#59554f]"
                                }`}
                              >
                                {st.status === "running" && (
                                  <Loader2 className="h-2.5 w-2.5 animate-spin" />
                                )}
                                {st.status === "completed" && <Check className="h-2.5 w-2.5" />}
                                {st.status}
                              </span>
                            </div>
                            <div className="text-xs text-[#e6e2da] line-clamp-2 leading-relaxed">
                              {st.question}
                            </div>
                            <div className="font-mono-code text-[10px] text-[#59554f]">
                              Evidence: {st.evidences.length}
                            </div>
                          </div>
                        ))}
                      </div>
                    </section>
                  )}

                  {/* Minimal Underline View Tabs */}
                  <div className="flex items-center gap-5 border-b border-[#1f1e1c]">
                    <TabButton
                      active={activeTab === "report"}
                      onClick={() => setActiveTab("report")}
                      label="Report & Citations"
                    />
                    <TabButton
                      active={activeTab === "stream"}
                      onClick={() => setActiveTab("stream")}
                      label={`Activity Stream (${events.length})`}
                    />
                    <TabButton
                      active={activeTab === "traces"}
                      onClick={() => setActiveTab("traces")}
                      label={`Traces (${traces?.summary.total_steps ?? 0})`}
                    />
                  </div>

                  {activeTab === "report" && (
                    <ReportViewer
                      topic={activeSession.topic}
                      report={
                        isStreamingReport
                          ? streamingReport
                          : activeSession.final_report || streamingReport
                      }
                      evidences={activeSession.evidences}
                      status={activeSession.status}
                      isStreaming={isStreamingReport}
                      verification={activeSession.verification}
                      followUpLoading={followUpLoading}
                      applyingToWorkspace={applyingToWorkspace}
                      onFollowUp={handleFollowUp}
                      onApplyToWorkspace={handleApplyToWorkspace}
                    />
                  )}

                  {activeTab === "stream" && <ActivityFeed events={events} />}

                  {activeTab === "traces" && <TracePanel traces={traces} />}
                </>
              )}
            </div>
          </div>
        </main>
      </div>
    </div>
  );
}

function StatusPill({ status }: { status: SessionStatus }) {
  const styles: Record<SessionStatus, string> = {
    created: "text-[#7a7670] border-[#262421]",
    planning: "text-[#c4a97d] border-[#3a3328]",
    awaiting_approval: "text-[#c4a97d] border-[#c4a97d]/50",
    researching: "text-[#e6e2da] border-[#32302c]",
    synthesizing: "text-[#c4a97d] border-[#3a3328]",
    verifying: "text-[#c4a97d] border-[#3a3328]",
    completed: "text-[#6fae8a] border-[#27382e]",
    failed: "text-[#d45b66] border-[#a61c28]/50",
  };
  return (
    <span
      className={`rounded-[3px] border bg-[#121211] px-1.5 py-0.5 font-mono-code text-[10px] uppercase tracking-wider ${styles[status]}`}
    >
      {status}
    </span>
  );
}

function TabButton({
  active,
  onClick,
  label,
}: {
  active: boolean;
  onClick: () => void;
  label: string;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`relative pb-2.5 text-[11px] font-medium uppercase tracking-[0.11em] transition ${
        active ? "text-[#f5f3ee]" : "text-[#7a7670] hover:text-[#ccc8bf]"
      }`}
    >
      {label}
      {active && <span className="absolute bottom-0 left-0 right-0 h-[1px] bg-[#f5f3ee]" />}
    </button>
  );
}
