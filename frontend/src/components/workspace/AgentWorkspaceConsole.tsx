"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  ArrowRight,
  ArrowUp,
  BookOpen,
  Check,
  ChevronDown,
  ChevronRight,
  Command,
  FileText,
  Folder,
  GitBranch,
  GitFork,
  GitMerge,
  ImagePlus,
  Loader2,
  Minimize2,
  Pencil,
  Play,
  Puzzle,
  RotateCcw,
  Settings as SettingsIcon,
  Square,
  Trash2,
  X,
} from "lucide-react";
import {
  cancelAgentSession,
  commitAgentWorkspace,
  compactAgentSession,
  createAgentSession,
  createPullRequest,
  deleteAgentSession,
  deleteSessionWorktree,
  editResendMessage,
  forkAgentSession,
  generateCommitMessage,
  getAgentDiff,
  getAgentEvents,
  getAgentSession,
  getAgentStreamUrl,
  getAgentTraces,
  getHealth,
  getMountedTools,
  getRuntimeSettings,
  learnFromSession,
  listAgentSessions,
  listSessionCheckpoints,
  listWorkspaceFiles,
  mergeSessionWorktree,
  patchAgentSession,
  readWorkspaceFile,
  resolveToolApproval,
  sendAgentMessage,
  undoAgentFile,
  undoAgentSession,
  updateSessionPlan,
} from "@/lib/api";
import {
  isNotificationsEnabled,
  notifyDesktopEvent,
  requestNotificationPermission,
  setNotificationsEnabled,
} from "@/lib/notifications";
import type {
  AgentMessage,
  AgentSession,
  AgentSessionSummary,
  ApprovalDecision,
  ApprovalMode,
  CheckpointRecord,
  DiffFileEntry,
  HealthInfo,
  ImageAttachment,
  PendingApproval,
  PlanStep,
  RuntimeSettings,
  SessionMode,
  SubagentActivity,
  TerminalChunk,
  ToolMetadata,
  TracesResponse,
  WorkspaceEntry,
  WorkspaceFileContent,
} from "@/lib/types";
import { ApprovalBanner } from "./ApprovalBanner";
import { CommandPalette, type PaletteActionItem } from "./CommandPalette";
import { ExtensionsModal } from "./ExtensionsModal";
import { InspectorPane, type InspectorTab, type LineRange } from "./InspectorPane";
import { SettingsModal } from "./SettingsModal";
import { SetupWizardModal } from "./SetupWizardModal";
import { WorkspaceModal } from "./WorkspaceModal";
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
  images?: ImageAttachment[];
  messageIndex?: number;
  turnEndIndex?: number;
}

type StreamTimelineEntry = ChatTimelineItem | ToolTimelineCard;

const QUICK_PROMPTS = [
  "检查当前仓库的目录结构，总结核心模块与运行方式",
  "运行 pytest 测试套件，若有失败用例请定位并修复",
  "审查安全策略与沙箱实现，列出可加固的边界条件",
];

