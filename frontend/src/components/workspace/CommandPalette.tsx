"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import {
  Bell,
  BookOpen,
  FileText,
  FolderGit2,
  GitBranch,
  GitFork,
  History,
  KeyRound,
  MessageSquare,
  Minimize2,
  Plus,
  Puzzle,
  RotateCcw,
  Search,
  Settings,
  Sliders,
  Terminal,
} from "lucide-react";
import type { AgentSessionSummary, WorkspaceEntry } from "@/lib/types";

export interface PaletteActionItem {
  id: string;
  group: "Action" | "Thread" | "File";
  label: string;
  detail?: string;
  shortcut?: string;
  icon:
    | "plus"
    | "worktree"
    | "workspace"
    | "fork"
    | "compact"
    | "revert"
    | "learn"
    | "settings"
    | "extensions"
    | "history"
    | "terminal"
    | "notify"
    | "wizard"
    | "mode"
    | "thread"
    | "file";
  onSelect: () => void;
}

interface CommandPaletteProps {
  open: boolean;
  onClose: () => void;
  actions: PaletteActionItem[];
  sessions: AgentSessionSummary[];
  files: WorkspaceEntry[];
  onSelectSession: (sessionId: string) => void;
  onSelectFile: (path: string) => void;
}

function renderIcon(kind: PaletteActionItem["icon"], active: boolean) {
  const cls = `h-3.5 w-3.5 shrink-0 ${active ? "text-[#c4a97d]" : "text-[#6f6a63]"}`;
  switch (kind) {
    case "plus":
      return <Plus className={cls} />;
    case "worktree":
      return <GitBranch className={cls} />;
    case "workspace":
      return <FolderGit2 className={cls} />;
    case "fork":
      return <GitFork className={cls} />;
    case "compact":
      return <Minimize2 className={cls} />;
    case "revert":
      return <RotateCcw className={cls} />;
    case "learn":
      return <BookOpen className={cls} />;
    case "settings":
      return <Settings className={cls} />;
    case "extensions":
      return <Puzzle className={cls} />;
    case "history":
      return <History className={cls} />;
    case "terminal":
      return <Terminal className={cls} />;
    case "notify":
      return <Bell className={cls} />;
    case "wizard":
      return <KeyRound className={cls} />;
    case "mode":
      return <Sliders className={cls} />;
    case "thread":
      return <MessageSquare className={cls} />;
    case "file":
      return <FileText className={cls} />;
  }
}

