"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  ArrowRight,
  ArrowUp,
  Check,
  ChevronDown,
  ChevronRight,
  Loader2,
  Minimize2,
  RotateCcw,
  Square,
  X,
} from "lucide-react";
import {
  cancelAgentSession,
  compactAgentSession,
  createAgentSession,
  getAgentDiff,
  getAgentEvents,
  getAgentSession,
  getAgentStreamUrl,
  getAgentTraces,
  getHealth,
  getMountedTools,
  listAgentSessions,
  listWorkspaceFiles,
  patchAgentSession,
  readWorkspaceFile,
  resolveToolApproval,
  sendAgentMessage,
  undoAgentSession,
} from "@/lib/api";
import type {
  AgentSession,
  AgentSessionSummary,
  ApprovalDecision,
  ApprovalMode,
  HealthInfo,
  PendingApproval,
  PlanStep,
  SessionMode,
  SubagentActivity,
  TerminalChunk,
  ToolMetadata,
  TracesResponse,
  WorkspaceEntry,
  WorkspaceFileContent,
} from "@/lib/types";
import { ApprovalBanner } from "./ApprovalBanner";
import { InspectorPane, type InspectorTab } from "./InspectorPane";
import { WorkspaceSidebar } from "./WorkspaceSidebar";

interface ToolTimelineCard {
  kind: "tool";
  id: string;
  call_id: string;
  tool: string;
  risk_level: string;
  arguments: Record<string, unknown>;
  status: "running" | "ok" | "error";
  latency_ms?: number;
  output_preview?: string;
  diff?: string | null;
}

interface ChatTimelineItem {
  kind: "user" | "assistant" | "system";
  id: string;
  content: string;
  reasoning?: string;
}

type StreamTimelineEntry = ChatTimelineItem | ToolTimelineCard;

const QUICK_PROMPTS = [
  "检查当前仓库的目录结构，总结核心模块与运行方式",
  "运行 pytest 测试套件，若有失败用例请定位并修复",
  "审查安全策略与沙箱实现，列出可加固的边界条件",
];

const MARKDOWN_COMPONENTS = {
  table: ({ children, ...props }: React.TableHTMLAttributes<HTMLTableElement>) => (
    <div className="markdown-table-wrap">
      <table {...props}>{children}</table>
    </div>
  ),
};

interface AgentWorkspaceConsoleProps {
  onSwitchToResearch?: () => void;
}