// Matches e.g. src/prismagent/api/server.py:120, runtime/engine.py:133-145, config.py#L19-L25
const FILE_REF_RE =
  /^([A-Za-z0-9_./-]+\.[A-Za-z0-9]{1,8})(?:(?::|#L?)(\d+)(?:[-–]L?(\d+))?)?$/;

function resolveWorkspaceRef(
  rawText: string,
  entries: WorkspaceEntry[]
): { path: string; range: LineRange | null } | null {
  const cleaned = rawText.trim().replace(/^@/, "");
  const m = FILE_REF_RE.exec(cleaned);
  if (!m) return null;
  const candidatePath = m[1];
  const startLine = m[2] ? parseInt(m[2], 10) : null;
  const endLine = m[3] ? parseInt(m[3], 10) : startLine;

  const fileList = entries.filter((e) => !e.is_dir);
  const exact = fileList.find((e) => e.path === candidatePath);
  if (exact) {
    return {
      path: exact.path,
      range: startLine ? { start: startLine, end: endLine || startLine } : null,
    };
  }
  const suffix = fileList.find(
    (e) => e.path.endsWith(`/${candidatePath}`) || e.name === candidatePath
  );
  if (suffix) {
    return {
      path: suffix.path,
      range: startLine ? { start: startLine, end: endLine || startLine } : null,
    };
  }
  return null;
}

function extractMessageParts(content: AgentMessage["content"]): {
  text: string;
  images: ImageAttachment[];
} {
  if (typeof content === "string") {
    return { text: content, images: [] };
  }
  const texts: string[] = [];
  const images: ImageAttachment[] = [];
  for (let i = 0; i < content.length; i++) {
    const part = content[i];
    if (part.type === "text" && part.text) {
      texts.push(part.text);
    } else if (part.type === "image_url" && part.image_url?.url) {
      images.push({ name: `image-${i + 1}.png`, data_url: part.image_url.url });
    }
  }
  return { text: texts.join("\n"), images };
}

interface AgentWorkspaceConsoleProps {
  onSwitchToResearch?: () => void;
  onSwitchToArena?: () => void;
  initialSessionId?: string | null;
  onInitialSessionConsumed?: () => void;
}

export function AgentWorkspaceConsole({
  onSwitchToResearch,
  onSwitchToArena,
  initialSessionId,
  onInitialSessionConsumed,
}: AgentWorkspaceConsoleProps) {
  const [health, setHealth] = useState<HealthInfo | null>(null);
  const [tools, setTools] = useState<ToolMetadata[]>([]);
  const [mcpServers, setMcpServers] = useState<string[]>([]);
  const [workspaceName, setWorkspaceName] = useState("Workspace");
  const [workspaceRoot, setWorkspaceRoot] = useState<string | null>(null);
  const [workspacePickerOpen, setWorkspacePickerOpen] = useState(false);
  const [files, setFiles] = useState<WorkspaceEntry[]>([]);
  const [selectedFilePath, setSelectedFilePath] = useState<string | null>(null);
  const [filePreview, setFilePreview] = useState<WorkspaceFileContent | null>(null);
  const [filePreviewLoading, setFilePreviewLoading] = useState(false);
  const [highlightLines, setHighlightLines] = useState<LineRange | null>(null);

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
  const [diffFiles, setDiffFiles] = useState<DiffFileEntry[]>([]);
  const [diffLoading, setDiffLoading] = useState(false);
  const [committing, setCommitting] = useState(false);
  const [generatingCommitMsg, setGeneratingCommitMsg] = useState(false);
  const [creatingPR, setCreatingPR] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [extensionsOpen, setExtensionsOpen] = useState(false);
  const [commandPaletteOpen, setCommandPaletteOpen] = useState(false);
  const [setupWizardOpen, setSetupWizardOpen] = useState(false);
  const [contextPopoverOpen, setContextPopoverOpen] = useState(false);
  const [checkpoints, setCheckpoints] = useState<CheckpointRecord[]>([]);
  const [checkpointsLoading, setCheckpointsLoading] = useState(false);
  const [editingMsgIdx, setEditingMsgIdx] = useState<number | null>(null);
  const [editingDraft, setEditingDraft] = useState("");
  const [forking, setForking] = useState(false);
  const [learning, setLearning] = useState(false);
  const [mergingWorktree, setMergingWorktree] = useState(false);
  const [removingWorktree, setRemovingWorktree] = useState(false);
  const [traces, setTraces] = useState<TracesResponse | null>(null);
  const [inspectorTab, setInspectorTab] = useState<InspectorTab>("plan");

  const [prompt, setPrompt] = useState("");
  const [defaultMode, setDefaultMode] = useState<SessionMode>("code");
  const [defaultApproval, setDefaultApproval] = useState<ApprovalMode>("auto-edit");
  const [attachedImages, setAttachedImages] = useState<ImageAttachment[]>([]);
  const [mentionRange, setMentionRange] = useState<{
    start: number;
    end: number;
    query: string;
  } | null>(null);
  const [mentionIdx, setMentionIdx] = useState(0);

  const [modelTier, setModelTier] = useState<"reasoning" | "fast">("reasoning");
  const [sending, setSending] = useState(false);
  const [approving, setApproving] = useState(false);
  const [undoing, setUndoing] = useState(false);
  const [compacting, setCompacting] = useState(false);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);

  const esRef = useRef<EventSource | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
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
      setWorkspaceRoot(res.workspace_root);
      setFiles(res.entries);
    } catch {
      // ignore if backend unavailable
    }
  }, []);

  const refreshSessions = useCallback(
    async (rootOverride?: string | null) => {
      try {
        const targetRoot = rootOverride !== undefined ? rootOverride : workspaceRoot;
        const list = await listAgentSessions(30, targetRoot || undefined);
        setSessions(list);
      } catch {
        // ignore
      }
    },
    [workspaceRoot]
  );

  const refreshDiff = useCallback(async (sessionId: string) => {
    setDiffLoading(true);
    try {
      const res = await getAgentDiff(sessionId);
      setDiffText(res.diff || "");
      setDiffFiles(res.files || []);
    } catch {
      setDiffText("");
      setDiffFiles([]);
    } finally {
      setDiffLoading(false);
    }
  }, []);

  const refreshCheckpoints = useCallback(async (sessionId: string) => {
    setCheckpointsLoading(true);
    try {
      const list = await listSessionCheckpoints(sessionId);
      setCheckpoints(list);
    } catch {
      setCheckpoints([]);
    } finally {
      setCheckpointsLoading(false);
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
        notifyDesktopEvent({
          kind: "approval",
          title: `PRISM · Approval Required (${data.tool_name})`,
          body: data.reason || `Confirm tool execution for ${data.tool_name}.`,
        });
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
        notifyDesktopEvent({
          kind: "done",
          title: "PRISM · Turn Complete",
          body: "Your agent has finished responding.",
        });
        void syncSession(sessionId);
        void refreshDiff(sessionId);
        void refreshCheckpoints(sessionId);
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
          notifyDesktopEvent({
            kind: "error",
            title: "PRISM · Run Error",
            body: String(data.error).slice(0, 140),
          });
          void syncSession(sessionId);
        }
      });
    },
    [
      closeStream,
      flushStreamingToTimeline,
      refreshCheckpoints,
      refreshDiff,
      refreshFiles,
      refreshSessions,
      syncSession,
    ]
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
          toolResultMap.set(m.tool_call_id, extractMessageParts(m.content).text);
        }
      }
      for (let i = 0; i < sess.messages.length; i++) {
        const m = sess.messages[i];
        if (m.role === "system" || m.role === "tool") continue;
        const { text, images } = extractMessageParts(m.content);
        if (m.role === "user") {
          const cleaned = text.replace(/^<runtime_context[^>]*\/>\n?/, "");
          let turnEnd = sess.messages.length - 1;
          for (let j = i + 1; j < sess.messages.length; j++) {
            if (sess.messages[j].role === "user") {
              turnEnd = j - 1;
              break;
            }
          }
          rebuilt.push({
            kind: "user",
            id: `u-${i}`,
            content: cleaned,
            images: images.length > 0 ? images : undefined,
            messageIndex: i,
            turnEndIndex: turnEnd,
          });
        } else if (m.role === "assistant") {
          if (text) {
            rebuilt.push({ kind: "assistant", id: `a-${i}`, content: text });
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
      setEditingMsgIdx(null);
      setEditingDraft("");
      void refreshDiff(sessionId);
      void refreshCheckpoints(sessionId);
      void syncSession(sessionId);
      connectStream(sessionId);
    },
    [connectStream, refreshCheckpoints, refreshDiff, syncSession]
  );

  const refreshTools = useCallback(async () => {
    try {
      const t = await getMountedTools();
      setTools(t.tools);
      setMcpServers(t.mcp_servers);
    } catch {
      // ignore
    }
  }, []);

  useEffect(() => {
    const boot = async () => {
      try {
        const [h, t, cfg] = await Promise.all([
          getHealth(),
          getMountedTools(),
          getRuntimeSettings().catch(() => null),
        ]);
        setHealth(h);
        setWorkspaceRoot(h.workspace);
        setTools(t.tools);
        setMcpServers(t.mcp_servers);
        if (
          cfg &&
          cfg.llm_provider !== "mock" &&
          !cfg.api_key_configured &&
          typeof window !== "undefined" &&
          window.sessionStorage.getItem("prism_setup_dismissed") !== "1"
        ) {
          setSetupWizardOpen(true);
        }
        await Promise.all([refreshFiles(), refreshSessions(h.workspace)]);
      } catch {
        setErrorBanner("Backend offline — start FastAPI via `prism serve --port 8000`.");
      }
    };
    void boot();
    return () => closeStream();
  }, [closeStream, refreshFiles, refreshSessions]);

  // Global ⌘K / Ctrl+K shortcut for Command Palette
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setCommandPaletteOpen((v) => !v);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // Auto-open a thread handed off from Deep Research ("Apply to Workspace")
  useEffect(() => {
    if (!initialSessionId) return;
    void hydrateSession(initialSessionId).then(() => {
      onInitialSessionConsumed?.();
    });
  }, [hydrateSession, initialSessionId, onInitialSessionConsumed]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [timeline, streamingText, streamingReasoning, pendingApprovals]);

  // Open file in Code Inspector with optional line range highlight
  const handleSelectFile = useCallback(
    async (path: string, range: LineRange | null = null) => {
      setSelectedFilePath(path);
      setHighlightLines(range);
      setInspectorTab("preview");
      // Avoid redundant refetch when jumping to another line in the already-open file
      if (filePreview?.path === path) {
        return;
      }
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
    },
    [filePreview?.path]
  );

  // Markdown renderer with table wrapper + clickable file:line jump links
  const markdownComponents = useMemo(
    () => ({
      table: ({ children, ...props }: React.TableHTMLAttributes<HTMLTableElement>) => (
        <div className="markdown-table-wrap">
          <table {...props}>{children}</table>
        </div>
      ),
      code: ({
        className,
        children,
        ...props
      }: React.HTMLAttributes<HTMLElement>) => {
        const isBlock = Boolean(className && className.includes("language-"));
        const raw = String(children ?? "").trim();
        if (!isBlock && raw && !raw.includes("\n") && !raw.includes(" ")) {
          const resolved = resolveWorkspaceRef(raw, files);
          if (resolved) {
            return (
              <button
                type="button"
                onClick={() => void handleSelectFile(resolved.path, resolved.range)}
                title={`Jump to ${resolved.path}${
                  resolved.range ? `:${resolved.range.start}` : ""
                }`}
                className="inline rounded-[3px] border border-[#3a3328] bg-[#1a1712] px-1.5 py-0.5 font-mono-code text-[0.82em] text-[#c4a97d] underline decoration-[#c4a97d]/40 underline-offset-2 transition hover:border-[#c4a97d] hover:bg-[#231e16] hover:text-[#f5f3ee] cursor-pointer"
              >
                {children}
              </button>
            );
          }
        }
        return (
          <code className={className} {...props}>
            {children}
          </code>
        );
      },
    }),
    [files, handleSelectFile]
  );

  // @file Autocomplete matches
  const mentionMatches = useMemo(() => {
    if (!mentionRange) return [];
    const q = mentionRange.query.toLowerCase();
    const list = files.filter((f) => {
      if (!q) return true;
      return f.path.toLowerCase().includes(q) || f.name.toLowerCase().includes(q);
    });
    // Prefer filename matches & files over folders
    list.sort((a, b) => {
      const aName = a.name.toLowerCase().startsWith(q) ? 0 : 1;
      const bName = b.name.toLowerCase().startsWith(q) ? 0 : 1;
      if (aName !== bName) return aName - bName;
      if (a.is_dir !== b.is_dir) return a.is_dir ? 1 : -1;
      return a.path.length - b.path.length;
    });
    return list.slice(0, 10);
  }, [files, mentionRange]);

  const updateMentionFromCursor = (value: string, cursorPos: number) => {
    const before = value.slice(0, cursorPos);
    const match = /(?:^|\s)@([A-Za-z0-9_./-]*)$/.exec(before);
    if (match) {
      const query = match[1];
      const atStart = cursorPos - query.length - 1;
      setMentionRange({ start: atStart, end: cursorPos, query });
      setMentionIdx(0);
    } else {
      setMentionRange(null);
    }
  };

  const applyMention = (entry: WorkspaceEntry) => {
    if (!mentionRange) return;
    const token = `@${entry.path}${entry.is_dir ? "/" : ""} `;
    const next = prompt.slice(0, mentionRange.start) + token + prompt.slice(mentionRange.end);
    const nextCursor = mentionRange.start + token.length;
    setPrompt(next);
    setMentionRange(null);
    requestAnimationFrame(() => {
      if (textareaRef.current) {
        textareaRef.current.focus();
        textareaRef.current.setSelectionRange(nextCursor, nextCursor);
      }
    });
  };

  // Image paste & file upload handlers
  const ingestImageFiles = useCallback((fileList: FileList | File[]) => {
    const arr = Array.from(fileList).filter((f) => f.type.startsWith("image/"));
    if (arr.length === 0) return;
    for (const file of arr) {
      const reader = new FileReader();
      reader.onload = () => {
        const result = typeof reader.result === "string" ? reader.result : "";
        if (!result.startsWith("data:image/")) return;
        setAttachedImages((prev) => {
          if (prev.length >= 6) return prev;
          return [...prev, { name: file.name || `paste-${Date.now()}.png`, data_url: result }];
        });
      };
      reader.readAsDataURL(file);
    }
  }, []);

  const handlePaste = (e: React.ClipboardEvent<HTMLTextAreaElement>) => {
    const items = e.clipboardData?.items;
    if (!items) return;
    const imageFiles: File[] = [];
    for (let i = 0; i < items.length; i++) {
      if (items[i].type.startsWith("image/")) {
        const f = items[i].getAsFile();
        if (f) imageFiles.push(f);
      }
    }
    if (imageFiles.length > 0) {
      e.preventDefault();
      ingestImageFiles(imageFiles);
    }
  };

  const handleNewSession = async (isolatedWorktree = false): Promise<string | null> => {
    setErrorBanner(null);
    try {
      const created = await createAgentSession({
        title: isolatedWorktree ? "Worktree Thread" : "New Session",
        mode: activeSession?.mode || defaultMode,
        approval_mode: activeSession?.approval_mode || defaultApproval,
        isolated_worktree: isolatedWorktree,
      });
      await refreshSessions();
      await hydrateSession(created.session_id);
      return created.session_id;
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to create thread");
      return null;
    }
  };

  const handleMergeWorktree = async () => {
    if (!activeSession?.worktree_branch) return;
    setMergingWorktree(true);
    setErrorBanner(null);
    try {
      const res = await mergeSessionWorktree(activeSession.session_id);
      setTimeline((prev) => [
        ...prev,
        { kind: "system", id: `wt-merge-${Date.now()}`, content: res.message },
      ]);
      await refreshFiles();
      await refreshDiff(activeSession.session_id);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to merge worktree");
    } finally {
      setMergingWorktree(false);
    }
  };

  const handleDiscardWorktree = async () => {
    if (!activeSession?.worktree_branch) return;
    setRemovingWorktree(true);
    setErrorBanner(null);
    try {
      const res = await deleteSessionWorktree(activeSession.session_id);
      setTimeline((prev) => [
        ...prev,
        { kind: "system", id: `wt-del-${Date.now()}`, content: res.message },
      ]);
      await syncSession(activeSession.session_id);
      await refreshSessions();
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to remove worktree");
    } finally {
      setRemovingWorktree(false);
    }
  };

  const handleWorkspaceSwitched = async (newRoot: string, newName: string) => {
    closeStream();
    setWorkspaceRoot(newRoot);
    setWorkspaceName(newName);
    setActiveSession(null);
    setTimeline([]);
    setPlanSteps([]);
    setDiffText("");
    setDiffFiles([]);
    setFilePreview(null);
    setSelectedFilePath(null);
    setHighlightLines(null);
    setTerminalLogs([]);
    setHealth((prev) => (prev ? { ...prev, workspace: newRoot } : prev));
    await Promise.all([refreshFiles(), refreshSessions(newRoot), refreshTools()]);
  };

  const handleRenameSession = async (sessionId: string, newTitle: string) => {
    try {
      const updated = await patchAgentSession(sessionId, { title: newTitle });
      if (activeSession?.session_id === sessionId) {
        setActiveSession(updated);
      }
      await refreshSessions();
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to rename thread");
    }
  };

  const handleDeleteSession = async (sessionId: string) => {
    try {
      await deleteAgentSession(sessionId);
      if (activeSession?.session_id === sessionId) {
        closeStream();
        setActiveSession(null);
        setTimeline([]);
        setPlanSteps([]);
        setDiffText("");
        setDiffFiles([]);
      }
      await refreshSessions();
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to delete thread");
    }
  };

  const handleGenerateCommitMessage = async (): Promise<string | null> => {
    if (!activeSession) return null;
    setGeneratingCommitMsg(true);
    setErrorBanner(null);
    try {
      const res = await generateCommitMessage(activeSession.session_id);
      return res.message;
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to generate commit message");
      return null;
    } finally {
      setGeneratingCommitMsg(false);
    }
  };

  const handleCreatePR = async (title: string, body: string) => {
    if (!activeSession) return;
    setCreatingPR(true);
    setErrorBanner(null);
    try {
      const res = await createPullRequest(activeSession.session_id, { title, body });
      setTimeline((prev) => [
        ...prev,
        {
          kind: "system",
          id: `pr-${Date.now()}`,
          content: `Pull Request opened (${res.branch}): ${res.url || res.title}`,
        },
      ]);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to create pull request");
    } finally {
      setCreatingPR(false);
    }
  };

  const handleCiteCodeLines = (path: string, range: LineRange) => {
    const ref =
      range.end > range.start
        ? `@${path}:${range.start}-${range.end} `
        : `@${path}:${range.start} `;
    setPrompt((prev) => (prev && !prev.endsWith(" ") ? `${prev} ${ref}` : `${prev}${ref}`));
    requestAnimationFrame(() => textareaRef.current?.focus());
  };

  const handleLearn = async () => {
    if (!activeSession) return;
    setLearning(true);
    setErrorBanner(null);
    try {
      const res = await learnFromSession(activeSession.session_id, "skill");
      setTimeline((prev) => [
        ...prev,
        {
          kind: "system",
          id: `learn-${Date.now()}`,
          content: `Learned new skill '${res.name}' → ${res.path}`,
        },
      ]);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to distill skill");
    } finally {
      setLearning(false);
    }
  };

  const handleSend = async (textOverride?: string) => {
    const content = (textOverride ?? prompt).trim();
    const imagesToSend = textOverride ? [] : [...attachedImages];
    if (!content && imagesToSend.length === 0) return;
    setErrorBanner(null);
    setMentionRange(null);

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
    if (content === "/learn" && activeSession) {
      setPrompt("");
      await handleLearn();
      return;
    }

    setSending(true);
    setPrompt("");
    setAttachedImages([]);
    try {
      let sid = activeSession?.session_id || null;
      if (!sid) {
        sid = await handleNewSession();
      }
      if (!sid) return;

      const isSteering = activeSession?.status === "running";
      const predictedIdx = isSteering ? undefined : activeSession?.messages.length ?? 1;
      setTimeline((prev) => [
        ...prev,
        {
          kind: "user",
          id: `user-${Date.now()}`,
          content: isSteering ? `[Steering] ${content}` : content,
          images: imagesToSend.length > 0 ? imagesToSend : undefined,
          messageIndex: predictedIdx,
        },
      ]);
      await sendAgentMessage(sid, content, modelTier, imagesToSend);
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

  const handleUndo = async (checkpointId?: string) => {
    if (!activeSession) return;
    setUndoing(true);
    try {
      const res = await undoAgentSession(activeSession.session_id, checkpointId);
      setTimeline((prev) => [
        ...prev,
        { kind: "system", id: `undo-${Date.now()}`, content: res.message },
      ]);
      await Promise.all([
        syncSession(activeSession.session_id),
        refreshDiff(activeSession.session_id),
        refreshCheckpoints(activeSession.session_id),
        refreshFiles(),
      ]);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Revert failed");
    } finally {
      setUndoing(false);
    }
  };

  const handleForkSession = async (
    upToMessageIndex?: number,
    isolatedWorktree = false
  ) => {
    if (!activeSession) return;
    setForking(true);
    setErrorBanner(null);
    try {
      const forked = await forkAgentSession(activeSession.session_id, {
        up_to_message_index: upToMessageIndex,
        isolated_worktree: isolatedWorktree,
      });
      await refreshSessions();
      await hydrateSession(forked.session_id);
      setTimeline((prev) => [
        ...prev,
        {
          kind: "system",
          id: `fork-${Date.now()}`,
          content: isolatedWorktree
            ? `Forked into isolated worktree (${forked.worktree_branch || "branch"}).`
            : `Forked from "${activeSession.title}".`,
        },
      ]);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to fork thread");
    } finally {
      setForking(false);
    }
  };

  const handleEditResend = async (messageIndex: number) => {
    if (!activeSession) return;
    const text = editingDraft.trim();
    if (!text) return;
    setEditingMsgIdx(null);
    setEditingDraft("");
    setErrorBanner(null);
    setSending(true);
    try {
      await editResendMessage(activeSession.session_id, {
        message_index: messageIndex,
        content: text,
        tier: modelTier,
      });
      await hydrateSession(activeSession.session_id);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to edit & resend");
    } finally {
      setSending(false);
    }
  };

  const handleUndoFile = async (path: string) => {
    if (!activeSession) return;
    try {
      const res = await undoAgentFile(activeSession.session_id, path);
      setTimeline((prev) => [
        ...prev,
        { kind: "system", id: `undo-file-${Date.now()}`, content: res.message },
      ]);
      await refreshDiff(activeSession.session_id);
      await refreshFiles();
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : `Failed to discard ${path}`);
    }
  };

  const handleCommit = async (message: string) => {
    if (!activeSession) return;
    setCommitting(true);
    try {
      const res = await commitAgentWorkspace(activeSession.session_id, message);
      setTimeline((prev) => [
        ...prev,
        {
          kind: "system",
          id: `commit-${Date.now()}`,
          content: `Committed ${res.commit_sha}: ${res.message}`,
        },
      ]);
      await syncSession(activeSession.session_id);
      await refreshDiff(activeSession.session_id);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Commit failed");
    } finally {
      setCommitting(false);
    }
  };

  const handleApproveAndExecutePlan = async () => {
    if (!activeSession) return;
    try {
      const updated = await patchAgentSession(activeSession.session_id, { mode: "code" });
      setActiveSession(updated);
      await refreshSessions();
      const activeSteps = planSteps.filter((s) => s.status !== "skipped");
      const checklistText =
        activeSteps.length > 0
          ? `\n\nFollow this approved checklist:\n${activeSteps
              .map((s, i) => `${i + 1}. [${s.status}] ${s.title}`)
              .join("\n")}`
          : "";
      await handleSend(
        `The plan above is approved. Switch to implementation and execute it step by step, then verify with tests.${checklistText}`
      );
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to start plan execution");
    }
  };

  const handleUpdatePlanSteps = async (steps: PlanStep[]) => {
    setPlanSteps(steps);
    if (!activeSession) return;
    try {
      const updated = await updateSessionPlan(activeSession.session_id, steps);
      setActiveSession(updated);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to update plan");
    }
  };

  const handleSendTerminalToAgent = (snippet: string) => {
    setPrompt((prev) => (prev.trim() ? `${prev.trim()}\n\n${snippet}` : snippet));
    requestAnimationFrame(() => textareaRef.current?.focus());
  };

  const handleSettingsSaved = (saved: RuntimeSettings) => {
    setHealth((prev) =>
      prev
        ? {
            ...prev,
            provider: saved.llm_provider,
            fast_model: saved.fast_model,
            reasoning_model: saved.reasoning_model,
          }
        : prev
    );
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
    setDefaultMode(mode);
    if (!activeSession) return;
    const updated = await patchAgentSession(activeSession.session_id, { mode });
    setActiveSession(updated);
    await refreshSessions();
  };

  const handleUpdateApproval = async (approval_mode: ApprovalMode) => {
    setDefaultApproval(approval_mode);
    if (!activeSession) return;
    const updated = await patchAgentSession(activeSession.session_id, { approval_mode });
    setActiveSession(updated);
    await refreshSessions();
  };

  const isRunning =
    activeSession?.status === "running" || activeSession?.status === "awaiting_approval";
  const activeModelName =
    modelTier === "fast"
      ? health?.fast_model || "MiniMax-M3.1-Flash"
      : health?.reasoning_model || "MiniMax-M4";

  const ctxTokens = activeSession?.context_tokens ?? 0;
  const maxCtxTokens = activeSession?.max_context_tokens ?? 64_000;
  const ctxPct = activeSession?.context_pct ?? 0;
  const cacheHitPct =
    activeSession && activeSession.total_tokens > 0
      ? Math.min(100, Math.round((activeSession.cached_tokens / activeSession.total_tokens) * 100))
      : 0;
  const ctxBarColor =
    ctxPct >= 85 ? "bg-[#a61c28]" : ctxPct >= 65 ? "bg-[#c4a97d]" : "bg-[#ccc8bf]";

  const paletteActions: PaletteActionItem[] = [
    {
      id: "act-new-thread",
      group: "Action",
      label: "New Thread",
      detail: "Start a fresh conversation in active workspace",
      icon: "plus",
      onSelect: () => void handleNewSession(false),
    },
    {
      id: "act-new-worktree",
      group: "Action",
      label: "New Isolated Worktree Thread",
      detail: "Branch a parallel Git worktree for safe edits",
      icon: "worktree",
      onSelect: () => void handleNewSession(true),
    },
    {
      id: "act-switch-ws",
      group: "Action",
      label: "Switch Workspace Repository",
      detail: workspaceName,
      icon: "workspace",
      onSelect: () => setWorkspacePickerOpen(true),
    },
    ...(activeSession
      ? [
          {
            id: "act-fork-thread",
            group: "Action" as const,
            label: "Fork Current Thread",
            detail: "Branch conversation to explore an alternative approach",
            icon: "fork" as const,
            onSelect: () => void handleForkSession(undefined, false),
          },
          {
            id: "act-fork-worktree",
            group: "Action" as const,
            label: "Fork Thread into Isolated Worktree",
            detail: "Clone history + dedicated Git branch",
            icon: "worktree" as const,
            onSelect: () => void handleForkSession(undefined, true),
          },
          {
            id: "act-compact",
            group: "Action" as const,
            label: "Compact Context",
            detail: `${Math.round(ctxTokens / 1000)}k / ${Math.round(maxCtxTokens / 1000)}k (${ctxPct}%)`,
            shortcut: "/compact",
            icon: "compact" as const,
            onSelect: () => void handleCompact(),
          },
          {
            id: "act-history",
            group: "Action" as const,
            label: "Open Checkpoint Timeline",
            detail: `${checkpoints.length} snapshots`,
            icon: "history" as const,
            onSelect: () => {
              setInspectorTab("history");
              void refreshCheckpoints(activeSession.session_id);
            },
          },
          {
            id: "act-revert",
            group: "Action" as const,
            label: "Revert Last Checkpoint",
            shortcut: "/undo",
            icon: "revert" as const,
            onSelect: () => void handleUndo(),
          },
          {
            id: "act-learn",
            group: "Action" as const,
            label: "Distill Skill from Thread",
            shortcut: "/learn",
            icon: "learn" as const,
            onSelect: () => void handleLearn(),
          },
        ]
      : []),
    {
      id: "act-toggle-plan",
      group: "Action",
      label:
        (activeSession?.mode || defaultMode) === "plan"
          ? "Switch to Code Mode"
          : "Switch to Plan Mode",
      detail: "Toggle read-only planning vs implementation",
      icon: "mode",
      onSelect: () =>
        void handleUpdateMode(
          (activeSession?.mode || defaultMode) === "plan" ? "code" : "plan"
        ),
    },
    {
      id: "act-toggle-notify",
      group: "Action",
      label: isNotificationsEnabled()
        ? "Disable Desktop Notifications"
        : "Enable Desktop Notifications",
      detail: "Alert on approvals & long-run completion",
      icon: "notify",
      onSelect: () => {
        const next = !isNotificationsEnabled();
        if (next) {
          void requestNotificationPermission();
        }
        setNotificationsEnabled(next);
        setTimeline((prev) => [
          ...prev,
          {
            kind: "system",
            id: `ntf-${Date.now()}`,
            content: next
              ? "Desktop notifications enabled."
              : "Desktop notifications disabled.",
          },
        ]);
      },
    },
    ...(onSwitchToArena
      ? [
          {
            id: "act-arena",
            group: "Action" as const,
            label: "Open Best-of-N Worktree Arena",
            detail: "Race two parallel isolated worktrees & merge the winner",
            icon: "worktree" as const,
            onSelect: () => onSwitchToArena(),
          },
        ]
      : []),
    {
      id: "act-terminal",
      group: "Action",
      label: "Open Interactive Workspace Shell",
      detail: `Run commands directly inside ${workspaceName}`,
      icon: "terminal",
      onSelect: () => setInspectorTab("terminal"),
    },
    {
      id: "act-extensions",
      group: "Action",
      label: "Open Extensions (PRISM.md · Skills · MCP)",
      icon: "extensions",
      onSelect: () => setExtensionsOpen(true),
    },
    {
      id: "act-settings",
      group: "Action",
      label: "Open Model & API Settings",
      icon: "settings",
      onSelect: () => setSettingsOpen(true),
    },
    {
      id: "act-wizard",
      group: "Action",
      label: "Open First-Time Setup Wizard",
      detail: "Verify provider key & fetch models",
      icon: "wizard",
      onSelect: () => setSetupWizardOpen(true),
    },
  ];

  return (
    <div className="flex h-screen flex-col overflow-hidden bg-[#0a0a0a] text-[#f5f3ee]">
      {/* Architectural 44px Top Bar (Givenchy Couture × Codex) */}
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

          {health && (
            <div className="hidden md:flex items-center gap-2.5 font-mono-code text-[11px] text-[#7a7670] truncate">
              <span className="text-[#32302c]">/</span>
              <button
                type="button"
                onClick={() => setWorkspacePickerOpen(true)}
                className="text-[#ccc8bf] transition hover:text-[#c4a97d]"
                title="Switch workspace repository"
              >
                {workspaceName}
              </button>
              <span className="rounded-[3px] border border-[#262421] bg-[#121211] px-1.5 py-0.5 text-[10px] uppercase tracking-wider text-[#858078]">
                {health.sandbox}
              </span>
            </div>
          )}
        </div>

        {/* Right Utility Controls (Minimal Top Bar) */}
        <div className="flex items-center gap-2">
          {activeSession && (
            <div className="relative hidden md:block">
              <button
                type="button"
                onClick={() => setContextPopoverOpen((v) => !v)}
                className="inline-flex items-center gap-2 rounded-[4px] border border-[#1f1e1c] bg-[#10100f] px-2 py-1 font-mono-code text-[11px] text-[#858078] transition hover:border-[#34312c] hover:text-[#f5f3ee]"
                title="Context window health, prompt cache hit rate & token usage"
              >
                <span className="h-1 w-9 overflow-hidden rounded-full bg-[#242320]">
                  <span
                    className={`block h-full transition-all ${ctxBarColor}`}
                    style={{ width: `${Math.max(4, Math.min(100, ctxPct))}%` }}
                  />
                </span>
                <span
                  className={
                    ctxPct >= 85
                      ? "text-[#d45b66]"
                      : ctxPct >= 65
                      ? "text-[#c4a97d]"
                      : "text-[#ccc8bf]"
                  }
                >
                  {ctxPct.toFixed(0)}%
                </span>
                <span className="text-[#2c2a26]">·</span>
                <span>{activeSession.total_tokens.toLocaleString()} tok</span>
                <span className="text-[#2c2a26]">·</span>
                <span className="text-[#c4a97d]">
                  ${activeSession.estimated_cost_usd.toFixed(4)}
                </span>
              </button>

              {contextPopoverOpen && (
                <div className="absolute right-0 top-full z-40 mt-1.5 w-64 rounded-[6px] border border-[#2c2a26] bg-[#0e0e0d] p-3.5 text-xs shadow-2xl space-y-3">
                  <div className="flex items-center justify-between">
                    <span className="font-mono-code text-[10px] uppercase tracking-[0.16em] text-[#c4a97d]">
                      Context & Telemetry
                    </span>
                    <button
                      type="button"
                      onClick={() => setContextPopoverOpen(false)}
                      className="text-[#59554f] hover:text-[#f5f3ee]"
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </div>

                  <div className="space-y-1.5">
                    <div className="flex items-center justify-between font-mono-code text-[11px]">
                      <span className="text-[#858078]">Context Window</span>
                      <span className="text-[#f5f3ee]">
                        {(ctxTokens / 1000).toFixed(1)}k / {(maxCtxTokens / 1000).toFixed(0)}k
                      </span>
                    </div>
                    <div className="h-1.5 w-full overflow-hidden rounded-full bg-[#1f1e1c]">
                      <div
                        className={`h-full transition-all ${ctxBarColor}`}
                        style={{ width: `${Math.max(2, Math.min(100, ctxPct))}%` }}
                      />
                    </div>
                  </div>

                  <div className="divide-y divide-[#1a1917] border-y border-[#1a1917] font-mono-code text-[11px]">
                    <div className="flex items-center justify-between py-1.5">
                      <span className="text-[#7a7670]">Prompt Cache</span>
                      <span className="text-[#6fae8a]">
                        {activeSession.cached_tokens.toLocaleString()} ({cacheHitPct}%)
                      </span>
                    </div>
                    <div className="flex items-center justify-between py-1.5">
                      <span className="text-[#7a7670]">Total Tokens</span>
                      <span className="text-[#ccc8bf]">
                        {activeSession.total_tokens.toLocaleString()}
                      </span>
                    </div>
                    <div className="flex items-center justify-between py-1.5">
                      <span className="text-[#7a7670]">Est. Cost</span>
                      <span className="text-[#c4a97d]">
                        ${activeSession.estimated_cost_usd.toFixed(4)}
                      </span>
                    </div>
                  </div>

                  <button
                    type="button"
                    disabled={compacting}
                    onClick={() => {
                      setContextPopoverOpen(false);
                      void handleCompact();
                    }}
                    className="flex w-full items-center justify-center gap-1.5 rounded-[4px] border border-[#2c2a26] bg-[#141312] py-1.5 font-mono-code text-[11px] text-[#ccc8bf] transition hover:border-[#c4a97d]/60 hover:text-[#f5f3ee] disabled:opacity-40"
                  >
                    <Minimize2 className="h-3 w-3" />
                    Compact Context Now
                  </button>
                </div>
              )}
            </div>
          )}

          <button
            type="button"
            onClick={() => setCommandPaletteOpen(true)}
            className="inline-flex items-center gap-1 rounded-[4px] border border-[#242320] bg-[#111110] px-2 py-1 font-mono-code text-[11px] text-[#9f9a91] transition hover:border-[#c4a97d]/60 hover:text-[#f5f3ee]"
            title="Command Palette (⌘K / Ctrl+K)"
          >
            <Command className="h-3 w-3" />
            <span>K</span>
          </button>

          <button
            type="button"
            onClick={() => setExtensionsOpen(true)}
            className="inline-flex items-center gap-1 rounded-[4px] border border-[#242320] bg-[#111110] px-2 py-1 text-[11px] text-[#9f9a91] transition hover:border-[#c4a97d]/60 hover:text-[#f5f3ee]"
            title="PRISM.md Memory, Skills & Live MCP Servers"
          >
            <Puzzle className="h-3 w-3" />
            <span className="hidden sm:inline">Extensions</span>
          </button>

          <button
            type="button"
            onClick={() => setSettingsOpen(true)}
            className="inline-flex items-center gap-1 rounded-[4px] border border-[#242320] bg-[#111110] px-2 py-1 text-[11px] text-[#9f9a91] transition hover:border-[#c4a97d]/60 hover:text-[#f5f3ee]"
            title="Model & API Settings"
          >
            <SettingsIcon className="h-3 w-3" />
            <span className="hidden sm:inline">Settings</span>
          </button>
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
          onOpenWorkspacePicker={() => setWorkspacePickerOpen(true)}
          onNewSession={() => void handleNewSession(false)}
          onNewWorktreeSession={() => void handleNewSession(true)}
          onSelectSession={(sid) => void hydrateSession(sid)}
          onRenameSession={handleRenameSession}
          onDeleteSession={handleDeleteSession}
          onSelectFile={(path) => void handleSelectFile(path, null)}
          onRefreshFiles={() => void refreshFiles()}
        />

        {/* Center Pane: Codex Editorial Thread Canvas */}
        <main className="flex flex-1 flex-col min-w-0 bg-[#0a0a0a]">
          {/* Isolated Git Worktree Banner */}
          {activeSession?.worktree_branch && (
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#2b2720] bg-[#12110e] px-5 py-2 text-xs">
              <div className="flex items-center gap-2 font-mono-code text-[11px]">
                <GitBranch className="h-3.5 w-3.5 text-[#c4a97d]" />
                <span className="text-[#c4a97d]">Isolated Worktree</span>
                <span className="text-[#e6e2da]">{activeSession.worktree_branch}</span>
              </div>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  disabled={mergingWorktree}
                  onClick={() => void handleMergeWorktree()}
                  className="inline-flex items-center gap-1 rounded-[4px] bg-[#f5f3ee] px-2.5 py-1 text-[11px] font-medium text-[#0a0a0a] transition hover:bg-[#e5e1d8] disabled:opacity-40"
                >
                  {mergingWorktree ? (
                    <Loader2 className="h-3 w-3 animate-spin" />
                  ) : (
                    <GitMerge className="h-3 w-3" />
                  )}
                  Merge to Main
                </button>
                <button
                  type="button"
                  disabled={removingWorktree}
                  onClick={() => void handleDiscardWorktree()}
                  className="inline-flex items-center gap-1 rounded-[4px] border border-[#a61c28]/45 bg-[#a61c28]/10 px-2 py-1 text-[11px] text-[#d45b66] transition hover:bg-[#a61c28]/20 disabled:opacity-40"
                >
                  <Trash2 className="h-3 w-3" />
                  Discard
                </button>
              </div>
            </div>
          )}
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
                    Type <code className="rounded bg-[#171614] px-1.5 py-0.5 font-mono-code text-xs text-[#c4a97d]">@</code> to reference files, paste screenshots with{" "}
                    <code className="rounded bg-[#171614] px-1.5 py-0.5 font-mono-code text-xs text-[#ccc8bf]">⌘V</code>, or click any{" "}
                    <code className="rounded bg-[#171614] px-1.5 py-0.5 font-mono-code text-xs text-[#c4a97d]">file:line</code> citation to inspect source directly.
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
                    if (item.content.startsWith("<research_handoff")) {
                      return <ResearchHandoffCard key={item.id} content={item.content} />;
                    }
                    const isEditingThis =
                      editingMsgIdx !== null && item.messageIndex === editingMsgIdx;
                    return (
                      <div
                        key={item.id}
                        className="group relative rounded-[6px] border border-[#242320] bg-[#141312] px-4 py-3 text-sm text-[#f5f3ee] space-y-2.5"
                      >
                        {item.images && item.images.length > 0 && (
                          <div className="flex flex-wrap gap-2">
                            {item.images.map((img, i) => (
                              /* eslint-disable-next-line @next/next/no-img-element */
                              <img
                                key={i}
                                src={img.data_url}
                                alt={img.name}
                                className="h-20 max-w-[180px] rounded-[4px] border border-[#2c2a26] object-cover"
                              />
                            ))}
                          </div>
                        )}
                        {isEditingThis && item.messageIndex !== undefined ? (
                          <div className="space-y-2">
                            <textarea
                              rows={3}
                              value={editingDraft}
                              onChange={(e) => setEditingDraft(e.target.value)}
                              className="w-full resize-none rounded-[4px] border border-[#c4a97d]/60 bg-[#0d0d0c] p-2.5 text-sm text-[#f5f3ee] outline-none"
                              autoFocus
                            />
                            <div className="flex items-center justify-end gap-2">
                              <button
                                type="button"
                                onClick={() => {
                                  setEditingMsgIdx(null);
                                  setEditingDraft("");
                                }}
                                className="rounded-[4px] border border-[#262421] bg-[#171614] px-2.5 py-1 text-[11px] text-[#aba69d] hover:text-[#f5f3ee]"
                              >
                                Cancel
                              </button>
                              <button
                                type="button"
                                disabled={!editingDraft.trim() || sending}
                                onClick={() => void handleEditResend(item.messageIndex!)}
                                className="rounded-[4px] bg-[#f5f3ee] px-3 py-1 text-[11px] font-medium text-[#0a0a0a] hover:bg-[#e5e1d8] disabled:opacity-40"
                              >
                                Save & Resend
                              </button>
                            </div>
                          </div>
                        ) : (
                          <>
                            {item.content && (
                              <div className="whitespace-pre-wrap leading-relaxed pr-16">
                                {item.content}
                              </div>
                            )}
                            {item.messageIndex !== undefined && !isRunning && (
                              <div className="absolute right-2.5 top-2 flex items-center gap-1 opacity-0 transition group-hover:opacity-100">
                                <button
                                  type="button"
                                  onClick={() => {
                                    setEditingMsgIdx(item.messageIndex!);
                                    setEditingDraft(item.content);
                                  }}
                                  className="inline-flex items-center gap-1 rounded-[3px] border border-[#262421] bg-[#111110] px-1.5 py-0.5 font-mono-code text-[10px] text-[#858078] transition hover:border-[#c4a97d]/60 hover:text-[#f5f3ee]"
                                  title="Edit prompt and re-run from here"
                                >
                                  <Pencil className="h-2.5 w-2.5" />
                                  Edit
                                </button>
                                <button
                                  type="button"
                                  disabled={forking}
                                  onClick={() =>
                                    void handleForkSession(item.turnEndIndex, false)
                                  }
                                  className="inline-flex items-center gap-1 rounded-[3px] border border-[#262421] bg-[#111110] px-1.5 py-0.5 font-mono-code text-[10px] text-[#858078] transition hover:border-[#c4a97d]/60 hover:text-[#c4a97d] disabled:opacity-40"
                                  title="Fork thread from this turn"
                                >
                                  <GitFork className="h-2.5 w-2.5" />
                                  Fork
                                </button>
                                <button
                                  type="button"
                                  disabled={forking}
                                  onClick={() =>
                                    void handleForkSession(item.turnEndIndex, true)
                                  }
                                  className="inline-flex items-center gap-0.5 rounded-[3px] border border-[#262421] bg-[#111110] px-1.5 py-0.5 font-mono-code text-[10px] text-[#858078] transition hover:border-[#c4a97d]/60 hover:text-[#c4a97d] disabled:opacity-40"
                                  title="Fork thread into an isolated Git worktree"
                                >
                                  <GitBranch className="h-2.5 w-2.5" />
                                </button>
                              </div>
                            )}
                          </>
                        )}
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
                        onOpenFile={(p) => void handleSelectFile(p, null)}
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
                            components={markdownComponents}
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
                          components={markdownComponents}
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

                {/* Plan Mode Spec-as-Contract: Approve & Execute CTA */}
                {activeSession?.mode === "plan" &&
                  !isRunning &&
                  timeline.some((t) => t.kind === "assistant") && (
                    <div className="flex flex-wrap items-center justify-between gap-3 rounded-[6px] border border-[#332e26] border-l-2 border-l-[#c4a97d] bg-[#131210] px-4 py-3">
                      <div className="space-y-0.5">
                        <div className="font-mono-code text-[10px] uppercase tracking-[0.16em] text-[#c4a97d]">
                          Plan Mode · Ready to Execute
                        </div>
                        <div className="text-xs text-[#ccc8bf]">
                          Approve this plan to switch to Code mode and implement changes.
                        </div>
                      </div>
                      <button
                        type="button"
                        onClick={() => void handleApproveAndExecutePlan()}
                        className="inline-flex items-center gap-1.5 rounded-[5px] bg-[#f5f3ee] px-3.5 py-1.5 text-xs font-medium text-[#0a0a0a] transition hover:bg-[#e5e1d8]"
                      >
                        <Play className="h-3 w-3 fill-current" />
                        Approve & Execute
                      </button>
                    </div>
                  )}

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

          {/* Floating Matte Obsidian Codex Composer with @file Popover & Image Paste */}
          <div className="border-t border-[#1b1a18] bg-[#0a0a0a] px-6 py-3.5">
            <div className="relative mx-auto max-w-3xl">
              {/* @file Autocomplete Popover */}
              {mentionRange && mentionMatches.length > 0 && (
                <div className="absolute bottom-full left-0 right-0 z-30 mb-2 overflow-hidden rounded-[6px] border border-[#2e2c28] bg-[#121211] shadow-2xl">
                  <div className="flex items-center justify-between border-b border-[#1f1e1c] px-3 py-1.5 font-mono-code text-[10px] uppercase tracking-[0.12em] text-[#7a7670]">
                    <span>Reference File (@{mentionRange.query})</span>
                    <span>↑↓ navigate · ↵ select · esc</span>
                  </div>
                  <div className="max-h-52 overflow-y-auto py-1">
                    {mentionMatches.map((entry, idx) => {
                      const active = idx === mentionIdx;
                      return (
                        <button
                          key={entry.path}
                          type="button"
                          onMouseDown={(e) => {
                            e.preventDefault();
                            applyMention(entry);
                          }}
                          className={`flex w-full items-center gap-2 px-3 py-1.5 text-left font-mono-code text-xs transition ${
                            active
                              ? "bg-[#1d1c19] text-[#f5f3ee]"
                              : "text-[#aba69d] hover:bg-[#171614]"
                          }`}
                        >
                          {entry.is_dir ? (
                            <Folder className="h-3.5 w-3.5 shrink-0 text-[#7a7670]" />
                          ) : (
                            <FileText
                              className={`h-3.5 w-3.5 shrink-0 ${
                                active ? "text-[#c4a97d]" : "text-[#59554f]"
                              }`}
                            />
                          )}
                          <span className="truncate">{entry.path}</span>
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}

              <div className="rounded-[8px] border border-[#282623] bg-[#121211] transition focus-within:border-[#49443c]">
                {/* Attached Image Thumbnails */}
                {attachedImages.length > 0 && (
                  <div className="flex flex-wrap gap-2 border-b border-[#1d1c1a] px-3 pt-2.5 pb-2">
                    {attachedImages.map((img, idx) => (
                      <div
                        key={idx}
                        className="group relative flex items-center gap-2 rounded-[5px] border border-[#2b2926] bg-[#181715] p-1 pr-2"
                      >
                        {/* eslint-disable-next-line @next/next/no-img-element */}
                        <img
                          src={img.data_url}
                          alt={img.name}
                          className="h-9 w-9 rounded-[3px] object-cover"
                        />
                        <span className="max-w-[110px] truncate font-mono-code text-[10px] text-[#ccc8bf]">
                          {img.name}
                        </span>
                        <button
                          type="button"
                          onClick={() =>
                            setAttachedImages((prev) => prev.filter((_, i) => i !== idx))
                          }
                          className="rounded p-0.5 text-[#7a7670] hover:bg-[#2a2824] hover:text-[#f5f3ee]"
                          title="Remove image"
                        >
                          <X className="h-3 w-3" />
                        </button>
                      </div>
                    ))}
                  </div>
                )}

                <textarea
                  ref={textareaRef}
                  rows={2}
                  value={prompt}
                  onChange={(e) => {
                    const v = e.target.value;
                    setPrompt(v);
                    updateMentionFromCursor(v, e.target.selectionStart ?? v.length);
                  }}
                  onClick={(e) =>
                    updateMentionFromCursor(
                      prompt,
                      (e.target as HTMLTextAreaElement).selectionStart ?? prompt.length
                    )
                  }
                  onPaste={handlePaste}
                  onKeyDown={(e) => {
                    if (mentionRange && mentionMatches.length > 0) {
                      if (e.key === "ArrowDown") {
                        e.preventDefault();
                        setMentionIdx((i) => (i + 1) % mentionMatches.length);
                        return;
                      }
                      if (e.key === "ArrowUp") {
                        e.preventDefault();
                        setMentionIdx(
                          (i) => (i - 1 + mentionMatches.length) % mentionMatches.length
                        );
                        return;
                      }
                      if (e.key === "Enter" || e.key === "Tab") {
                        e.preventDefault();
                        applyMention(mentionMatches[mentionIdx] || mentionMatches[0]);
                        return;
                      }
                      if (e.key === "Escape") {
                        e.preventDefault();
                        setMentionRange(null);
                        return;
                      }
                    }
                    if (e.key === "Enter" && !e.shiftKey) {
                      e.preventDefault();
                      void handleSend();
                    }
                  }}
                  placeholder={
                    isRunning
                      ? "Agent running — type to steer next step..."
                      : "Ask Prism... Type @ for files, ⌘V to paste images, or /diff /undo /compact"
                  }
                  className="w-full resize-none bg-transparent px-3.5 pt-3 pb-2 text-sm text-[#f5f3ee] outline-none placeholder:text-[#59554f]"
                />

                <div className="flex items-center justify-between gap-1.5 border-t border-[#1d1c1a] px-2.5 py-1.5">
                  <div className="flex flex-wrap items-center gap-1 font-mono-code text-[11px] text-[#7a7670] min-w-0">
                    <input
                      ref={fileInputRef}
                      type="file"
                      accept="image/*"
                      multiple
                      className="hidden"
                      onChange={(e) => {
                        if (e.target.files) ingestImageFiles(e.target.files);
                        e.target.value = "";
                      }}
                    />
                    <button
                      type="button"
                      onClick={() => fileInputRef.current?.click()}
                      className="inline-flex items-center justify-center rounded-[4px] border border-[#262421] bg-[#171614] p-1 text-[#9f9a91] transition hover:border-[#c4a97d]/50 hover:text-[#f5f3ee]"
                      title="Attach image (or paste with ⌘V)"
                    >
                      <ImagePlus className="h-3.5 w-3.5" />
                    </button>

                    <button
                      type="button"
                      onClick={() =>
                        setModelTier((t) => (t === "reasoning" ? "fast" : "reasoning"))
                      }
                      className="rounded-[4px] border border-[#262421] bg-[#171614] px-1.5 py-0.5 text-[#ccc8bf] transition hover:border-[#c4a97d]/50 hover:text-[#f5f3ee]"
                      title="Toggle reasoning / fast model tier"
                    >
                      {activeModelName}
                    </button>

                    <select
                      value={activeSession?.mode || defaultMode}
                      onChange={(e) => void handleUpdateMode(e.target.value as SessionMode)}
                      className="rounded-[4px] border border-[#262421] bg-[#171614] px-1 py-0.5 text-[11px] text-[#ccc8bf] outline-none hover:border-[#383530] focus:border-[#c4a97d]/60"
                      title="Agent Mode"
                    >
                      <option value="code">Code</option>
                      <option value="plan">Plan</option>
                      <option value="research">Research</option>
                    </select>

                    <select
                      value={activeSession?.approval_mode || defaultApproval}
                      onChange={(e) =>
                        void handleUpdateApproval(e.target.value as ApprovalMode)
                      }
                      className="rounded-[4px] border border-[#262421] bg-[#171614] px-1 py-0.5 text-[11px] text-[#ccc8bf] outline-none hover:border-[#383530] focus:border-[#c4a97d]/60"
                      title="Approval Policy"
                    >
                      <option value="suggest">Suggest</option>
                      <option value="auto-edit">Auto-Edit</option>
                      <option value="full-auto">Full-Auto</option>
                    </select>

                    {activeSession && (
                      <>
                        <button
                          type="button"
                          onClick={() => void handleCompact()}
                          disabled={compacting}
                          className="inline-flex items-center gap-1 rounded-[4px] border border-[#262421] bg-[#171614] px-1.5 py-0.5 text-[#9f9a91] transition hover:border-[#383530] hover:text-[#f5f3ee] disabled:opacity-40"
                          title="Compact conversation context"
                        >
                          <Minimize2 className="h-3 w-3" />
                          <span>Compact</span>
                        </button>

                        <button
                          type="button"
                          onClick={() => void handleUndo()}
                          disabled={undoing || !activeSession.active_checkpoint_id}
                          className="inline-flex items-center gap-1 rounded-[4px] border border-[#262421] bg-[#171614] px-1.5 py-0.5 text-[#9f9a91] transition hover:border-[#a61c28]/60 hover:text-[#d45b66] disabled:opacity-35"
                          title="Revert workspace to checkpoint"
                        >
                          <RotateCcw className="h-3 w-3" />
                          <span>Revert</span>
                        </button>

                        <button
                          type="button"
                          onClick={() => void handleLearn()}
                          disabled={learning || timeline.length === 0}
                          className="inline-flex items-center gap-1 rounded-[4px] border border-[#262421] bg-[#171614] px-1.5 py-0.5 text-[#9f9a91] transition hover:border-[#c4a97d]/60 hover:text-[#c4a97d] disabled:opacity-35"
                          title="Distill reusable workflow from this thread into .prism/skills (/learn)"
                        >
                          {learning ? (
                            <Loader2 className="h-3 w-3 animate-spin" />
                          ) : (
                            <BookOpen className="h-3 w-3" />
                          )}
                          <span>Learn</span>
                        </button>
                      </>
                    )}
                  </div>

                  <div className="flex items-center gap-1.5 shrink-0">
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
                      disabled={sending || (!prompt.trim() && attachedImages.length === 0)}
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
          sessionId={activeSession?.session_id}
          workspaceName={workspaceName}
          planSteps={planSteps}
          onUpdatePlanSteps={(steps) => void handleUpdatePlanSteps(steps)}
          subagents={subagents}
          tools={tools}
          mcpServers={mcpServers}
          diffText={diffText}
          diffFiles={diffFiles}
          checkpointId={activeSession?.active_checkpoint_id}
          diffLoading={diffLoading}
          undoing={undoing}
          committing={committing}
          generatingCommitMsg={generatingCommitMsg}
          creatingPR={creatingPR}
          onRefreshDiff={() => activeSession && void refreshDiff(activeSession.session_id)}
          onUndo={() => void handleUndo()}
          onUndoFile={(path) => void handleUndoFile(path)}
          onOpenFile={(path) => void handleSelectFile(path, null)}
          onCommit={(msg) => handleCommit(msg)}
          onGenerateCommitMessage={handleGenerateCommitMessage}
          onCreatePR={handleCreatePR}
          terminalLogs={terminalLogs}
          onClearTerminal={() => setTerminalLogs([])}
          onSendTerminalToAgent={handleSendTerminalToAgent}
          filePreview={filePreview}
          filePreviewLoading={filePreviewLoading}
          highlightLines={highlightLines}
          onCiteLines={handleCiteCodeLines}
          checkpoints={checkpoints}
          checkpointsLoading={checkpointsLoading}
          onRefreshCheckpoints={() =>
            activeSession && void refreshCheckpoints(activeSession.session_id)
          }
          onRestoreCheckpoint={(ckptId) => void handleUndo(ckptId)}
          traces={traces}
        />
      </div>

      <SettingsModal
        open={settingsOpen}
        onClose={() => setSettingsOpen(false)}
        onSaved={handleSettingsSaved}
      />

      <ExtensionsModal
        open={extensionsOpen}
        onClose={() => setExtensionsOpen(false)}
        onToolsChanged={() => void refreshTools()}
      />

      <WorkspaceModal
        open={workspacePickerOpen}
        onClose={() => setWorkspacePickerOpen(false)}
        onSwitched={(root, name) => void handleWorkspaceSwitched(root, name)}
      />

      <CommandPalette
        open={commandPaletteOpen}
        onClose={() => setCommandPaletteOpen(false)}
        actions={paletteActions}
        sessions={sessions}
        files={files}
        onSelectSession={(sid) => void hydrateSession(sid)}
        onSelectFile={(path) => void handleSelectFile(path, null)}
      />

      <SetupWizardModal
        open={setupWizardOpen}
        onClose={() => {
          if (typeof window !== "undefined") {
            window.sessionStorage.setItem("prism_setup_dismissed", "1");
          }
          setSetupWizardOpen(false);
        }}
        onCompleted={handleSettingsSaved}
      />
    </div>
  );
}

function ResearchHandoffCard({ content }: { content: string }) {
  const [open, setOpen] = useState(false);
  const topicMatch = /topic="([^"]+)"/.exec(content);
  const topic = topicMatch ? topicMatch[1] : "Deep Research Brief";
  return (
    <div className="rounded-[6px] border border-[#332e26] border-l-2 border-l-[#c4a97d] bg-[#131210] p-3.5 text-xs">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center justify-between gap-2 text-left"
      >
        <div className="space-y-0.5">
          <div className="font-mono-code text-[10px] uppercase tracking-[0.16em] text-[#c4a97d]">
            Grounded Research Brief Attached
          </div>
          <div className="font-medium text-[#f5f3ee]">{topic}</div>
        </div>
        <span className="font-mono-code text-[10px] text-[#7a7670]">
          {open ? "Hide" : "Inspect"}
        </span>
      </button>
      {open && (
        <pre className="mt-3 max-h-64 overflow-auto whitespace-pre-wrap border-t border-[#22211f] pt-2.5 font-mono-code text-[11px] text-[#aba69d]">
          {content}
        </pre>
      )}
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
  onOpenFile,
  onViewDiff,
}: {
  card: ToolTimelineCard;
  onOpenFile: (path: string) => void;
  onViewDiff: () => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const summary = formatToolSummary(card.tool, card.arguments);
  const filePathArg = typeof card.arguments.path === "string" ? card.arguments.path : null;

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

        {filePathArg && (
          <button
            type="button"
            onClick={() => onOpenFile(filePathArg)}
            className="rounded-[3px] border border-[#262421] bg-[#141312] px-1.5 py-0.5 font-mono-code text-[10px] text-[#aba69d] transition hover:border-[#c4a97d]/50 hover:text-[#f5f3ee] shrink-0"
          >
            Open
          </button>
        )}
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
