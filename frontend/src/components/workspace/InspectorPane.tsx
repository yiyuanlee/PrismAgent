"use client";

import { useEffect, useRef, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  AtSign,
  Check,
  Circle,
  Loader2,
  MinusCircle,
  Plus,
  RefreshCw,
  RotateCcw,
  Trash2,
  X,
} from "lucide-react";
import type {
  CheckpointRecord,
  DiffFileEntry,
  PlanStep,
  SubagentActivity,
  TerminalChunk,
  ToolMetadata,
  TracesResponse,
  WorkspaceFileContent,
} from "@/lib/types";
import { TracePanel } from "../TracePanel";
import { DiffViewer } from "./DiffViewer";
import { InteractiveTerminal } from "./InteractiveTerminal";
import { highlightCodeLine } from "./syntaxHighlight";

export type InspectorTab = "plan" | "diff" | "terminal" | "preview" | "history" | "traces";

export interface LineRange {
  start: number;
  end: number;
}

interface InspectorPaneProps {
  activeTab: InspectorTab;
  onTabChange: (tab: InspectorTab) => void;
  sessionId?: string | null;
  workspaceName?: string;
  planSteps: PlanStep[];
  onUpdatePlanSteps?: (steps: PlanStep[]) => void;
  subagents: SubagentActivity[];
  tools: ToolMetadata[];
  mcpServers: string[];
  diffText: string;
  diffFiles?: DiffFileEntry[];
  checkpointId?: string | null;
  diffLoading: boolean;
  undoing: boolean;
  committing?: boolean;
  generatingCommitMsg?: boolean;
  creatingPR?: boolean;
  onRefreshDiff: () => void;
  onUndo: () => void;
  onUndoFile?: (path: string) => void;
  onOpenFile?: (path: string) => void;
  onCommit?: (message: string) => Promise<void>;
  onGenerateCommitMessage?: () => Promise<string | null>;
  onCreatePR?: (title: string, body: string) => Promise<void>;
  terminalLogs: TerminalChunk[];
  onClearTerminal: () => void;
  onSendTerminalToAgent?: (snippet: string) => void;
  filePreview: WorkspaceFileContent | null;
  filePreviewLoading: boolean;
  highlightLines?: LineRange | null;
  onCiteLines?: (path: string, range: LineRange) => void;
  checkpoints?: CheckpointRecord[];
  checkpointsLoading?: boolean;
  onRefreshCheckpoints?: () => void;
  onRestoreCheckpoint?: (checkpointId: string) => void;
  traces: TracesResponse | null;
}

