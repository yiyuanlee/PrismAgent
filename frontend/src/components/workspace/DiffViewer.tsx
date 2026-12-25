"use client";

import { useState } from "react";
import {
  ChevronDown,
  ChevronRight,
  GitCommitHorizontal,
  Loader2,
  RefreshCw,
  RotateCcw,
} from "lucide-react";
import type { DiffFileEntry } from "@/lib/types";

interface DiffViewerProps {
  diffText: string;
  diffFiles?: DiffFileEntry[];
  checkpointId?: string | null;
  loading?: boolean;
  undoing?: boolean;
  committing?: boolean;
  onRefresh?: () => void;
  onUndo?: () => void;
  onUndoFile?: (path: string) => void;
  onOpenFile?: (path: string) => void;
  onCommit?: (message: string) => Promise<void>;
}

export function DiffViewer({
  diffText,
  diffFiles = [],
  checkpointId,
  loading,
  undoing,
  committing,
  onRefresh,
  onUndo,
  onUndoFile,
  onOpenFile,
  onCommit,
}: DiffViewerProps) {
  const [commitMsg, setCommitMsg] = useState("");
  const [collapsedFiles, setCollapsedFiles] = useState<Record<string, boolean>>({});
  const [revertingFile, setRevertingFile] = useState<string | null>(null);

  const lines = diffText ? diffText.split("\n") : [];
  let totalAdded = 0;
  let totalRemoved = 0;
  if (diffFiles.length > 0) {
    for (const f of diffFiles) {
      totalAdded += f.added;
      totalRemoved += f.removed;
    }
  } else {
    for (const ln of lines) {
      if (ln.startsWith("+") && !ln.startsWith("+++")) totalAdded += 1;
      else if (ln.startsWith("-") && !ln.startsWith("---")) totalRemoved += 1;
    }
  }

  const hasChanges = diffFiles.length > 0 || diffText.trim().length > 0;

  const handleCommitSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!onCommit || !commitMsg.trim() || committing) return;
    const msg = commitMsg.trim();
    setCommitMsg("");
    await onCommit(msg);
  };

  return (
    <div className="flex h-full flex-col">
      {/* Top Toolbar */}
      <div className="flex items-center justify-between border-b border-[#1f1e1c] px-3.5 py-2 text-xs">
        <div className="flex items-center gap-2 min-w-0 font-mono-code text-[11px]">
          <span className="text-[#7a7670] truncate">
            {diffFiles.length > 0
              ? `${diffFiles.length} file${diffFiles.length > 1 ? "s" : ""}`
              : checkpointId || "No checkpoint"}
          </span>
          {(totalAdded > 0 || totalRemoved > 0) && (
            <span className="shrink-0">
              <span className="text-[#7ec89b]">+{totalAdded}</span>{" "}
              <span className="text-[#d45b66]">-{totalRemoved}</span>
            </span>
          )}
        </div>
        <div className="flex items-center gap-1.5 shrink-0">
          {onRefresh && (
            <button
              type="button"
              onClick={onRefresh}
              disabled={loading}
              className="inline-flex items-center gap-1 rounded-[4px] border border-[#262421] bg-[#141312] px-2 py-1 text-[11px] text-[#aba69d] transition hover:text-[#f5f3ee] disabled:opacity-50"
            >
              <RefreshCw className={`h-3 w-3 ${loading ? "animate-spin" : ""}`} />
              Refresh
            </button>
          )}
          {onUndo && checkpointId && hasChanges && (
            <button
              type="button"
              onClick={onUndo}
              disabled={undoing}
              className="inline-flex items-center gap-1 rounded-[4px] border border-[#a61c28]/45 bg-[#a61c28]/10 px-2 py-1 text-[11px] text-[#d45b66] transition hover:bg-[#a61c28]/20 disabled:opacity-50"
            >
              <RotateCcw className="h-3 w-3" />
              {undoing ? "Reverting..." : "Revert All"}
            </button>
          )}
        </div>
      </div>

      {/* Per-File Diff Cards or Raw Fallback */}
      <div className="flex-1 overflow-auto p-2.5 space-y-2.5 font-mono-code text-[11px] leading-5">
        {!hasChanges ? (
          <div className="flex h-44 flex-col items-center justify-center text-center text-xs text-[#59554f]">
            <div>Working tree matches checkpoint.</div>
          </div>
        ) : diffFiles.length > 0 ? (
          diffFiles.map((file) => {
            const isCollapsed = Boolean(collapsedFiles[file.path]);
            const fileLines = file.diff.split("\n");
            return (
              <div
                key={file.path}
                className="overflow-hidden rounded-[5px] border border-[#22211f] bg-[#090908]"
              >
                <div className="flex items-center justify-between gap-2 border-b border-[#1b1a18] bg-[#131211] px-2.5 py-1.5">
                  <button
                    type="button"
                    onClick={() =>
                      setCollapsedFiles((prev) => ({
                        ...prev,
                        [file.path]: !prev[file.path],
                      }))
                    }
                    className="flex flex-1 items-center gap-1.5 min-w-0 text-left"
                  >
                    {isCollapsed ? (
                      <ChevronRight className="h-3 w-3 shrink-0 text-[#7a7670]" />
                    ) : (
                      <ChevronDown className="h-3 w-3 shrink-0 text-[#7a7670]" />
                    )}
                    <span className="truncate text-[#e6e2da]">{file.path}</span>
                    <span className="shrink-0 text-[10px]">
                      <span className="text-[#7ec89b]">+{file.added}</span>{" "}
                      <span className="text-[#d45b66]">-{file.removed}</span>
                    </span>
                  </button>

                  <div className="flex items-center gap-1 shrink-0">
                    {onOpenFile && file.status !== "deleted" && (
                      <button
                        type="button"
                        onClick={() => onOpenFile(file.path)}
                        className="rounded-[3px] border border-[#262421] bg-[#181715] px-1.5 py-0.5 text-[10px] text-[#aba69d] hover:text-[#f5f3ee]"
                      >
                        Open
                      </button>
                    )}
                    {onUndoFile && (
                      <button
                        type="button"
                        disabled={revertingFile === file.path}
                        onClick={async () => {
                          setRevertingFile(file.path);
                          try {
                            await onUndoFile(file.path);
                          } finally {
                            setRevertingFile(null);
                          }
                        }}
                        className="rounded-[3px] border border-[#a61c28]/40 bg-[#a61c28]/10 px-1.5 py-0.5 text-[10px] text-[#d45b66] hover:bg-[#a61c28]/20 disabled:opacity-40"
                        title={`Discard changes in ${file.path}`}
                      >
                        {revertingFile === file.path ? "..." : "Discard"}
                      </button>
                    )}
                  </div>
                </div>

                {!isCollapsed && (
                  <div className="overflow-x-auto py-1">
                    {fileLines.map((line, idx) => (
                      <DiffLine key={idx} line={line} />
                    ))}
                  </div>
                )}
              </div>
            );
          })
        ) : (
          <div className="rounded-[5px] border border-[#1f1e1c] bg-[#090908] overflow-x-auto py-1">
            {lines.map((line, idx) => (
              <DiffLine key={idx} line={line} />
            ))}
          </div>
        )}
      </div>

      {/* One-Click Git Commit Footer */}
      {onCommit && hasChanges && (
        <form
          onSubmit={handleCommitSubmit}
          className="border-t border-[#1f1e1c] bg-[#0b0b0a] p-2.5 space-y-2"
        >
          <div className="flex items-center gap-1.5">
            <input
              type="text"
              value={commitMsg}
              onChange={(e) => setCommitMsg(e.target.value)}
              placeholder="Commit message (e.g. feat: fix auth timeout)..."
              className="flex-1 rounded-[4px] border border-[#262421] bg-[#131211] px-2.5 py-1.5 text-[11px] text-[#f5f3ee] outline-none placeholder:text-[#59554f] focus:border-[#c4a97d]/60"
            />
            <button
              type="submit"
              disabled={committing || !commitMsg.trim()}
              className="inline-flex items-center gap-1 rounded-[4px] bg-[#f5f3ee] px-2.5 py-1.5 text-[11px] font-medium text-[#0a0a0a] transition hover:bg-[#e5e1d8] disabled:bg-[#242320] disabled:text-[#59554f]"
            >
              {committing ? (
                <Loader2 className="h-3 w-3 animate-spin" />
              ) : (
                <GitCommitHorizontal className="h-3.5 w-3.5" />
              )}
              Commit
            </button>
          </div>
        </form>
      )}
    </div>
  );
}

function DiffLine({ line }: { line: string }) {
  let cls = "text-[#aba69d] px-2.5";
  if (line.startsWith("diff --git") || line.startsWith("+++") || line.startsWith("---")) {
    cls = "text-[#7a7670] px-2.5";
  } else if (line.startsWith("@@")) {
    cls = "bg-[#191713] text-[#c4a97d] px-2.5 py-0.5";
  } else if (line.startsWith("+")) {
    cls = "bg-[#0e1c14] text-[#8dc7a3] px-2.5";
  } else if (line.startsWith("-")) {
    cls = "bg-[#210f12] text-[#df7c85] px-2.5";
  }
  return <div className={`whitespace-pre ${cls}`}>{line || " "}</div>;
}
