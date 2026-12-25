"use client";

import { useCallback, useEffect, useState } from "react";
import { ArrowUp, Check, Folder, FolderGit2, FolderOpen, Loader2, X } from "lucide-react";
import { browseDirectories, listWorkspaces, switchWorkspace } from "@/lib/api";
import type { BrowseResponse, WorkspacesResponse } from "@/lib/types";

interface WorkspaceModalProps {
  open: boolean;
  onClose: () => void;
  onSwitched: (workspaceRoot: string, workspaceName: string) => void;
}

export function WorkspaceModal({ open, onClose, onSwitched }: WorkspaceModalProps) {
  const [wsData, setWsData] = useState<WorkspacesResponse | null>(null);
  const [browse, setBrowse] = useState<BrowseResponse | null>(null);
  const [manualPath, setManualPath] = useState("");
  const [loading, setLoading] = useState(false);
  const [switching, setSwitching] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const loadBrowse = useCallback(async (dirPath?: string) => {
    try {
      const res = await browseDirectories(dirPath);
      setBrowse(res);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Unable to browse directory");
    }
  }, []);

  useEffect(() => {
    if (!open) return;
    setErrorMsg(null);
    setLoading(true);
    void Promise.all([listWorkspaces(), browseDirectories()])
      .then(([ws, br]) => {
        setWsData(ws);
        setManualPath(ws.active_workspace);
        setBrowse(br);
      })
      .catch((err) => {
        setErrorMsg(err instanceof Error ? err.message : "Failed to load workspaces");
      })
      .finally(() => setLoading(false));
  }, [open]);

  if (!open) return null;

  const handleSelectWorkspace = async (targetPath: string) => {
    if (!targetPath.trim()) return;
    setSwitching(true);
    setErrorMsg(null);
    try {
      const res = await switchWorkspace(targetPath.trim());
      onSwitched(res.workspace_root, res.workspace_name);
      onClose();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to switch workspace");
    } finally {
      setSwitching(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm">
      <div className="flex max-h-[84vh] w-full max-w-xl flex-col rounded-[8px] border border-[#2c2a26] bg-[#0e0e0d] shadow-2xl">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-[#1f1e1c] px-5 py-3.5">
          <div>
            <div className="font-mono-code text-[10px] uppercase tracking-[0.2em] text-[#c4a97d]">
              Multi-Repository Workspace
            </div>
            <h2 className="font-editorial text-lg font-normal text-[#f5f3ee]">
              Switch or Open Project
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded p-1 text-[#7a7670] transition hover:bg-[#1a1917] hover:text-[#f5f3ee]"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-5 space-y-5 text-xs">
          {errorMsg && (
            <div className="rounded-[5px] border border-[#a61c28]/50 bg-[#1a0d0f] px-3 py-2 text-[#e5a2a8]">
              {errorMsg}
            </div>
          )}

          {/* Direct Path Input */}
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void handleSelectWorkspace(manualPath);
            }}
            className="space-y-1.5"
          >
            <div className="font-mono-code text-[10px] uppercase tracking-[0.14em] text-[#7a7670]">
              Open Path Directly
            </div>
            <div className="flex gap-2">
              <input
                type="text"
                value={manualPath}
                onChange={(e) => setManualPath(e.target.value)}
                placeholder="/path/to/your/repository"
                className="flex-1 rounded-[5px] border border-[#262421] bg-[#0a0a0a] px-3 py-1.5 font-mono-code text-xs text-[#f5f3ee] outline-none placeholder:text-[#59554f] focus:border-[#c4a97d]/60"
              />
              <button
                type="submit"
                disabled={switching || !manualPath.trim()}
                className="inline-flex items-center gap-1.5 rounded-[5px] bg-[#f5f3ee] px-3.5 py-1.5 text-xs font-medium text-[#0a0a0a] transition hover:bg-[#e5e1d8] disabled:opacity-40"
              >
                {switching ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <FolderOpen className="h-3.5 w-3.5" />
                )}
                Open
              </button>
            </div>
          </form>

          {/* Recent Workspaces */}
          {loading ? (
            <div className="flex items-center justify-center gap-2 py-8 text-[#858078]">
              <Loader2 className="h-4 w-4 animate-spin text-[#c4a97d]" />
              Loading workspaces...
            </div>
          ) : (
            <>
              {wsData && wsData.workspaces.length > 0 && (
                <div className="space-y-2">
                  <div className="font-mono-code text-[10px] uppercase tracking-[0.14em] text-[#7a7670]">
                    Recent Workspaces
                  </div>
                  <div className="divide-y divide-[#1b1a18] rounded-[5px] border border-[#22211f] bg-[#0a0a0a]">
                    {wsData.workspaces.map((ws) => {
                      const isActive = ws.path === wsData.active_workspace;
                      return (
                        <button
                          key={ws.path}
                          type="button"
                          disabled={switching || !ws.exists}
                          onClick={() => void handleSelectWorkspace(ws.path)}
                          className="flex w-full items-center justify-between gap-3 px-3 py-2.5 text-left transition hover:bg-[#141312] disabled:opacity-40"
                        >
                          <div className="flex items-center gap-2.5 min-w-0">
                            {ws.is_git ? (
                              <FolderGit2 className="h-3.5 w-3.5 shrink-0 text-[#c4a97d]" />
                            ) : (
                              <Folder className="h-3.5 w-3.5 shrink-0 text-[#7a7670]" />
                            )}
                            <div className="min-w-0">
                              <div className="font-medium text-[#f5f3ee] truncate">{ws.name}</div>
                              <div className="font-mono-code text-[10px] text-[#59554f] truncate">
                                {ws.path}
                              </div>
                            </div>
                          </div>
                          {isActive ? (
                            <span className="inline-flex items-center gap-1 font-mono-code text-[10px] uppercase text-[#c4a97d] shrink-0">
                              <Check className="h-3 w-3" />
                              Active
                            </span>
                          ) : (
                            <span className="font-mono-code text-[10px] text-[#7a7670] shrink-0">
                              Switch
                            </span>
                          )}
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}

              {/* Local Directory Browser */}
              {browse && (
                <div className="space-y-2">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono-code text-[10px] uppercase tracking-[0.14em] text-[#7a7670] truncate">
                      Browse · {browse.current}
                    </span>
                    <div className="flex items-center gap-1.5 shrink-0">
                      {browse.parent && (
                        <button
                          type="button"
                          onClick={() => void loadBrowse(browse.parent || undefined)}
                          className="inline-flex items-center gap-1 rounded-[4px] border border-[#262421] bg-[#141312] px-2 py-0.5 font-mono-code text-[10px] text-[#aba69d] hover:text-[#f5f3ee]"
                        >
                          <ArrowUp className="h-3 w-3" />
                          Up
                        </button>
                      )}
                      <button
                        type="button"
                        disabled={switching}
                        onClick={() => void handleSelectWorkspace(browse.current)}
                        className="rounded-[4px] border border-[#c4a97d]/50 bg-[#1a1712] px-2 py-0.5 font-mono-code text-[10px] text-[#c4a97d] hover:bg-[#231e16]"
                      >
                        Open Current Folder
                      </button>
                    </div>
                  </div>
                  <div className="max-h-48 overflow-y-auto divide-y divide-[#1a1917] rounded-[5px] border border-[#22211f] bg-[#0a0a0a]">
                    {browse.directories.length === 0 ? (
                      <div className="py-6 text-center text-[#59554f]">No subfolders</div>
                    ) : (
                      browse.directories.map((d) => (
                        <div
                          key={d.path}
                          className="flex items-center justify-between px-3 py-1.5 hover:bg-[#141312]"
                        >
                          <button
                            type="button"
                            onClick={() => void loadBrowse(d.path)}
                            className="flex flex-1 items-center gap-2 min-w-0 text-left font-mono-code text-[11px] text-[#ccc8bf] hover:text-[#f5f3ee]"
                          >
                            {d.is_git ? (
                              <FolderGit2 className="h-3.5 w-3.5 shrink-0 text-[#c4a97d]" />
                            ) : (
                              <Folder className="h-3.5 w-3.5 shrink-0 text-[#59554f]" />
                            )}
                            <span className="truncate">{d.name}</span>
                          </button>
                          <button
                            type="button"
                            disabled={switching}
                            onClick={() => void handleSelectWorkspace(d.path)}
                            className="ml-2 rounded-[3px] border border-[#262421] bg-[#161513] px-2 py-0.5 font-mono-code text-[10px] text-[#aba69d] hover:border-[#c4a97d]/50 hover:text-[#f5f3ee]"
                          >
                            Open
                          </button>
                        </div>
                      ))
                    )}
                  </div>
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