export function InspectorPane({
  activeTab,
  onTabChange,
  sessionId,
  workspaceName = "Workspace",
  planSteps,
  onUpdatePlanSteps,
  subagents,
  tools,
  mcpServers,
  diffText,
  diffFiles,
  checkpointId,
  diffLoading,
  undoing,
  committing,
  generatingCommitMsg,
  creatingPR,
  onRefreshDiff,
  onUndo,
  onUndoFile,
  onOpenFile,
  onCommit,
  onGenerateCommitMessage,
  onCreatePR,
  terminalLogs,
  onClearTerminal,
  onSendTerminalToAgent,
  filePreview,
  filePreviewLoading,
  highlightLines,
  onCiteLines,
  checkpoints = [],
  checkpointsLoading = false,
  onRefreshCheckpoints,
  onRestoreCheckpoint,
  traces,
}: InspectorPaneProps) {
  const lineRefs = useRef<Record<number, HTMLDivElement | null>>({});
  const [selectedRange, setSelectedRange] = useState<LineRange | null>(null);
  const anchorLineRef = useRef<number | null>(null);
  const [newStepTitle, setNewStepTitle] = useState("");
  const [editingStepIdx, setEditingStepIdx] = useState<number | null>(null);
  const [editingStepText, setEditingStepText] = useState("");

  // Sync external highlight jump into selection
  useEffect(() => {
    setSelectedRange(highlightLines || null);
    anchorLineRef.current = highlightLines?.start ?? null;
  }, [highlightLines, filePreview?.path]);

  // Smooth-scroll to highlighted line whenever Code tab / file / line target changes
  useEffect(() => {
    if (activeTab !== "preview" || !highlightLines || !filePreview) return;
    const el = lineRefs.current[highlightLines.start];
    if (el) {
      el.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  }, [activeTab, filePreview, highlightLines]);

  const handleLineClick = (lineNo: number, shiftKey: boolean) => {
    if (shiftKey && anchorLineRef.current !== null) {
      const a = anchorLineRef.current;
      setSelectedRange({ start: Math.min(a, lineNo), end: Math.max(a, lineNo) });
    } else {
      anchorLineRef.current = lineNo;
      setSelectedRange({ start: lineNo, end: lineNo });
    }
  };

  const tabs: { id: InspectorTab; label: string; count?: number }[] = [
    { id: "plan", label: "Plan", count: planSteps.length || undefined },
    { id: "diff", label: "Diff" },
    { id: "terminal", label: "Term", count: terminalLogs.length || undefined },
    { id: "preview", label: "Code" },
    { id: "history", label: "History", count: checkpoints.length || undefined },
    { id: "traces", label: "Traces" },
  ];

  const activeRange = selectedRange || highlightLines || null;

  return (
    <aside className="hidden xl:flex w-[400px] shrink-0 flex-col border-l border-[#1f1e1c] bg-[#0d0d0c]">
      {/* Minimal underline tab strip */}
      <div className="flex items-center gap-1 border-b border-[#1f1e1c] px-3 overflow-x-auto">
        {tabs.map((t) => {
          const active = activeTab === t.id;
          return (
            <button
              key={t.id}
              type="button"
              onClick={() => onTabChange(t.id)}
              className={`relative py-2.5 px-2 text-[11px] font-medium uppercase tracking-[0.11em] whitespace-nowrap transition ${
                active ? "text-[#f5f3ee]" : "text-[#7a7670] hover:text-[#ccc8bf]"
              }`}
            >
              {t.label}
              {t.count !== undefined && t.count > 0 && (
                <span className="ml-1 font-mono-code text-[10px] text-[#59554f]">{t.count}</span>
              )}
              {active && <span className="absolute bottom-0 left-2 right-2 h-[1px] bg-[#f5f3ee]" />}
            </button>
          );
        })}
      </div>

      {/* Tab Body */}
      <div className="flex-1 overflow-hidden">
        {activeTab === "plan" && (
          <div className="h-full overflow-y-auto p-4 space-y-6">
            {/* Editable Execution Checklist */}
            <section className="space-y-2.5">
              <div className="flex items-center justify-between">
                <span className="text-[10px] font-medium uppercase tracking-[0.16em] text-[#7a7670]">
                  Execution Plan
                </span>
                {planSteps.length > 0 && (
                  <span className="font-mono-code text-[10px] text-[#c4a97d]">
                    {planSteps.filter((s) => s.status === "done").length}/{planSteps.length} done
                  </span>
                )}
              </div>

              {planSteps.length > 0 && (
                <div className="h-[2px] w-full overflow-hidden rounded-full bg-[#1f1e1c]">
                  <div
                    className="h-full bg-[#c4a97d] transition-all"
                    style={{
                      width: `${Math.round(
                        (planSteps.filter((s) => s.status === "done").length /
                          Math.max(1, planSteps.length)) *
                          100
                      )}%`,
                    }}
                  />
                </div>
              )}

              {planSteps.length === 0 ? (
                <div className="rounded-[5px] border border-dashed border-[#242320] p-4 text-xs text-[#59554f]">
                  Multi-step checklists appear here automatically — or add your own steps below.
                </div>
              ) : (
                <div className="divide-y divide-[#1b1a18] rounded-[5px] border border-[#1f1e1c] bg-[#0a0a0a]">
                  {planSteps.map((st, idx) => {
                    const isEditing = editingStepIdx === idx;
                    const cycleStatus = () => {
                      if (!onUpdatePlanSteps) return;
                      const nextStatus: PlanStep["status"] =
                        st.status === "pending"
                          ? "done"
                          : st.status === "done"
                          ? "skipped"
                          : "pending";
                      onUpdatePlanSteps(
                        planSteps.map((s, i) => (i === idx ? { ...s, status: nextStatus } : s))
                      );
                    };
                    const moveStep = (delta: number) => {
                      if (!onUpdatePlanSteps) return;
                      const target = idx + delta;
                      if (target < 0 || target >= planSteps.length) return;
                      const copy = [...planSteps];
                      const [moved] = copy.splice(idx, 1);
                      copy.splice(target, 0, moved);
                      onUpdatePlanSteps(copy);
                    };
                    const removeStep = () => {
                      if (!onUpdatePlanSteps) return;
                      onUpdatePlanSteps(planSteps.filter((_, i) => i !== idx));
                    };
                    const commitStepEdit = () => {
                      if (!onUpdatePlanSteps) return;
                      const trimmed = editingStepText.trim();
                      if (trimmed) {
                        onUpdatePlanSteps(
                          planSteps.map((s, i) => (i === idx ? { ...s, title: trimmed } : s))
                        );
                      }
                      setEditingStepIdx(null);
                      setEditingStepText("");
                    };

                    return (
                      <div
                        key={idx}
                        className={`group flex items-start gap-2 px-3 py-2 text-xs ${
                          st.status === "in_progress"
                            ? "bg-[#151412] text-[#f5f3ee]"
                            : st.status === "done"
                            ? "text-[#858078]"
                            : st.status === "skipped"
                            ? "text-[#59554f] line-through"
                            : "text-[#aba69d]"
                        }`}
                      >
                        <button
                          type="button"
                          onClick={cycleStatus}
                          disabled={!onUpdatePlanSteps}
                          title="Click to cycle status (pending / done / skipped)"
                          className="shrink-0 mt-0.5 disabled:cursor-default"
                        >
                          <StepIcon status={st.status} />
                        </button>

                        {isEditing ? (
                          <input
                            type="text"
                            value={editingStepText}
                            autoFocus
                            onChange={(e) => setEditingStepText(e.target.value)}
                            onBlur={commitStepEdit}
                            onKeyDown={(e) => {
                              if (e.key === "Enter") commitStepEdit();
                              if (e.key === "Escape") {
                                setEditingStepIdx(null);
                                setEditingStepText("");
                              }
                            }}
                            className="flex-1 rounded-[3px] border border-[#c4a97d]/60 bg-[#141312] px-1.5 py-0.5 text-xs text-[#f5f3ee] outline-none"
                          />
                        ) : (
                          <span
                            onClick={() => {
                              if (!onUpdatePlanSteps) return;
                              setEditingStepIdx(idx);
                              setEditingStepText(st.title);
                            }}
                            className="flex-1 leading-relaxed cursor-text hover:text-[#f5f3ee]"
                            title="Click to edit step"
                          >
                            {st.title}
                          </span>
                        )}

                        {onUpdatePlanSteps && !isEditing && (
                          <div className="flex items-center gap-0.5 opacity-0 transition group-hover:opacity-100 shrink-0">
                            <button
                              type="button"
                              onClick={() => moveStep(-1)}
                              disabled={idx === 0}
                              className="rounded p-0.5 text-[#59554f] hover:text-[#f5f3ee] disabled:opacity-25"
                              title="Move up"
                            >
                              <ArrowUp className="h-3 w-3" />
                            </button>
                            <button
                              type="button"
                              onClick={() => moveStep(1)}
                              disabled={idx === planSteps.length - 1}
                              className="rounded p-0.5 text-[#59554f] hover:text-[#f5f3ee] disabled:opacity-25"
                              title="Move down"
                            >
                              <ArrowDown className="h-3 w-3" />
                            </button>
                            <button
                              type="button"
                              onClick={removeStep}
                              className="rounded p-0.5 text-[#59554f] hover:text-[#d45b66]"
                              title="Delete step"
                            >
                              <Trash2 className="h-3 w-3" />
                            </button>
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}

              {onUpdatePlanSteps && sessionId && (
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    const trimmed = newStepTitle.trim();
                    if (!trimmed) return;
                    onUpdatePlanSteps([...planSteps, { title: trimmed, status: "pending" }]);
                    setNewStepTitle("");
                  }}
                  className="flex items-center gap-1.5"
                >
                  <input
                    type="text"
                    value={newStepTitle}
                    onChange={(e) => setNewStepTitle(e.target.value)}
                    placeholder="Add plan step..."
                    className="flex-1 rounded-[4px] border border-[#22211f] bg-[#111110] px-2.5 py-1.5 text-xs text-[#f5f3ee] outline-none placeholder:text-[#59554f] focus:border-[#c4a97d]/60"
                  />
                  <button
                    type="submit"
                    disabled={!newStepTitle.trim()}
                    className="inline-flex items-center gap-1 rounded-[4px] border border-[#2c2a26] bg-[#151412] px-2 py-1.5 font-mono-code text-[10px] text-[#c4a97d] transition hover:border-[#c4a97d] hover:text-[#f5f3ee] disabled:opacity-35"
                  >
                    <Plus className="h-3 w-3" />
                    Add
                  </button>
                </form>
              )}
            </section>

            {/* Subagent Activity */}
            {subagents.length > 0 && (
              <section className="space-y-2.5">
                <div className="text-[10px] font-medium uppercase tracking-[0.16em] text-[#7a7670]">
                  Subagents · {subagents.length}
                </div>
                <div className="space-y-2">
                  {subagents.map((sa) => (
                    <div
                      key={sa.subagent_id}
                      className="rounded-[5px] border border-[#22211f] bg-[#111110] p-3 text-xs space-y-1"
                    >
                      <div className="flex items-center justify-between">
                        <span className="font-medium text-[#e6e2da]">{sa.role}</span>
                        <span className="font-mono-code text-[10px] text-[#c4a97d]">
                          {sa.status}
                        </span>
                      </div>
                      {sa.summary && (
                        <div className="line-clamp-3 text-[11px] text-[#858078]">{sa.summary}</div>
                      )}
                    </div>
                  ))}
                </div>
              </section>
            )}

            {/* Mounted Tools Catalog */}
            <section className="space-y-2.5">
              <div className="flex items-center justify-between text-[10px] font-medium uppercase tracking-[0.16em] text-[#7a7670]">
                <span>Tools · {tools.length}</span>
                {mcpServers.length > 0 && (
                  <span className="font-mono-code text-[10px] text-[#c4a97d]">
                    MCP: {mcpServers.join(", ")}
                  </span>
                )}
              </div>
              <div className="divide-y divide-[#1a1917] rounded-[5px] border border-[#1f1e1c] bg-[#0a0a0a]">
                {tools.map((tool) => (
                  <div
                    key={tool.name}
                    className="flex items-center justify-between px-3 py-1.5 text-[11px]"
                  >
                    <span className="font-mono-code text-[#ccc8bf]">{tool.name}</span>
                    <div className="flex items-center gap-2">
                      <RiskTag risk={tool.risk_level} />
                      <span className="font-mono-code text-[10px] text-[#59554f]">
                        {tool.source}
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            </section>
          </div>
        )}

        {activeTab === "diff" && (
          <DiffViewer
            diffText={diffText}
            diffFiles={diffFiles}
            checkpointId={checkpointId}
            loading={diffLoading}
            undoing={undoing}
            committing={committing}
            generatingCommitMsg={generatingCommitMsg}
            creatingPR={creatingPR}
            onRefresh={onRefreshDiff}
            onUndo={onUndo}
            onUndoFile={onUndoFile}
            onOpenFile={onOpenFile}
            onCommit={onCommit}
            onGenerateCommitMessage={onGenerateCommitMessage}
            onCreatePR={onCreatePR}
          />
        )}

        {activeTab === "terminal" && (
          <InteractiveTerminal
            sessionId={sessionId}
            workspaceName={workspaceName}
            agentLogs={terminalLogs}
            onClearAgentLogs={onClearTerminal}
            onSendToAgent={(snippet) => onSendTerminalToAgent?.(snippet)}
          />
        )}

        {activeTab === "preview" && (
          <div className="flex h-full flex-col">
            <div className="flex items-center justify-between gap-2 border-b border-[#1f1e1c] px-3 py-2 text-xs">
              <span className="truncate font-mono-code text-[11px] text-[#e6e2da]">
                {filePreview ? filePreview.path : "No file selected"}
              </span>
              <div className="flex items-center gap-1.5 shrink-0">
                {filePreview && activeRange && onCiteLines && (
                  <button
                    type="button"
                    onClick={() => onCiteLines(filePreview.path, activeRange)}
                    className="inline-flex items-center gap-1 rounded-[3px] border border-[#c4a97d]/50 bg-[#1a1712] px-1.5 py-0.5 font-mono-code text-[10px] text-[#c4a97d] transition hover:bg-[#241f17] hover:text-[#f5f3ee]"
                    title="Insert selected line reference into prompt composer"
                  >
                    <AtSign className="h-2.5 w-2.5" />
                    Cite L{activeRange.start}
                    {activeRange.end > activeRange.start ? `-${activeRange.end}` : ""}
                  </button>
                )}
                {filePreview && (
                  <span className="font-mono-code text-[10px] text-[#59554f]">
                    {(filePreview.size_bytes / 1024).toFixed(1)} KB
                  </span>
                )}
              </div>
            </div>
            <div className="flex-1 overflow-auto bg-[#080808] py-2 font-mono-code text-[11px] leading-5">
              {filePreviewLoading ? (
                <div className="flex items-center gap-2 px-3.5 py-3 text-[#858078]">
                  <Loader2 className="h-3.5 w-3.5 animate-spin text-[#c4a97d]" />
                  Loading...
                </div>
              ) : !filePreview ? (
                <div className="py-12 px-4 text-center text-xs text-[#59554f]">
                  Click any file in Files or any{" "}
                  <code className="text-[#c4a97d]">file.py:line</code> reference in chat. Click or
                  Shift-click line numbers to cite into prompt.
                </div>
              ) : (
                <pre className="whitespace-pre">
                  {filePreview.content.split("\n").map((line, i) => {
                    const lineNo = i + 1;
                    const isHighlighted =
                      activeRange !== null &&
                      lineNo >= activeRange.start &&
                      lineNo <= activeRange.end;
                    return (
                      <div
                        key={lineNo}
                        ref={(el) => {
                          lineRefs.current[lineNo] = el;
                        }}
                        className={`flex px-2 ${
                          isHighlighted
                            ? "border-l-2 border-[#c4a97d] bg-[#c4a97d]/12"
                            : "border-l-2 border-transparent hover:bg-[#141312]"
                        }`}
                      >
                        <button
                          type="button"
                          onClick={(e) => handleLineClick(lineNo, e.shiftKey)}
                          title="Click to select line, Shift-click to select range"
                          className={`w-9 shrink-0 select-none pr-3 text-right cursor-pointer ${
                            isHighlighted
                              ? "text-[#c4a97d] font-semibold"
                              : "text-[#47443f] hover:text-[#9f9a91]"
                          }`}
                        >
                          {lineNo}
                        </button>
                        <span>{highlightCodeLine(line, filePreview.path)}</span>
                      </div>
                    );
                  })}
                </pre>
              )}
            </div>
          </div>
        )}

        {activeTab === "history" && (
          <div className="flex h-full flex-col">
            <div className="flex items-center justify-between border-b border-[#1f1e1c] px-3.5 py-2 text-xs">
              <span className="font-mono-code text-[11px] text-[#7a7670]">
                Checkpoint Timeline
              </span>
              {onRefreshCheckpoints && (
                <button
                  type="button"
                  onClick={onRefreshCheckpoints}
                  disabled={checkpointsLoading}
                  className="inline-flex items-center gap-1 rounded-[4px] border border-[#262421] bg-[#141312] px-2 py-1 text-[11px] text-[#858078] transition hover:text-[#f5f3ee] disabled:opacity-40"
                >
                  <RefreshCw className={`h-3 w-3 ${checkpointsLoading ? "animate-spin" : ""}`} />
                  Refresh
                </button>
              )}
            </div>
            <div className="flex-1 overflow-y-auto p-3.5">
              {checkpointsLoading && checkpoints.length === 0 ? (
                <div className="flex items-center gap-2 py-6 text-xs text-[#858078]">
                  <Loader2 className="h-3.5 w-3.5 animate-spin text-[#c4a97d]" />
                  Loading checkpoints...
                </div>
              ) : checkpoints.length === 0 ? (
                <div className="rounded-[5px] border border-dashed border-[#242320] p-4 text-xs text-[#59554f]">
                  Non-invasive Git snapshots are captured automatically before each turn.
                </div>
              ) : (
                <div className="relative space-y-2.5 pl-4 before:absolute before:top-2 before:bottom-2 before:left-[5px] before:w-[1px] before:bg-[#242320]">
                  {checkpoints.map((cp) => {
                    const isActive = Boolean(cp.is_active || cp.checkpoint_id === checkpointId);
                    const timeStr = (() => {
                      try {
                        return new Date(cp.created_at).toLocaleTimeString([], {
                          hour: "2-digit",
                          minute: "2-digit",
                          second: "2-digit",
                        });
                      } catch {
                        return cp.created_at;
                      }
                    })();
                    return (
                      <div
                        key={cp.checkpoint_id}
                        className={`relative rounded-[5px] border px-3 py-2.5 text-xs transition ${
                          isActive
                            ? "border-[#3a3328] bg-[#151411]"
                            : "border-[#1f1e1c] bg-[#0a0a0a] hover:border-[#2c2a26]"
                        }`}
                      >
                        <span
                          className={`absolute -left-[15px] top-3.5 h-2 w-2 rounded-full border ${
                            isActive
                              ? "border-[#c4a97d] bg-[#c4a97d]"
                              : "border-[#47443f] bg-[#0d0d0c]"
                          }`}
                        />
                        <div className="flex items-start justify-between gap-2">
                          <div className="min-w-0 space-y-1">
                            <div className="flex items-center gap-1.5 font-mono-code text-[10px]">
                              <span className={isActive ? "text-[#c4a97d]" : "text-[#858078]"}>
                                {cp.checkpoint_id}
                              </span>
                              {cp.backend === "git_tree" && (
                                <span className="text-[#59554f]">
                                  {cp.ref_value.slice(0, 7)}
                                </span>
                              )}
                              {isActive && (
                                <span className="rounded-[3px] border border-[#c4a97d]/40 bg-[#1c1913] px-1 py-0 text-[9px] uppercase tracking-wider text-[#c4a97d]">
                                  Active
                                </span>
                              )}
                            </div>
                            <div className="text-[11px] leading-snug text-[#e6e2da] break-words">
                              {cp.label || "Workspace snapshot"}
                            </div>
                            <div className="font-mono-code text-[10px] text-[#59554f]">
                              {timeStr} · {cp.backend}
                            </div>
                          </div>
                          {onRestoreCheckpoint && (
                            <button
                              type="button"
                              disabled={undoing}
                              onClick={() => onRestoreCheckpoint(cp.checkpoint_id)}
                              className="inline-flex shrink-0 items-center gap-1 rounded-[4px] border border-[#262421] bg-[#141312] px-2 py-1 font-mono-code text-[10px] text-[#aba69d] transition hover:border-[#a61c28]/60 hover:text-[#d45b66] disabled:opacity-40"
                              title={`Restore workspace files to ${cp.checkpoint_id}`}
                            >
                              <RotateCcw className="h-2.5 w-2.5" />
                              Restore
                            </button>
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          </div>
        )}

        {activeTab === "traces" && (
          <div className="h-full overflow-y-auto p-3.5">
            <TracePanel traces={traces} />
          </div>
        )}
      </div>
    </aside>
  );
}

function StepIcon({ status }: { status: PlanStep["status"] }) {
  if (status === "done") {
    return <Check className="h-3.5 w-3.5 shrink-0 text-[#6fae8a]" />;
  }
  if (status === "in_progress") {
    return <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-[#c4a97d]" />;
  }
  if (status === "skipped") {
    return <MinusCircle className="h-3.5 w-3.5 shrink-0 text-[#59554f]" />;
  }
  if (status === "failed") {
    return <X className="h-3.5 w-3.5 shrink-0 text-[#d45b66]" />;
  }
  return <Circle className="h-3 w-3 shrink-0 text-[#47443f]" />;
}

function RiskTag({ risk }: { risk: ToolMetadata["risk_level"] }) {
  const styles: Record<string, string> = {
    read: "text-[#858078]",
    write: "text-[#c4a97d]",
    exec: "text-[#d45b66]",
    network: "text-[#aba69d]",
  };
  return (
    <span className={`font-mono-code text-[10px] uppercase tracking-wider ${styles[risk] || ""}`}>
      {risk}
    </span>
  );
}