export function AgentWorkspaceConsole({ onSwitchToResearch }: AgentWorkspaceConsoleProps) {
  const [health, setHealth] = useState<HealthInfo | null>(null);
  const [tools, setTools] = useState<ToolMetadata[]>([]);
  const [mcpServers, setMcpServers] = useState<string[]>([]);
  const [workspaceName, setWorkspaceName] = useState("Workspace");
  const [files, setFiles] = useState<WorkspaceEntry[]>([]);
  const [selectedFilePath, setSelectedFilePath] = useState<string | null>(null);
  const [filePreview, setFilePreview] = useState<WorkspaceFileContent | null>(null);
  const [filePreviewLoading, setFilePreviewLoading] = useState(false);

  const [sessions, setSessions] = useState<AgentSessionSummary[]>([]);
  const [activeSession, setActiveSession] = useState<AgentSession | null>(null);
  const [timeline, setTimeline] = useState<StreamTimelineEntry[]>([]);
  const [streamingText, setStreamingText] = useState("");
  const [streamingReasoning, setStreamingReasoning] = useState("");
  const [pendingApprovals, setPendingApprovals] = useState<PendingApproval[]>([]);
  const [planSteps, setPlanSteps] = useState<PlanStep[]>([]);
  const [subagents, setSubagents] = useState<SubagentActivity[]>([]);
  const [terminalLogs, setTerminalLogs] = useState<TerminalChunk[]>([]);
  const [diffText, setDiffText] = useState("");
  const [diffLoading, setDiffLoading] = useState(false);
  const [traces, setTraces] = useState<TracesResponse | null>(null);
  const [inspectorTab, setInspectorTab] = useState<InspectorTab>("plan");

  const [prompt, setPrompt] = useState("");
  const [modelTier, setModelTier] = useState<"reasoning" | "fast">("reasoning");
  const [sending, setSending] = useState(false);
  const [approving, setApproving] = useState(false);
  const [undoing, setUndoing] = useState(false);
  const [compacting, setCompacting] = useState(false);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);

  const esRef = useRef<EventSource | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);
  const streamTextRef = useRef("");
  const streamThinkRef = useRef("");

  const closeStream = useCallback(() => {
    if (esRef.current) {
      esRef.current.close();
      esRef.current = null;
    }
  }, []);

  const refreshFiles = useCallback(async () => {
    try {
      const res = await listWorkspaceFiles(".", 300);
      setWorkspaceName(res.workspace_name);
      setFiles(res.entries);
    } catch {
      // ignore if backend unavailable
    }
  }, []);

  const refreshSessions = useCallback(async () => {
    try {
      const list = await listAgentSessions(30);
      setSessions(list);
    } catch {
      // ignore
    }
  }, []);

  const refreshDiff = useCallback(async (sessionId: string) => {
    setDiffLoading(true);
    try {
      const res = await getAgentDiff(sessionId);
      setDiffText(res.diff || "");
    } catch {
      setDiffText("");
    } finally {
      setDiffLoading(false);
    }
  }, []);

  const syncSession = useCallback(async (sessionId: string) => {
    try {
      const [sess, traceData] = await Promise.all([
        getAgentSession(sessionId),
        getAgentTraces(sessionId),
      ]);
      setActiveSession(sess);
      setPlanSteps(sess.plan_steps || []);
      setPendingApprovals(sess.pending_approvals || []);
      setTraces(traceData);
    } catch {
      // ignore transient sync error
    }
  }, []);

  const flushStreamingToTimeline = useCallback(() => {
    const text = streamTextRef.current.trim();
    const think = streamThinkRef.current.trim();
    if (!text && !think) return;
    streamTextRef.current = "";
    streamThinkRef.current = "";
    setStreamingText("");
    setStreamingReasoning("");
    setTimeline((prev) => [
      ...prev,
      {
        kind: "assistant",
        id: `asst-${Date.now()}-${Math.random().toString(16).slice(2, 6)}`,
        content: text,
        reasoning: think || undefined,
      },
    ]);
  }, []);

  const connectStream = useCallback(
    (sessionId: string) => {
      closeStream();
      const es = new EventSource(getAgentStreamUrl(sessionId));
      esRef.current = es;

      const parse = (ev: MessageEvent<string>): Record<string, unknown> => {
        try {
          return JSON.parse(ev.data) as Record<string, unknown>;
        } catch {
          return {};
        }
      };

      es.addEventListener("turn_start", (ev: MessageEvent<string>) => {
        const data = parse(ev);
        streamTextRef.current = "";
        streamThinkRef.current = "";
        setStreamingText("");
        setStreamingReasoning("");
        setTerminalLogs((prev) => [
          ...prev,
          {
            id: `sys-${Date.now()}`,
            stream: "system",
            text: `— Turn started (${String(data.checkpoint_id || "no-ckpt")})`,
            timestamp: new Date().toLocaleTimeString(),
          },
        ]);
        void syncSession(sessionId);
      });

      es.addEventListener("reasoning_delta", (ev: MessageEvent<string>) => {
        const d = String(parse(ev).delta || "");
        if (d) {
          streamThinkRef.current += d;
          setStreamingReasoning(streamThinkRef.current);
        }
      });

      es.addEventListener("text_delta", (ev: MessageEvent<string>) => {
        const d = String(parse(ev).delta || "");
        if (d) {
          streamTextRef.current += d;
          setStreamingText(streamTextRef.current);
        }
      });

      es.addEventListener("tool_call", (ev: MessageEvent<string>) => {
        flushStreamingToTimeline();
        const data = parse(ev);
        const callId = String(data.call_id || `tc-${Date.now()}`);
        const card: ToolTimelineCard = {
          kind: "tool",
          id: `tool-${callId}`,
          call_id: callId,
          tool: String(data.tool || "tool"),
          risk_level: String(data.risk_level || "read"),
          arguments: (data.arguments as Record<string, unknown>) || {},
          status: "running",
        };
        setTimeline((prev) => [...prev, card]);
      });

      es.addEventListener("tool_output_delta", (ev: MessageEvent<string>) => {
        const data = parse(ev);
        const chunk = String(data.chunk || "");
        if (!chunk) return;
        const stream = data.stream === "stderr" ? "stderr" : "stdout";
        setTerminalLogs((prev) => [
          ...prev.slice(-300),
          {
            id: `term-${Date.now()}-${Math.random().toString(16).slice(2, 6)}`,
            stream,
            text: chunk,
            timestamp: new Date().toLocaleTimeString(),
          },
        ]);
      });

      es.addEventListener("tool_result", (ev: MessageEvent<string>) => {
        const data = parse(ev);
        const callId = String(data.call_id || "");
        const ok = Boolean(data.ok);
        const diff = data.diff ? String(data.diff) : null;
        setTimeline((prev) =>
          prev.map((item) =>
            item.kind === "tool" && item.call_id === callId
              ? {
                  ...item,
                  status: ok ? "ok" : "error",
                  latency_ms: Number(data.latency_ms || 0),
                  output_preview: String(data.output_preview || ""),
                  diff,
                }
              : item
          )
        );
        if (diff) {
          void refreshDiff(sessionId);
          void refreshFiles();
        }
      });

      es.addEventListener("approval_required", (ev: MessageEvent<string>) => {
        flushStreamingToTimeline();
        const data = parse(ev) as unknown as PendingApproval;
        setPendingApprovals((prev) => [
          ...prev.filter((p) => p.call_id !== data.call_id),
          data,
        ]);
        if (data.preview_diff) {
          setDiffText(data.preview_diff);
          setInspectorTab("diff");
        }
        void syncSession(sessionId);
      });

      es.addEventListener("approval_resolved", (ev: MessageEvent<string>) => {
        const data = parse(ev);
        const callId = String(data.call_id || "");
        setPendingApprovals((prev) => prev.filter((p) => p.call_id !== callId));
        void syncSession(sessionId);
      });

      es.addEventListener("plan_updated", (ev: MessageEvent<string>) => {
        const steps = (parse(ev).steps as PlanStep[]) || [];
        setPlanSteps(steps);
      });

      es.addEventListener("subagent_event", (ev: MessageEvent<string>) => {
        const data = parse(ev) as unknown as SubagentActivity;
        setSubagents((prev) => {
          const exists = prev.some((s) => s.subagent_id === data.subagent_id);
          if (exists) {
            return prev.map((s) =>
              s.subagent_id === data.subagent_id ? { ...s, ...data } : s
            );
          }
          return [...prev, data];
        });
      });

      es.addEventListener("context_compacted", (ev: MessageEvent<string>) => {
        const d = parse(ev);
        setTimeline((prev) => [
          ...prev,
          {
            kind: "system",
            id: `cmp-${Date.now()}`,
            content: `Context compacted (${String(d.level || "L1")}: ${String(
              d.before_tokens || 0
            )} → ${String(d.after_tokens || 0)} tokens)`,
          },
        ]);
      });

      es.addEventListener("turn_done", () => {
        flushStreamingToTimeline();
        void syncSession(sessionId);
        void refreshDiff(sessionId);
        void refreshSessions();
      });

      es.addEventListener("turn_cancelled", () => {
        flushStreamingToTimeline();
        setPendingApprovals([]);
        setTimeline((prev) => [
          ...prev,
          { kind: "system", id: `can-${Date.now()}`, content: "Turn interrupted." },
        ]);
        void syncSession(sessionId);
        void refreshSessions();
      });

      es.addEventListener("error", (ev: MessageEvent<string>) => {
        const data = parse(ev);
        if (data.error) {
          flushStreamingToTimeline();
          setErrorBanner(String(data.error));
          void syncSession(sessionId);
        }
      });
    },
    [closeStream, flushStreamingToTimeline, refreshDiff, refreshFiles, refreshSessions, syncSession]
  );

  const hydrateSession = useCallback(
    async (sessionId: string) => {
      setErrorBanner(null);
      setStreamingText("");
      setStreamingReasoning("");
      streamTextRef.current = "";
      streamThinkRef.current = "";
      setSubagents([]);
      setTerminalLogs([]);

      const [sess, evts] = await Promise.all([
        getAgentSession(sessionId),
        getAgentEvents(sessionId, 0),
      ]);
      setActiveSession(sess);
      setPlanSteps(sess.plan_steps || []);
      setPendingApprovals(sess.pending_approvals || []);

      const rebuilt: StreamTimelineEntry[] = [];
      const toolResultMap = new Map<string, string>();
      for (const m of sess.messages) {
        if (m.role === "tool" && m.tool_call_id) {
          toolResultMap.set(m.tool_call_id, m.content);
        }
      }
      for (let i = 0; i < sess.messages.length; i++) {
        const m = sess.messages[i];
        if (m.role === "system" || m.role === "tool") continue;
        if (m.role === "user") {
          const cleaned = m.content.replace(/^<runtime_context[^>]*\/>\n?/, "");
          rebuilt.push({ kind: "user", id: `u-${i}`, content: cleaned });
        } else if (m.role === "assistant") {
          if (m.content) {
            rebuilt.push({ kind: "assistant", id: `a-${i}`, content: m.content });
          }
          if (m.tool_calls) {
            for (const tc of m.tool_calls) {
              let parsedArgs: Record<string, unknown> = {};
              try {
                parsedArgs = JSON.parse(tc.function.arguments || "{}");
              } catch {
                parsedArgs = {};
              }
              const out = toolResultMap.get(tc.id);
              rebuilt.push({
                kind: "tool",
                id: `tool-${tc.id}`,
                call_id: tc.id,
                tool: tc.function.name,
                risk_level: "read",
                arguments: parsedArgs,
                status: out ? (out.startsWith("Error") ? "error" : "ok") : "running",
                output_preview: out ? out.slice(0, 600) : undefined,
              });
            }
          }
        }
      }

      const term: TerminalChunk[] = [];
      for (const e of evts) {
        if (e.event === "tool_output_delta" && e.data.chunk) {
          term.push({
            id: `ev-${e.id}`,
            stream: e.data.stream === "stderr" ? "stderr" : "stdout",
            text: String(e.data.chunk),
            timestamp: e.timestamp,
          });
        }
      }
      setTimeline(rebuilt);
      setTerminalLogs(term.slice(-300));
      void refreshDiff(sessionId);
      void syncSession(sessionId);
      connectStream(sessionId);
    },
    [connectStream, refreshDiff, syncSession]
  );

  useEffect(() => {
    const boot = async () => {
      try {
        const [h, t] = await Promise.all([getHealth(), getMountedTools()]);
        setHealth(h);
        setTools(t.tools);
        setMcpServers(t.mcp_servers);
      } catch {
        setErrorBanner("Backend offline — start FastAPI via `prism serve --port 8000`.");
      }
      await Promise.all([refreshFiles(), refreshSessions()]);
    };
    void boot();
    return () => closeStream();
  }, [closeStream, refreshFiles, refreshSessions]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [timeline, streamingText, streamingReasoning, pendingApprovals]);

  const handleNewSession = async (): Promise<string | null> => {
    setErrorBanner(null);
    try {
      const created = await createAgentSession({
        title: "New Session",
        mode: activeSession?.mode || "code",
        approval_mode: activeSession?.approval_mode || "auto-edit",
      });
      await refreshSessions();
      await hydrateSession(created.session_id);
      return created.session_id;
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to create thread");
      return null;
    }
  };

  const handleSend = async (textOverride?: string) => {
    const content = (textOverride ?? prompt).trim();
    if (!content) return;
    setErrorBanner(null);

    if (content === "/undo" && activeSession) {
      setPrompt("");
      await handleUndo();
      return;
    }
    if (content === "/compact" && activeSession) {
      setPrompt("");
      await handleCompact();
      return;
    }
    if (content === "/diff" && activeSession) {
      setPrompt("");
      setInspectorTab("diff");
      await refreshDiff(activeSession.session_id);
      return;
    }

    setSending(true);
    setPrompt("");
    try {
      let sid = activeSession?.session_id || null;
      if (!sid) {
        sid = await handleNewSession();
      }
      if (!sid) return;

      const isSteering = activeSession?.status === "running";
      setTimeline((prev) => [
        ...prev,
        {
          kind: "user",
          id: `user-${Date.now()}`,
          content: isSteering ? `[Steering] ${content}` : content,
        },
      ]);
      await sendAgentMessage(sid, content, modelTier);
      await syncSession(sid);
      await refreshSessions();
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to send message");
    } finally {
      setSending(false);
    }
  };

  const handleResolveApproval = async (
    callId: string,
    decision: ApprovalDecision,
    reason = ""
  ) => {
    if (!activeSession) return;
    setApproving(true);
    try {
      await resolveToolApproval(activeSession.session_id, callId, decision, reason);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Approval failed");
    } finally {
      setApproving(false);
    }
  };

  const handleCancel = async () => {
    if (!activeSession) return;
    try {
      await cancelAgentSession(activeSession.session_id);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Cancel failed");
    }
  };

  const handleUndo = async () => {
    if (!activeSession) return;
    setUndoing(true);
    try {
      const res = await undoAgentSession(activeSession.session_id);
      setTimeline((prev) => [
        ...prev,
        { kind: "system", id: `undo-${Date.now()}`, content: res.message },
      ]);
      await refreshDiff(activeSession.session_id);
      await refreshFiles();
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Revert failed");
    } finally {
      setUndoing(false);
    }
  };

  const handleCompact = async () => {
    if (!activeSession) return;
    setCompacting(true);
    try {
      const res = await compactAgentSession(activeSession.session_id);
      setTimeline((prev) => [
        ...prev,
        {
          kind: "system",
          id: `compact-${Date.now()}`,
          content: `Compaction: ${JSON.stringify(res.compaction)}`,
        },
      ]);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Compaction failed");
    } finally {
      setCompacting(false);
    }
  };

  const handleUpdateMode = async (mode: SessionMode) => {
    if (!activeSession) return;
    const updated = await patchAgentSession(activeSession.session_id, { mode });
    setActiveSession(updated);
    await refreshSessions();
  };

  const handleUpdateApproval = async (approval_mode: ApprovalMode) => {
    if (!activeSession) return;
    const updated = await patchAgentSession(activeSession.session_id, { approval_mode });
    setActiveSession(updated);
    await refreshSessions();
  };

  const handleSelectFile = async (path: string) => {
    setSelectedFilePath(path);
    setInspectorTab("preview");
    setFilePreviewLoading(true);
    try {
      const data = await readWorkspaceFile(path);
      setFilePreview(data);
    } catch (err) {
      setFilePreview({
        path,
        size_bytes: 0,
        truncated: false,
        content: err instanceof Error ? err.message : "Unable to read file",
      });
    } finally {
      setFilePreviewLoading(false);
    }
  };

  const isRunning =
    activeSession?.status === "running" || activeSession?.status === "awaiting_approval";
  const activeModelName =
    modelTier === "fast"
      ? health?.fast_model || "MiniMax-M3.1-Flash"
      : health?.reasoning_model || "MiniMax-M4";

  return (
    <div className="flex h-screen flex-col overflow-hidden bg-[#0a0a0a] text-[#f5f3ee]">
      {/* Architectural 44px Top Bar (Givenchy Couture × Codex) */}
      <header className="flex h-11 shrink-0 items-center justify-between gap-4 border-b border-[#1f1e1c] bg-[#0a0a0a] px-4">
        <div className="flex items-center gap-5 min-w-0">
          {/* Couture geometric 4-quadrant emblem + wide-tracked wordmark */}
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

          {/* Minimal surface navigation */}
          <nav className="flex items-center gap-4 text-[11px] uppercase tracking-[0.12em]">
            <span className="relative py-3 font-medium text-[#f5f3ee]">
              Workspace
              <span className="absolute bottom-0 left-0 right-0 h-[1px] bg-[#f5f3ee]" />
            </span>
            {onSwitchToResearch && (
              <button
                type="button"
                onClick={onSwitchToResearch}
                className="py-3 text-[#7a7670] transition hover:text-[#f5f3ee]"
              >
                Research
              </button>
            )}
          </nav>

          {health && (
            <div className="hidden md:flex items-center gap-2.5 font-mono-code text-[11px] text-[#7a7670] truncate">
              <span className="text-[#32302c]">/</span>
              <span className="text-[#ccc8bf]">{workspaceName}</span>
              <span className="rounded-[3px] border border-[#262421] bg-[#121211] px-1.5 py-0.5 text-[10px] uppercase tracking-wider text-[#858078]">
                {health.sandbox}
              </span>
            </div>
          )}
        </div>

        {/* Right Utility Controls */}
        <div className="flex items-center gap-2">
          {activeSession && (
            <>
              <select
                value={activeSession.mode}
                onChange={(e) => void handleUpdateMode(e.target.value as SessionMode)}
                className="rounded-[4px] border border-[#242320] bg-[#111110] px-2 py-1 text-[11px] text-[#ccc8bf] outline-none hover:border-[#383530] focus:border-[#c4a97d]/60"
                title="Agent Mode"
              >
                <option value="code">Code</option>
                <option value="plan">Plan (Read-only)</option>
                <option value="research">Research</option>
              </select>

              <select
                value={activeSession.approval_mode}
                onChange={(e) => void handleUpdateApproval(e.target.value as ApprovalMode)}
                className="rounded-[4px] border border-[#242320] bg-[#111110] px-2 py-1 text-[11px] text-[#ccc8bf] outline-none hover:border-[#383530] focus:border-[#c4a97d]/60"
                title="Approval Policy"
              >
                <option value="suggest">Suggest</option>
                <option value="auto-edit">Auto-Edit</option>
                <option value="full-auto">Full-Auto</option>
              </select>

              <button
                type="button"
                onClick={() => void handleCompact()}
                disabled={compacting}
                className="hidden sm:inline-flex items-center gap-1 rounded-[4px] border border-[#242320] bg-[#111110] px-2 py-1 text-[11px] text-[#9f9a91] transition hover:border-[#383530] hover:text-[#f5f3ee] disabled:opacity-40"
                title="Compact conversation context"
              >
                <Minimize2 className="h-3 w-3" />
                Compact
              </button>

              <button
                type="button"
                onClick={() => void handleUndo()}
                disabled={undoing || !activeSession.active_checkpoint_id}
                className="hidden sm:inline-flex items-center gap-1 rounded-[4px] border border-[#242320] bg-[#111110] px-2 py-1 text-[11px] text-[#9f9a91] transition hover:border-[#a61c28]/60 hover:text-[#d45b66] disabled:opacity-35"
                title="Revert workspace to checkpoint"
              >
                <RotateCcw className="h-3 w-3" />
                Revert
              </button>

              <div className="hidden lg:flex items-center gap-2 pl-2 font-mono-code text-[11px] text-[#7a7670]">
                <span>{activeSession.total_tokens.toLocaleString()} tok</span>
                <span className="text-[#2c2a26]">·</span>
                <span className="text-[#c4a97d]">
                  ${activeSession.estimated_cost_usd.toFixed(4)}
                </span>
              </div>
            </>
          )}
        </div>
      </header>

      {/* Main 3-Pane Split Layout */}
      <div className="flex flex-1 overflow-hidden">
        <WorkspaceSidebar
          sessions={sessions}
          activeSessionId={activeSession?.session_id || null}
          workspaceName={workspaceName}
          files={files}
          selectedFilePath={selectedFilePath}
          onNewSession={() => void handleNewSession()}
          onSelectSession={(sid) => void hydrateSession(sid)}
          onSelectFile={(path) => void handleSelectFile(path)}
          onRefreshFiles={() => void refreshFiles()}
        />

        {/* Center Pane: Codex Editorial Thread Canvas */}
        <main className="flex flex-1 flex-col min-w-0 bg-[#0a0a0a]">
          {errorBanner && (
            <div className="mx-auto mt-3 flex w-full max-w-3xl items-center justify-between rounded-[5px] border border-[#a61c28]/50 bg-[#1a0d0f] px-3.5 py-2 text-xs text-[#e5a2a8]">
              <span>{errorBanner}</span>
              <button
                type="button"
                onClick={() => setErrorBanner(null)}
                className="ml-3 text-[#d45b66] hover:text-[#f5f3ee]"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          )}

          {/* Thread Timeline */}
          <div className="flex-1 overflow-y-auto px-6 py-6">
            {timeline.length === 0 && !streamingText && !streamingReasoning ? (
              <div className="mx-auto mt-16 max-w-2xl space-y-8">
                <div className="space-y-2.5">
                  <div className="font-mono-code text-[10px] uppercase tracking-[0.22em] text-[#c4a97d]">
                    {workspaceName} · {activeModelName}
                  </div>
                  <h1 className="font-editorial text-3xl font-normal tracking-tight text-[#f5f3ee]">
                    What shall we build today?
                  </h1>
                  <p className="text-sm text-[#858078] leading-relaxed">
                    Autonomous repository editing, sandboxed execution, and verifiable Git
                    checkpoints in a single quiet workspace.
                  </p>
                </div>

                <div className="divide-y divide-[#1d1c1a] border-y border-[#1d1c1a]">
                  {QUICK_PROMPTS.map((q, idx) => (
                    <button
                      key={idx}
                      type="button"
                      onClick={() => void handleSend(q)}
                      className="group flex w-full items-center justify-between py-3.5 text-left text-xs text-[#aba69d] transition hover:text-[#f5f3ee]"
                    >
                      <span>{q}</span>
                      <ArrowRight className="h-3.5 w-3.5 shrink-0 text-[#47443f] transition group-hover:translate-x-0.5 group-hover:text-[#c4a97d]" />
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              <div className="mx-auto max-w-3xl space-y-5">
                {timeline.map((item) => {
                  if (item.kind === "user") {
                    return (
                      <div
                        key={item.id}
                        className="rounded-[6px] border border-[#242320] bg-[#141312] px-4 py-3 text-sm text-[#f5f3ee] whitespace-pre-wrap leading-relaxed"
                      >
                        {item.content}
                      </div>
                    );
                  }
                  if (item.kind === "system") {
                    return (
                      <div
                        key={item.id}
                        className="flex items-center gap-3 py-1 font-mono-code text-[11px] text-[#6f6a63]"
                      >
                        <span className="h-[1px] flex-1 bg-[#1b1a18]" />
                        <span>{item.content}</span>
                        <span className="h-[1px] flex-1 bg-[#1b1a18]" />
                      </div>
                    );
                  }
                  if (item.kind === "tool") {
                    return (
                      <ToolRowView
                        key={item.id}
                        card={item}
                        onViewDiff={() => {
                          if (item.diff) setDiffText(item.diff);
                          setInspectorTab("diff");
                        }}
                      />
                    );
                  }
                  return (
                    <div key={item.id} className="space-y-2.5">
                      {item.reasoning && <ThoughtDisclosure text={item.reasoning} />}
                      {item.content && (
                        <div className="markdown-body">
                          <ReactMarkdown
                            remarkPlugins={[remarkGfm]}
                            components={MARKDOWN_COMPONENTS}
                          >
                            {item.content}
                          </ReactMarkdown>
                        </div>
                      )}
                    </div>
                  );
                })}

                {/* Live Streaming Output */}
                {(streamingReasoning || streamingText) && (
                  <div className="space-y-2.5">
                    {streamingReasoning && <ThoughtDisclosure text={streamingReasoning} defaultOpen />}
                    {streamingText && (
                      <div className="markdown-body">
                        <ReactMarkdown
                          remarkPlugins={[remarkGfm]}
                          components={MARKDOWN_COMPONENTS}
                        >
                          {streamingText}
                        </ReactMarkdown>
                        <span className="ml-0.5 inline-block h-3.5 w-[2px] animate-pulse bg-[#c4a97d] align-middle" />
                      </div>
                    )}
                  </div>
                )}

                {/* Pending HITL Approvals */}
                {pendingApprovals.map((ap) => (
                  <ApprovalBanner
                    key={ap.call_id}
                    approval={ap}
                    submitting={approving}
                    onResolve={(cid, dec, reason) =>
                      void handleResolveApproval(cid, dec, reason)
                    }
                  />
                ))}

                {isRunning && !streamingText && pendingApprovals.length === 0 && (
                  <div className="flex items-center gap-2 font-mono-code text-[11px] text-[#7a7670]">
                    <Loader2 className="h-3 w-3 animate-spin text-[#c4a97d]" />
                    <span>Working...</span>
                  </div>
                )}
              </div>
            )}
            <div ref={bottomRef} />
          </div>

          {/* Floating Matte Obsidian Codex Composer */}
          <div className="border-t border-[#1b1a18] bg-[#0a0a0a] px-6 py-3.5">
            <div className="mx-auto max-w-3xl">
              <div className="rounded-[8px] border border-[#282623] bg-[#121211] transition focus-within:border-[#49443c]">
                <textarea
                  rows={2}
                  value={prompt}
                  onChange={(e) => setPrompt(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && !e.shiftKey) {
                      e.preventDefault();
                      void handleSend();
                    }
                  }}
                  placeholder={
                    isRunning
                      ? "Agent running — type to steer next step..."
                      : "Ask Prism to inspect, edit, or run tests... (/diff, /undo, /compact)"
                  }
                  className="w-full resize-none bg-transparent px-3.5 pt-3 pb-2 text-sm text-[#f5f3ee] outline-none placeholder:text-[#59554f]"
                />

                <div className="flex items-center justify-between border-t border-[#1d1c1a] px-3 py-2">
                  <div className="flex items-center gap-3 font-mono-code text-[11px] text-[#7a7670]">
                    <button
                      type="button"
                      onClick={() =>
                        setModelTier((t) => (t === "reasoning" ? "fast" : "reasoning"))
                      }
                      className="rounded-[4px] border border-[#262421] bg-[#171614] px-2 py-0.5 text-[#ccc8bf] transition hover:border-[#c4a97d]/50 hover:text-[#f5f3ee]"
                    >
                      {activeModelName}
                    </button>
                    {activeSession && (
                      <span className="hidden sm:inline text-[10px] text-[#59554f]">
                        {activeSession.session_id} · cache{" "}
                        {activeSession.cached_tokens.toLocaleString()}
                      </span>
                    )}
                  </div>

                  <div className="flex items-center gap-2">
                    {isRunning && (
                      <button
                        type="button"
                        onClick={() => void handleCancel()}
                        className="inline-flex h-7 items-center gap-1.5 rounded-[5px] bg-[#a61c28] px-2.5 text-[11px] font-medium text-[#f5f3ee] transition hover:bg-[#be2432]"
                        title="Interrupt active turn"
                      >
                        <Square className="h-2.5 w-2.5 fill-current" />
                        Stop
                      </button>
                    )}

                    <button
                      type="button"
                      disabled={sending || !prompt.trim()}
                      onClick={() => void handleSend()}
                      className="inline-flex h-7 items-center gap-1 rounded-[5px] bg-[#f5f3ee] px-3 text-[11px] font-medium text-[#0a0a0a] transition hover:bg-[#e5e1d8] disabled:bg-[#242320] disabled:text-[#59554f]"
                    >
                      <ArrowUp className="h-3.5 w-3.5 stroke-[2.2]" />
                      {isRunning ? "Steer" : "Run"}
                    </button>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </main>

        {/* Right Pane: Minimal Multi-Tab Inspector */}
        <InspectorPane
          activeTab={inspectorTab}
          onTabChange={setInspectorTab}
          planSteps={planSteps}
          subagents={subagents}
          tools={tools}
          mcpServers={mcpServers}
          diffText={diffText}
          checkpointId={activeSession?.active_checkpoint_id}
          diffLoading={diffLoading}
          undoing={undoing}
          onRefreshDiff={() => activeSession && void refreshDiff(activeSession.session_id)}
          onUndo={() => void handleUndo()}
          terminalLogs={terminalLogs}
          onClearTerminal={() => setTerminalLogs([])}
          filePreview={filePreview}
          filePreviewLoading={filePreviewLoading}
          traces={traces}
        />
      </div>
    </div>
  );
}

function ThoughtDisclosure({ text, defaultOpen = false }: { text: string; defaultOpen?: boolean }) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div className="text-xs">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="inline-flex items-center gap-1.5 font-mono-code text-[11px] text-[#7a7670] transition hover:text-[#ccc8bf]"
      >
        {open ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
        <span>Thought</span>
        <span className="text-[#4c4842]">· {text.length} chars</span>
      </button>
      {open && (
        <div className="mt-1.5 border-l border-[#2a2824] pl-3 font-mono-code text-[11px] leading-relaxed text-[#7a7670] whitespace-pre-wrap">
          {text}
        </div>
      )}
    </div>
  );
}

