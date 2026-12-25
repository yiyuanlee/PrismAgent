"use client";

import { useEffect, useRef } from "react";
import { Check, Circle, Loader2, Trash2, X } from "lucide-react";
import type {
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

export type InspectorTab = "plan" | "diff" | "terminal" | "preview" | "traces";

export interface LineRange {
  start: number;
  end: number;
}

interface InspectorPaneProps {
  activeTab: InspectorTab;
  onTabChange: (tab: InspectorTab) => void;
  planSteps: PlanStep[];
  subagents: SubagentActivity[];
  tools: ToolMetadata[];
  mcpServers: string[];
  diffText: string;
  diffFiles?: DiffFileEntry[];
  checkpointId?: string | null;
  diffLoading: boolean;
  undoing: boolean;
  committing?: boolean;
  onRefreshDiff: () => void;
  onUndo: () => void;
  onUndoFile?: (path: string) => void;
  onOpenFile?: (path: string) => void;
  onCommit?: (message: string) => Promise<void>;
  terminalLogs: TerminalChunk[];
  onClearTerminal: () => void;
  filePreview: WorkspaceFileContent | null;
  filePreviewLoading: boolean;
  highlightLines?: LineRange | null;
  traces: TracesResponse | null;
}

export function InspectorPane({
  activeTab,
  onTabChange,
  planSteps,
  subagents,
  tools,
  mcpServers,
  diffText,
  diffFiles,
  checkpointId,
  diffLoading,
  undoing,
  committing,
  onRefreshDiff,
  onUndo,
  onUndoFile,
  onOpenFile,
  onCommit,
  terminalLogs,
  onClearTerminal,
  filePreview,
  filePreviewLoading,
  highlightLines,
  traces,
}: InspectorPaneProps) {
  const lineRefs = useRef<Record<number, HTMLDivElement | null>>({});

  // Smooth-scroll to highlighted line whenever Code tab / file / line target changes
  useEffect(() => {
    if (activeTab !== "preview" || !highlightLines || !filePreview) return;
    const el = lineRefs.current[highlightLines.start];
    if (el) {
      el.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  }, [activeTab, filePreview, highlightLines]);

  const tabs: { id: InspectorTab; label: string; count?: number }[] = [
    { id: "plan", label: "Plan", count: planSteps.length || undefined },
    { id: "diff", label: "Diff" },
    { id: "terminal", label: "Terminal", count: terminalLogs.length || undefined },
    { id: "preview", label: "Code" },
    { id: "traces", label: "Traces" },
  ];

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
            {/* Execution Checklist */}
            <section className="space-y-2.5">
              <div className="text-[10px] font-medium uppercase tracking-[0.16em] text-[#7a7670]">
                Execution Plan
              </div>
              {planSteps.length === 0 ? (
                <div className="rounded-[5px] border border-dashed border-[#242320] p-4 text-xs text-[#59554f]">
                  Multi-step checklists will appear here automatically.
                </div>
              ) : (
                <div className="divide-y divide-[#1b1a18] rounded-[5px] border border-[#1f1e1c] bg-[#0a0a0a]">
                  {planSteps.map((st, idx) => (
                    <div
                      key={idx}
                      className={`flex items-start gap-2.5 px-3 py-2.5 text-xs ${
                        st.status === "in_progress"
                          ? "bg-[#151412] text-[#f5f3ee]"
                          : st.status === "done"
                          ? "text-[#858078]"
                          : "text-[#aba69d]"
                      }`}
                    >
                      <StepIcon status={st.status} />
                      <span className="flex-1 leading-relaxed">{st.title}</span>
                    </div>
                  ))}
                </div>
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
            onRefresh={onRefreshDiff}
            onUndo={onUndo}
            onUndoFile={onUndoFile}
            onOpenFile={onOpenFile}
            onCommit={onCommit}
          />
        )}

        {activeTab === "terminal" && (
          <div className="flex h-full flex-col">
            <div className="flex items-center justify-between border-b border-[#1f1e1c] px-3.5 py-2 text-xs">
              <span className="font-mono-code text-[11px] text-[#7a7670]">Sandbox Output</span>
              <button
                type="button"
                onClick={onClearTerminal}
                className="inline-flex items-center gap-1 rounded-[4px] border border-[#262421] bg-[#141312] px-2 py-1 text-[11px] text-[#858078] transition hover:text-[#f5f3ee]"
              >
                <Trash2 className="h-3 w-3" />
                Clear
              </button>
            </div>
            <div className="flex-1 overflow-auto bg-[#070707] p-3 font-mono-code text-[11px] leading-5 space-y-0.5">
              {terminalLogs.length === 0 ? (
                <div className="text-[#59554f]">No command output yet.</div>
              ) : (
                terminalLogs.map((chunk) => (
                  <div
                    key={chunk.id}
                    className={`whitespace-pre-wrap break-all ${
                      chunk.stream === "stderr"
                        ? "text-[#d45b66]"
                        : chunk.stream === "system"
                        ? "text-[#c4a97d]"
                        : "text-[#ccc8bf]"
                    }`}
                  >
                    {chunk.text}
                  </div>
                ))
              )}
            </div>
          </div>
        )}

        {activeTab === "preview" && (
          <div className="flex h-full flex-col">
            <div className="flex items-center justify-between gap-2 border-b border-[#1f1e1c] px-3.5 py-2 text-xs">
              <span className="truncate font-mono-code text-[11px] text-[#e6e2da]">
                {filePreview ? filePreview.path : "No file selected"}
              </span>
              <div className="flex items-center gap-2 shrink-0">
                {highlightLines && (
                  <span className="rounded-[3px] border border-[#c4a97d]/40 bg-[#c4a97d]/10 px-1.5 py-0.5 font-mono-code text-[10px] text-[#c4a97d]">
                    L{highlightLines.start}
                    {highlightLines.end > highlightLines.start ? `-${highlightLines.end}` : ""}
                  </span>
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
                  Click any file in the Files tree or any <code className="text-[#c4a97d]">file.py:line</code> reference in chat to inspect.
                </div>
              ) : (
                <pre className="text-[#ccc8bf] whitespace-pre">
                  {filePreview.content.split("\n").map((line, i) => {
                    const lineNo = i + 1;
                    const isHighlighted =
                      highlightLines !== null &&
                      highlightLines !== undefined &&
                      lineNo >= highlightLines.start &&
                      lineNo <= highlightLines.end;
                    return (
                      <div
                        key={lineNo}
                        ref={(el) => {
                          lineRefs.current[lineNo] = el;
                        }}
                        className={`flex px-2 ${
                          isHighlighted
                            ? "border-l-2 border-[#c4a97d] bg-[#c4a97d]/12 text-[#f5f3ee]"
                            : "border-l-2 border-transparent hover:bg-[#141312]"
                        }`}
                      >
                        <span
                          className={`w-9 shrink-0 select-none pr-3 text-right ${
                            isHighlighted ? "text-[#c4a97d] font-semibold" : "text-[#47443f]"
                          }`}
                        >
                          {lineNo}
                        </span>
                        <span>{line}</span>
                      </div>
                    );
                  })}
                </pre>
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
    return <Check className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#6fae8a]" />;
  }
  if (status === "in_progress") {
    return <Loader2 className="mt-0.5 h-3.5 w-3.5 shrink-0 animate-spin text-[#c4a97d]" />;
  }
  if (status === "failed") {
    return <X className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#d45b66]" />;
  }
  return <Circle className="mt-0.5 h-3 w-3 shrink-0 text-[#47443f]" />;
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