export function CommandPalette({
  open,
  onClose,
  actions,
  sessions,
  files,
  onSelectSession,
  onSelectFile,
}: CommandPaletteProps) {
  const [query, setQuery] = useState("");
  const [activeIdx, setActiveIdx] = useState(0);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!open) return;
    setQuery("");
    setActiveIdx(0);
    requestAnimationFrame(() => inputRef.current?.focus());
  }, [open]);

  const items = useMemo<PaletteActionItem[]>(() => {
    const q = query.trim().toLowerCase();

    const matchedActions = actions.filter(
      (a) =>
        !q ||
        a.label.toLowerCase().includes(q) ||
        (a.detail && a.detail.toLowerCase().includes(q))
    );

    const matchedThreads: PaletteActionItem[] = sessions
      .filter(
        (s) =>
          !q ||
          s.title.toLowerCase().includes(q) ||
          (s.worktree_branch && s.worktree_branch.toLowerCase().includes(q))
      )
      .slice(0, q ? 8 : 5)
      .map((s) => ({
        id: `thread-${s.session_id}`,
        group: "Thread",
        label: s.title,
        detail: s.worktree_branch ? `${s.mode} · ${s.worktree_branch}` : `${s.mode} · ${s.status}`,
        icon: "thread",
        onSelect: () => onSelectSession(s.session_id),
      }));

    const matchedFiles: PaletteActionItem[] = files
      .filter(
        (f) =>
          !f.is_dir &&
          (q
            ? f.path.toLowerCase().includes(q) || f.name.toLowerCase().includes(q)
            : false)
      )
      .slice(0, 8)
      .map((f) => ({
        id: `file-${f.path}`,
        group: "File",
        label: f.name,
        detail: f.path,
        icon: "file",
        onSelect: () => onSelectFile(f.path),
      }));

    return [...matchedActions, ...matchedThreads, ...matchedFiles];
  }, [actions, files, onSelectFile, onSelectSession, query, sessions]);

  useEffect(() => {
    setActiveIdx(0);
  }, [query]);

  if (!open) return null;

  const execute = (item: PaletteActionItem | undefined) => {
    if (!item) return;
    onClose();
    item.onSelect();
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center bg-black/75 px-4 pt-[12vh] backdrop-blur-sm"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="w-full max-w-xl overflow-hidden rounded-[8px] border border-[#2c2a26] bg-[#0e0e0d] shadow-2xl">
        {/* Search Input Bar */}
        <div className="flex items-center gap-2.5 border-b border-[#1f1e1c] px-4 py-3">
          <Search className="h-4 w-4 shrink-0 text-[#c4a97d]" />
          <input
            ref={inputRef}
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Escape") {
                e.preventDefault();
                onClose();
                return;
              }
              if (e.key === "ArrowDown" && items.length > 0) {
                e.preventDefault();
                setActiveIdx((i) => (i + 1) % items.length);
                return;
              }
              if (e.key === "ArrowUp" && items.length > 0) {
                e.preventDefault();
                setActiveIdx((i) => (i - 1 + items.length) % items.length);
                return;
              }
              if (e.key === "Enter" && items.length > 0) {
                e.preventDefault();
                execute(items[activeIdx] || items[0]);
              }
            }}
            placeholder="Type a command, thread title, or filename..."
            className="w-full bg-transparent text-sm text-[#f5f3ee] outline-none placeholder:text-[#59554f]"
          />
          <kbd className="rounded-[3px] border border-[#262421] bg-[#141312] px-1.5 py-0.5 font-mono-code text-[10px] text-[#7a7670]">
            ESC
          </kbd>
        </div>

        {/* Result List */}
        <div className="max-h-[360px] overflow-y-auto py-1.5">
          {items.length === 0 ? (
            <div className="px-4 py-10 text-center text-xs text-[#59554f]">
              No matching commands, threads, or files.
            </div>
          ) : (
            items.map((item, idx) => {
              const active = idx === activeIdx;
              const prevGroup = idx > 0 ? items[idx - 1].group : null;
              const showGroupHeader = item.group !== prevGroup;
              return (
                <div key={item.id}>
                  {showGroupHeader && (
                    <div className="px-4 pt-2 pb-1 font-mono-code text-[10px] uppercase tracking-[0.16em] text-[#6a655e]">
                      {item.group}s
                    </div>
                  )}
                  <button
                    type="button"
                    onMouseEnter={() => setActiveIdx(idx)}
                    onClick={() => execute(item)}
                    className={`flex w-full items-center justify-between gap-3 px-4 py-2 text-left text-xs transition ${
                      active
                        ? "bg-[#1a1815] text-[#f5f3ee]"
                        : "text-[#bbb6ad] hover:bg-[#141312]"
                    }`}
                  >
                    <div className="flex items-center gap-2.5 min-w-0">
                      {renderIcon(item.icon, active)}
                      <span className="truncate font-medium">{item.label}</span>
                      {item.detail && (
                        <span className="truncate font-mono-code text-[11px] text-[#6f6a63]">
                          {item.detail}
                        </span>
                      )}
                    </div>
                    {item.shortcut && (
                      <kbd className="shrink-0 rounded-[3px] border border-[#262421] bg-[#121211] px-1.5 py-0.5 font-mono-code text-[10px] text-[#858078]">
                        {item.shortcut}
                      </kbd>
                    )}
                  </button>
                </div>
              );
            })
          )}
        </div>

        {/* Footer */}
        <div className="flex items-center justify-between border-t border-[#1f1e1c] bg-[#0a0a0a] px-4 py-2 font-mono-code text-[10px] text-[#59554f]">
          <span>↑↓ Navigate · ↵ Run · Esc Close</span>
          <span>PRISM COMMAND PALETTE</span>
        </div>
      </div>
    </div>
  );
}
