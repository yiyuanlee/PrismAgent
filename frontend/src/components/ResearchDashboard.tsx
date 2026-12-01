"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  Activity,
  Bot,
  CheckCircle2,
  Clock,
  ExternalLink,
  FileText,
  Layers,
  Loader2,
  Play,
  PlusCircle,
  ShieldCheck,
  Terminal,
} from "lucide-react";
import {
  approvePlan,
  getSession,
  getStreamUrl,
  getTraces,
  listSessions,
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
import { HitlPlanEditor } from "./HitlPlanEditor";
import { TracePanel } from "./TracePanel";

const SAMPLE_TOPICS = [
  "Multi-Agent Context Isolation vs Shared Scratchpad in Deep Research Systems",
  "Model Context Protocol (MCP) vs Function Calling for Enterprise Agents",
  "Sandboxing Strategies for Autonomous Coding Agents: Docker vs Firecracker vs E2B",
];

const PIPELINE_STEPS: { key: SessionStatus; label: string }[] = [
  { key: "planning", label: "Planner 拆解" },
  { key: "awaiting_approval", label: "HITL 审批" },
  { key: "researching", label: "并行 Sub-Agent" },
  { key: "synthesizing", label: "Synthesizer 综合" },
  { key: "completed", label: "完成" },
];

export function ResearchDashboard() {
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [activeSession, setActiveSession] = useState<ResearchSession | null>(null);
  const [traces, setTraces] = useState<TracesResponse | null>(null);
  const [events, setEvents] = useState<LiveEventItem[]>([]);
  const [topic, setTopic] = useState("");
  const [requireApproval, setRequireApproval] = useState(true);
  const [activeTab, setActiveTab] = useState<"report" | "stream" | "traces">("report");
  const [loading, setLoading] = useState(false);
  const [approving, setApproving] = useState(false);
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
      // Backend might not be running yet; handled gracefully in UI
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
          es.close();
          eventSourceRef.current = null;
          if (eventName === "done") {
            setActiveTab("report");
          }
        }
      };

      const eventTypes = [
        "status",
        "plan_ready",
        "subagent_start",
        "tool_call",
        "tool_result",
        "subagent_done",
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
    setActiveTab("stream");
    try {
      const res = await startResearch(topic.trim(), requireApproval);
      await syncSessionAndTraces(res.session_id);
      await refreshSessions();
      connectStream(res.session_id);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "启动研究任务失败，请检查后端是否已运行。");
    } finally {
      setLoading(false);
    }
  };

  const handleSelectSession = async (sessionId: string) => {
    setErrorMsg(null);
    setEvents([]);
    closeStream();
    try {
      await syncSessionAndTraces(sessionId);
      const sess = await getSession(sessionId);
      if (!["completed", "failed"].includes(sess.status)) {
        connectStream(sessionId);
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "加载会话失败");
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
      setErrorMsg(err instanceof Error ? err.message : "审批恢复失败");
    } finally {
      setApproving(false);
    }
  };

  return (
    <div className="flex min-h-screen bg-[#090b10] text-slate-100">
      {/* Left Sidebar: Session History */}
      <aside className="hidden lg:flex w-72 flex-col border-r border-slate-800/80 bg-[#0d1017] p-4">
        <div className="flex items-center gap-2.5 px-2 pb-4 border-b border-slate-800">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-blue-600/20 text-blue-400">
            <Bot className="h-5 w-5" />
          </div>
          <div>
            <div className="text-sm font-bold tracking-tight">PrismAgent</div>
            <div className="text-[11px] text-slate-400">Deep Research Console</div>
          </div>
        </div>

        <button
          type="button"
          onClick={() => {
            closeStream();
            setActiveSession(null);
            setTraces(null);
            setEvents([]);
            setTopic("");
          }}
          className="mt-4 flex items-center justify-center gap-2 rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs font-medium text-slate-200 hover:bg-slate-800"
        >
          <PlusCircle className="h-4 w-4" />
          新建调研任务
        </button>

        <div className="mt-5 text-[11px] font-semibold uppercase tracking-wider text-slate-500 px-2">
          历史会话 ({sessions.length})
        </div>
        <div className="mt-2 flex-1 space-y-1.5 overflow-y-auto">
          {sessions.length === 0 ? (
            <div className="px-2 py-4 text-xs text-slate-500">暂无历史调研记录</div>
          ) : (
            sessions.map((s) => (
              <button
                key={s.session_id}
                type="button"
                onClick={() => handleSelectSession(s.session_id)}
                className={`w-full rounded-lg p-2.5 text-left transition ${
                  activeSession?.session_id === s.session_id
                    ? "bg-blue-600/15 border border-blue-500/40"
                    : "hover:bg-slate-800/60 border border-transparent"
                }`}
              >
                <div className="line-clamp-2 text-xs font-medium text-slate-200">{s.topic}</div>
                <div className="mt-1.5 flex items-center justify-between text-[10px] text-slate-400">
                  <span className="font-mono">{s.session_id}</span>
                  <StatusPill status={s.status} />
                </div>
              </button>
            ))
          )}
        </div>
      </aside>

      {/* Main Content */}
      <main className="flex-1 flex flex-col min-w-0">
        {/* Top Input Header */}
        <header className="border-b border-slate-800/80 bg-[#0c0f16]/90 px-6 py-4 backdrop-blur">
          <form onSubmit={handleStart} className="mx-auto max-w-5xl space-y-3">
            <div className="flex flex-col sm:flex-row gap-2.5">
              <input
                type="text"
                value={topic}
                onChange={(e) => setTopic(e.target.value)}
                placeholder="输入深度调研主题，例如：Multi-Agent Context Isolation vs Shared Scratchpad..."
                className="flex-1 rounded-xl border border-slate-700 bg-slate-900 px-4 py-2.5 text-sm text-slate-100 outline-none focus:border-blue-500 placeholder:text-slate-500"
              />
              <button
                type="submit"
                disabled={loading || !topic.trim()}
                className="inline-flex items-center justify-center gap-2 rounded-xl bg-blue-600 px-5 py-2.5 text-sm font-medium text-white hover:bg-blue-500 disabled:opacity-50"
              >
                {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />}
                启动多智能体调研
              </button>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3 text-xs">
              <label className="inline-flex items-center gap-2 cursor-pointer text-slate-300">
                <input
                  type="checkbox"
                  checked={requireApproval}
                  onChange={(e) => setRequireApproval(e.target.checked)}
                  className="rounded border-slate-600 bg-slate-800 text-blue-500"
                />
                <ShieldCheck className="h-3.5 w-3.5 text-amber-400" />
                开启 Human-in-the-Loop（Planner 生成计划后暂停等待人工审批）
              </label>

              <div className="flex flex-wrap gap-1.5">
                {SAMPLE_TOPICS.map((sample, idx) => (
                  <button
                    key={idx}
                    type="button"
                    onClick={() => setTopic(sample)}
                    className="rounded-full border border-slate-800 bg-slate-900 px-2.5 py-0.5 text-[11px] text-slate-400 hover:border-slate-600 hover:text-slate-200"
                  >
                    示例 {idx + 1}
                  </button>
                ))}
              </div>
            </div>
          </form>
        </header>

        <div className="mx-auto w-full max-w-5xl flex-1 p-6 space-y-6">
          {errorMsg && (
            <div className="rounded-xl border border-rose-500/40 bg-rose-950/30 px-4 py-3 text-sm text-rose-200">
              {errorMsg}
            </div>
          )}

          {!activeSession ? (
            <div className="rounded-2xl border border-dashed border-slate-800 bg-slate-900/30 p-12 text-center space-y-3">
              <Layers className="mx-auto h-10 w-10 text-blue-500/70" />
              <h2 className="text-lg font-semibold text-slate-200">
                Orchestrator-Worker 多智能体深度调研控制台
              </h2>
              <p className="mx-auto max-w-xl text-sm text-slate-400 leading-relaxed">
                输入任意技术或行业调研主题，系统将自动拆解正交子问题、并行拉起上下文隔离的
                Researcher Sub-Agents 执行搜索与 Artifact 卸载，并综合产出带溯源引用的结构化报告。
              </p>
            </div>
          ) : (
            <>
              {/* Pipeline Stepper & Session Header */}
              <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-4">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <div className="text-xs font-mono text-slate-400">
                      {activeSession.session_id}
                    </div>
                    <h1 className="mt-0.5 text-lg font-semibold text-slate-100">
                      {activeSession.topic}
                    </h1>
                  </div>
                  <div className="flex items-center gap-3 text-xs font-mono text-slate-300">
                    <span>{activeSession.total_tokens.toLocaleString()} tokens</span>
                    <span>${activeSession.estimated_cost_usd.toFixed(5)}</span>
                    <StatusPill status={activeSession.status} />
                  </div>
                </div>

                <div className="grid grid-cols-5 gap-2">
                  {PIPELINE_STEPS.map((step) => {
                    const isCurrent = activeSession.status === step.key;
                    const isDone = activeSession.status === "completed";
                    return (
                      <div
                        key={step.key}
                        className={`rounded-lg border px-2.5 py-2 text-center text-xs font-medium ${
                          isCurrent
                            ? "border-blue-500 bg-blue-600/20 text-blue-200"
                            : isDone
                            ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                            : "border-slate-800 bg-slate-900/60 text-slate-500"
                        }`}
                      >
                        {step.label}
                      </div>
                    );
                  })}
                </div>
              </section>

              {/* HITL Plan Approval Editor */}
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
                  <div className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                    并行 Researcher Sub-Agents ({activeSession.plan.subtasks.length})
                  </div>
                  <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                    {activeSession.plan.subtasks.map((st) => (
                      <div
                        key={st.id}
                        className="rounded-xl border border-slate-800 bg-slate-900/70 p-3.5 space-y-2"
                      >
                        <div className="flex items-center justify-between">
                          <span className="font-mono text-xs text-blue-400">{st.id}</span>
                          <span
                            className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-medium ${
                              st.status === "completed"
                                ? "bg-emerald-500/15 text-emerald-300"
                                : st.status === "running"
                                ? "bg-blue-500/15 text-blue-300"
                                : "bg-slate-800 text-slate-400"
                            }`}
                          >
                            {st.status === "running" && (
                              <Loader2 className="h-2.5 w-2.5 animate-spin" />
                            )}
                            {st.status === "completed" && <CheckCircle2 className="h-2.5 w-2.5" />}
                            {st.status}
                          </span>
                        </div>
                        <div className="text-xs font-medium text-slate-200 line-clamp-2">
                          {st.question}
                        </div>
                        <div className="text-[11px] text-slate-400">
                          收集证据：{st.evidences.length} 条
                        </div>
                      </div>
                    ))}
                  </div>
                </section>
              )}

              {/* View Switcher Tabs */}
              <div className="flex items-center gap-2 border-b border-slate-800 pb-2">
                <TabButton
                  active={activeTab === "report"}
                  onClick={() => setActiveTab("report")}
                  icon={<FileText className="h-4 w-4" />}
                  label="调研报告与引用"
                />
                <TabButton
                  active={activeTab === "stream"}
                  onClick={() => setActiveTab("stream")}
                  icon={<Terminal className="h-4 w-4" />}
                  label={`SSE 实时执行流 (${events.length})`}
                />
                <TabButton
                  active={activeTab === "traces"}
                  onClick={() => setActiveTab("traces")}
                  icon={<Activity className="h-4 w-4" />}
                  label={`Trace 可观测性 (${traces?.summary.total_steps ?? 0})`}
                />
              </div>

              {/* Tab Content */}
              {activeTab === "report" && (
                <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
                  <div className="lg:col-span-2 rounded-xl border border-slate-800 bg-slate-900/60 p-6">
                    {activeSession.final_report ? (
                      <article className="markdown-body">
                        <ReactMarkdown remarkPlugins={[remarkGfm]}>
                          {activeSession.final_report}
                        </ReactMarkdown>
                      </article>
                    ) : (
                      <div className="py-10 text-center text-sm text-slate-400">
                        报告尚未生成（当前状态：{activeSession.status}）
                      </div>
                    )}
                  </div>

                  <div className="space-y-3">
                    <div className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                      溯源证据库 ({activeSession.evidences.length})
                    </div>
                    {activeSession.evidences.length === 0 ? (
                      <div className="rounded-xl border border-slate-800 bg-slate-900/40 p-4 text-xs text-slate-500">
                        等待 Sub-Agent 收集证据...
                      </div>
                    ) : (
                      activeSession.evidences.map((ev) => (
                        <div
                          key={ev.id}
                          className="rounded-xl border border-slate-800 bg-slate-900/70 p-3.5 space-y-1.5"
                        >
                          <div className="flex items-start justify-between gap-2">
                            <span className="rounded bg-blue-600/20 px-1.5 py-0.5 font-mono text-[11px] text-blue-300">
                              [{ev.id}]
                            </span>
                            {ev.url && (
                              <a
                                href={ev.url}
                                target="_blank"
                                rel="noreferrer"
                                className="inline-flex items-center gap-1 text-[11px] text-blue-400 hover:underline"
                              >
                                来源 <ExternalLink className="h-3 w-3" />
                              </a>
                            )}
                          </div>
                          <div className="text-xs font-semibold text-slate-200">{ev.title}</div>
                          <p className="text-[11px] text-slate-400 leading-relaxed">{ev.snippet}</p>
                        </div>
                      ))
                    )}
                  </div>
                </div>
              )}

              {activeTab === "stream" && (
                <div className="rounded-xl border border-slate-800 bg-[#0b0e14] p-4 font-mono text-xs space-y-2 max-h-[460px] overflow-y-auto">
                  {events.length === 0 ? (
                    <div className="py-8 text-center text-slate-500">
                      暂无实时 SSE 事件（可新建任务或在 HITL 审批后查看实时流）
                    </div>
                  ) : (
                    events.map((ev) => (
                      <div
                        key={ev.id}
                        className="flex items-start gap-3 rounded-lg border border-slate-800/70 bg-slate-900/50 px-3 py-2"
                      >
                        <span className="inline-flex items-center gap-1 text-slate-500 shrink-0">
                          <Clock className="h-3 w-3" />
                          {ev.receivedAt}
                        </span>
                        <span className="rounded bg-blue-500/15 px-1.5 py-0.5 text-blue-300 shrink-0">
                          {ev.event}
                        </span>
                        <span className="text-slate-300 break-all">
                          {JSON.stringify(ev.data)}
                        </span>
                      </div>
                    ))
                  )}
                </div>
              )}

              {activeTab === "traces" && <TracePanel traces={traces} />}
            </>
          )}
        </div>
      </main>
    </div>
  );
}

function StatusPill({ status }: { status: SessionStatus }) {
  const styles: Record<SessionStatus, string> = {
    created: "bg-slate-700 text-slate-200",
    planning: "bg-blue-500/20 text-blue-300",
    awaiting_approval: "bg-amber-500/20 text-amber-300",
    researching: "bg-indigo-500/20 text-indigo-300",
    synthesizing: "bg-purple-500/20 text-purple-300",
    completed: "bg-emerald-500/20 text-emerald-300",
    failed: "bg-rose-500/20 text-rose-300",
  };
  return (
    <span className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${styles[status]}`}>
      {status}
    </span>
  );
}

function TabButton({
  active,
  onClick,
  icon,
  label,
}: {
  active: boolean;
  onClick: () => void;
  icon: React.ReactNode;
  label: string;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition ${
        active
          ? "bg-slate-800 text-white"
          : "text-slate-400 hover:bg-slate-900 hover:text-slate-200"
      }`}
    >
      {icon}
      {label}
    </button>
  );
}
