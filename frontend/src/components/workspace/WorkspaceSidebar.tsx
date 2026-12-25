"use client";

import { useState } from "react";
import { FileText, Folder, GitBranch, Plus, RefreshCw, Search } from "lucide-react";
import type { AgentSessionStatus, AgentSessionSummary, WorkspaceEntry } from "@/lib/types";

interface WorkspaceSidebarProps {
  sessions: AgentSessionSummary[];
  activeSessionId: string | null;
  workspaceName: string;
  files: WorkspaceEntry[];
  selectedFilePath: string | null;
  onNewSession: () => void;
  onNewWorktreeSession: () => void;
  onSelectSession: (sessionId: string) => void;
  onSelectFile: (path: string) => void;
  onRefreshFiles: () => void;
}

const STATUS_INDICATOR: Record<AgentSessionStatus, string> = {
  idle: "bg-[#6fae8a]",
  running: "bg-[#c4a97d] animate-pulse",
  awaiting_approval: "bg-[#d45b66] animate-pulse",
  cancelled: "bg-[#59554f]",
  failed: "bg-[#a61c28]",
};

export function WorkspaceSidebar({
  sessions,
  activeSessionId,
  workspaceName,
  files,
  selectedFilePath,
  onNewSession,
  onNewWorktreeSession,
  onSelectSession,
  onSelectFile,
  onRefreshFiles,
}: WorkspaceSidebarProps) {
  const [tab, setTab] = useState<"sessions" | "files">("sessions");
  const [fileFilter, setFileFilter] = useState("");

  const filteredFiles = fileFilter.trim()
    ? files.filter((f) => f.path.toLowerCase().includes(fileFilter.toLowerCase()))
    : files;

  return (
    <aside className="hidden lg:flex w-60 shrink-0 flex-col border-r border-[#1f1e1c] bg-[#0d0d0c]">
      {/* Minimal underline tab bar */}
      <div className="flex items-center border-b border-[#1f1e1c] px-3">
        <button
          type="button"
          onClick={() => setTab("sessions")}
          className={`relative py-2.5 pr-4 text-[11px] font-medium uppercase tracking-[0.12em] transition ${
            tab === "sessions" ? "text-[#f5f3ee]" : "text-[#7a7670] hover:text-[#ccc8bf]"
          }`}
        >
          Threads
          <span className="ml-1.5 font-mono-code text-[10px] text-[#59554f]">
            {sessions.length}
          </span>
          {tab === "sessions" && (
            <span className="absolute bottom-0 left-0 right-4 h-[1px] bg-[#f5f3ee]" />
          )}
        </button>
        <button
          type="button"
          onClick={() => setTab("files")}
          className={`relative py-2.5 px-2 text-[11px] font-medium uppercase tracking-[0.12em] transition ${
            tab === "files" ? "text-[#f5f3ee]" : "text-[#7a7670] hover:text-[#ccc8bf]"
          }`}
        >
          Files
          {tab === "files" && (
            <span className="absolute bottom-0 left-2 right-2 h-[1px] bg-[#f5f3ee]" />
          )}
        </button>
      </div>

      {tab === "sessions" ? (
        <div className="flex flex-1 flex-col overflow-hidden p-3">
          {/* Primary + Isolated Worktree CTAs */}
          <div className="grid grid-cols-1 gap-1.5">
            <button
              type="button"
              onClick={onNewSession}
              className="flex items-center justify-center gap-1.5 rounded-[5px] bg-[#f5f3ee] px-3 py-2 text-xs font-medium tracking-wide text-[#0a0a0a] transition hover:bg-[#e5e1d8]"
            >
              <Plus className="h-3.5 w-3.5 stroke-[2.2]" />
              New Thread
            </button>
            <button
              type="button"
              onClick={onNewWorktreeSession}
              className="flex items-center justify-center gap-1.5 rounded-[5px] border border-[#2c2a26] bg-[#141312] px-3 py-1.5 text-[11px] font-medium text-[#c4a97d] transition hover:border-[#c4a97d]/60 hover:text-[#f5f3ee]"
              title="Spawn an isolated Git worktree branch for parallel conflict-free coding"
            >
              <GitBranch className="h-3 w-3" />
              New Worktree Thread
            </button>
          </div>

          <div className="mt-3.5 flex-1 space-y-0.5 overflow-y-auto pr-0.5">
            {sessions.length === 0 ? (
              <div className="py-10 text-center text-xs text-[#59554f]">No threads yet</div>
            ) : (
              sessions.map((s) => {
                const isActive = s.session_id === activeSessionId;
                return (
                  <button
                    key={s.session_id}
                    type="button"
                    onClick={() => onSelectSession(s.session_id)}
                    className={`group relative w-full rounded-[5px] px-2.5 py-2 text-left transition ${
                      isActive
                        ? "bg-[#171614] text-[#f5f3ee]"
                        : "text-[#9f9a91] hover:bg-[#131211] hover:text-[#e6e2da]"
                    }`}
                  >
                    {isActive && (
                      <span className="absolute bottom-1.5 left-0 top-1.5 w-[2px] bg-[#c4a97d]" />
                    )}
                    <div className="flex items-center gap-2">
                      <span
                        className={`h-1.5 w-1.5 rounded-full shrink-0 ${
                          STATUS_INDICATOR[s.status] || STATUS_INDICATOR.idle
                        }`}
                      />
                      <span className="truncate text-xs font-medium">
                        {s.title || s.session_id}
                      </span>
                    </div>
                    <div className="mt-1 flex items-center justify-between gap-1 pl-3.5 font-mono-code text-[10px] text-[#59554f]">
                      <span className="truncate">
                        {s.worktree_branch ? (
                          <span className="text-[#c4a97d]">WT · {s.mode}</span>
                        ) : s.source_research_id ? (
                          <span className="text-[#8dc7a3]">RES · {s.mode}</span>
                        ) : (
                          s.mode
                        )}
                      </span>
                      <span className="shrink-0">{s.approval_mode}</span>
                    </div>
                  </button>
                );
              })
            )}
          </div>
        </div>
      ) : (
        <div className="flex flex-1 flex-col overflow-hidden p-3">
          <div className="flex items-center justify-between pb-2.5">
            <span className="truncate font-mono-code text-[11px] uppercase tracking-[0.08em] text-[#ccc8bf]">
              {workspaceName || "Workspace"}
            </span>
            <button
              type="button"
              onClick={onRefreshFiles}
              className="rounded p-1 text-[#7a7670] transition hover:bg-[#1a1917] hover:text-[#f5f3ee]"
              title="Refresh workspace files"
            >
              <RefreshCw className="h-3 w-3" />
            </button>
          </div>

          <div className="relative mb-2.5">
            <Search className="pointer-events-none absolute left-2.5 top-2 h-3 w-3 text-[#59554f]" />
            <input
              type="text"
              value={fileFilter}
              onChange={(e) => setFileFilter(e.target.value)}
              placeholder="Filter files..."
              className="w-full rounded-[5px] border border-[#22211f] bg-[#121211] py-1.5 pl-7 pr-2.5 text-xs text-[#e6e2da] outline-none placeholder:text-[#59554f] focus:border-[#44403a]"
            />
          </div>

          <div className="flex-1 overflow-y-auto space-y-0.5 font-mono-code text-[11px]">
            {filteredFiles.map((entry) => {
              const isSelected = !entry.is_dir && entry.path === selectedFilePath;
              return (
                <button
                  key={entry.path}
                  type="button"
                  disabled={entry.is_dir}
                  onClick={() => !entry.is_dir && onSelectFile(entry.path)}
                  style={{ paddingLeft: `${Math.min(entry.depth, 5) * 11 + 8}px` }}
                  className={`flex w-full items-center gap-1.5 rounded-[4px] py-1 pr-2 text-left transition ${
                    entry.is_dir
                      ? "cursor-default text-[#6f6a63]"
                      : isSelected
                      ? "bg-[#1c1b18] text-[#f5f3ee]"
                      : "text-[#aba69d] hover:bg-[#141312] hover:text-[#f5f3ee]"
                  }`}
                >
                  {entry.is_dir ? (
                    <Folder className="h-3 w-3 shrink-0 text-[#59554f]" />
                  ) : (
                    <FileText
                      className={`h-3 w-3 shrink-0 ${
                        isSelected ? "text-[#c4a97d]" : "text-[#6f6a63]"
                      }`}
                    />
                  )}
                  <span className="truncate">{entry.name}</span>
                </button>
              );
            })}
          </div>
        </div>
      )}
    </aside>
  );
}