function formatToolSummary(tool: string, args: Record<string, unknown>): string {
  if (typeof args.path === "string") return args.path;
  if (typeof args.command === "string") return args.command;
  if (typeof args.pattern === "string") return args.pattern;
  if (typeof args.query === "string") return args.query;
  if (typeof args.url === "string") return args.url;
  const raw = JSON.stringify(args);
  return raw === "{}" ? "" : raw.length > 72 ? `${raw.slice(0, 72)}...` : raw;
}

function ToolRowView({
  card,
  onViewDiff,
}: {
  card: ToolTimelineCard;
  onViewDiff: () => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const summary = formatToolSummary(card.tool, card.arguments);

  return (
    <div className="rounded-[5px] border border-[#1d1c1a] bg-[#0e0e0d] text-xs">
      <div className="flex items-center gap-2 px-3 py-1.5">
        <button
          type="button"
          onClick={() => setExpanded((v) => !v)}
          className="flex flex-1 items-center gap-2 min-w-0 text-left"
        >
          {card.status === "running" && (
            <Loader2 className="h-3 w-3 shrink-0 animate-spin text-[#c4a97d]" />
          )}
          {card.status === "ok" && <Check className="h-3 w-3 shrink-0 text-[#6fae8a]" />}
          {card.status === "error" && <X className="h-3 w-3 shrink-0 text-[#d45b66]" />}
          <span className="font-mono-code text-[11px] font-medium text-[#e6e2da]">
            {card.tool}
          </span>
          {summary && (
            <span className="truncate font-mono-code text-[11px] text-[#7a7670]">{summary}</span>
          )}
        </button>

        {card.diff && (
          <button
            type="button"
            onClick={onViewDiff}
            className="rounded-[3px] border border-[#2c2a26] bg-[#161513] px-1.5 py-0.5 font-mono-code text-[10px] text-[#c4a97d] transition hover:border-[#c4a97d]/60 shrink-0"
          >
            Diff
          </button>
        )}
        {card.latency_ms !== undefined && (
          <span className="font-mono-code text-[10px] text-[#59554f] shrink-0">
            {Math.round(card.latency_ms)}ms
          </span>
        )}
      </div>

      {expanded && (
        <div className="border-t border-[#1b1a18] bg-[#090908] p-3 space-y-2.5 font-mono-code text-[11px]">
          <div>
            <div className="mb-1 text-[10px] uppercase tracking-wider text-[#59554f]">Input</div>
            <pre className="overflow-x-auto text-[#aba69d]">
              {JSON.stringify(card.arguments, null, 2)}
            </pre>
          </div>
          {card.output_preview && (
            <div>
              <div className="mb-1 text-[10px] uppercase tracking-wider text-[#59554f]">Output</div>
              <pre className="max-h-48 overflow-auto whitespace-pre-wrap text-[#ccc8bf]">
                {card.output_preview}
              </pre>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
