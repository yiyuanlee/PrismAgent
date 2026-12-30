"use client";

import { useCallback, useEffect, useState } from "react";
import {
  ArrowRight,
  Check,
  ExternalLink,
  GitBranch,
  GitMerge,
  Loader2,
  Play,
  Plus,
  RefreshCw,
  Trash2,
  Trophy,
  X,
} from "lucide-react";
import {
  deleteArenaRun,
  getArenaDetail,
  getHealth,
  listArenaRuns,
  pickArenaWinner,
  startArenaRun,
  verifyArenaRun,
} from "@/lib/api";
import type { ArenaCandidateDetail, ArenaRunDetail, ArenaRunSummary } from "@/lib/types";

interface ArenaDashboardProps {
  onSwitchToWorkspace: (sessionId?: string) => void;
  onSwitchToResearch: () => void;
}

export function ArenaDashboard({
  onSwitchToWorkspace,
  onSwitchToResearch,
}: ArenaDashboardProps) {
  const [workspaceName, setWorkspaceName] = useState("Workspace");
  const [runs, setRuns] = useState<ArenaRunSummary[]>([]);
  const [activeArena, setActiveArena] = useState<ArenaRunDetail | null>(null);
  const [creating, setCreating] = useState(false);
  const [verifying, setVerifying] = useState(false);
  const [pickingId, setPickingId] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // New Arena form state
  const [prompt, setPrompt] = useState("");
  const [verifyCmd, setVerifyCmd] = useState("pytest -q");
  const [candALabel, setCandALabel] = useState("Candidate A · Reasoning");
  const [candATier, setCandATier] = useState<"reasoning" | "fast">("reasoning");
  const [candAHint, setCandAHint] = useState(
    "Prioritize minimal, conservative, well-tested changes."
  );
  const [candBLabel, setCandBLabel] = useState("Candidate B · Alternative");
  const [candBTier, setCandBTier] = useState<"reasoning" | "fast">("fast");
  const [candBHint, setCandBHint] = useState(
    "Explore a cleaner alternative architecture or refactor."
  );
  const [liveVerifyCmd, setLiveVerifyCmd] = useState("");

  const refreshList = useCallback(async () => {
    try {
      const list = await listArenaRuns(20);
      setRuns(list);
    } catch {
      // ignore if offline
    }
  }, []);

  const loadArena = useCallback(async (arenaId: string) => {
    setErrorMsg(null);
    try {
      const detail = await getArenaDetail(arenaId);
      setActiveArena(detail);
      setLiveVerifyCmd(detail.verify_command || "pytest -q");
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to load arena run");
    }
  }, []);

  useEffect(() => {
    const boot = async () => {
      try {
        const h = await getHealth();
        const parts = h.workspace.split("/").filter(Boolean);
        setWorkspaceName(parts[parts.length - 1] || h.workspace);
      } catch {
        // ignore
      }
      await refreshList();
    };
    void boot();
  }, [refreshList]);

  // Auto-poll while arena candidates are actively running
  useEffect(() => {
    if (!activeArena || activeArena.status !== "running") return;
    const timer = window.setInterval(() => {
      void loadArena(activeArena.arena_id);
    }, 2500);
    return () => window.clearInterval(timer);
  }, [activeArena, loadArena]);

  const handleLaunch = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!prompt.trim()) return;
    setCreating(true);
    setErrorMsg(null);
    try {
      const created = await startArenaRun({
        prompt: prompt.trim(),
        verify_command: verifyCmd.trim(),
        candidates: [
          { label: candALabel.trim() || "Candidate A", tier: candATier, extra_instruction: candAHint },
          { label: candBLabel.trim() || "Candidate B", tier: candBTier, extra_instruction: candBHint },
        ],
      });
      setActiveArena(created);
      setLiveVerifyCmd(created.verify_command || "pytest -q");
      setPrompt("");
      await refreshList();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to start arena");
    } finally {
      setCreating(false);
    }
  };

  const handleVerify = async () => {
    if (!activeArena || !liveVerifyCmd.trim()) return;
    setVerifying(true);
    setErrorMsg(null);
    try {
      const updated = await verifyArenaRun(activeArena.arena_id, liveVerifyCmd.trim());
      setActiveArena(updated);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Verification failed");
    } finally {
      setVerifying(false);
    }
  };

  const handlePickWinner = async (sessionId: string) => {
    if (!activeArena) return;
    setPickingId(sessionId);
    setErrorMsg(null);
    try {
      await pickArenaWinner(activeArena.arena_id, {
        winner_session_id: sessionId,
        cleanup_losers: true,
      });
      await Promise.all([loadArena(activeArena.arena_id), refreshList()]);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to merge winning worktree");
    } finally {
      setPickingId(null);
    }
  };

  const handleDeleteArena = async (arenaId: string) => {
    try {
      await deleteArenaRun(arenaId);
      if (activeArena?.arena_id === arenaId) {
        setActiveArena(null);
      }
      await refreshList();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to delete arena run");
    }
  };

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
            <button
              type="button"
              onClick={() => onSwitchToWorkspace()}
              className="py-3 text-[#7a7670] transition hover:text-[#f5f3ee]"
            >
              Workspace
            </button>
            <button
              type="button"
              onClick={onSwitchToResearch}
              className="py-3 text-[#7a7670] transition hover:text-[#f5f3ee]"
            >
              Research
            </button>
            <span className="relative py-3 font-medium text-[#f5f3ee]">
              Arena
              <span className="absolute bottom-0 left-0 right-0 h-[1px] bg-[#f5f3ee]" />
            </span>
          </nav>

          <div className="hidden md:flex items-center gap-2 font-mono-code text-[11px] text-[#7a7670] truncate">
            <span className="text-[#32302c]">/</span>
            <span className="text-[#ccc8bf]">{workspaceName}</span>
            <span className="rounded-[3px] border border-[#2c2822] bg-[#141310] px-1.5 py-0.5 text-[10px] uppercase tracking-wider text-[#c4a97d]">
              Best-of-N Worktrees
            </span>
          </div>
        </div>

        <button
          type="button"
          onClick={() => setActiveArena(null)}
          className="inline-flex items-center gap-1.5 rounded-[4px] bg-[#f5f3ee] px-2.5 py-1 text-[11px] font-medium text-[#0a0a0a] transition hover:bg-[#e5e1d8]"
        >
          <Plus className="h-3 w-3" />
          New Arena
        </button>
      </header>

      {/* Main Split: Left Noir Sidebar + Side-by-Side Comparison Canvas */}
      <div className="flex flex-1 overflow-hidden">
        {/* Left Runs List */}
        <aside className="hidden md:flex w-[240px] shrink-0 flex-col border-r border-[#1f1e1c] bg-[#0d0d0c]">
          <div className="flex items-center justify-between border-b border-[#1f1e1c] px-3.5 py-2.5">
            <span className="font-mono-code text-[10px] uppercase tracking-[0.16em] text-[#7a7670]">
              Arena Runs · {runs.length}
            </span>
            <button
              type="button"
              onClick={() => void refreshList()}
              className="rounded p-1 text-[#6f6a63] hover:text-[#f5f3ee]"
              title="Refresh arena list"
            >
              <RefreshCw className="h-3 w-3" />
            </button>
          </div>
          <div className="flex-1 overflow-y-auto p-2 space-y-1">
            {runs.length === 0 ? (
              <div className="px-2 py-8 text-center text-[11px] text-[#59554f]">
                No parallel competitions yet.
              </div>
            ) : (
              runs.map((r) => {
                const active = activeArena?.arena_id === r.arena_id;
                return (
                  <div
                    key={r.arena_id}
                    className={`group flex items-center justify-between gap-1.5 rounded-[5px] px-2.5 py-2 text-xs transition ${
                      active
                        ? "bg-[#1a1815] text-[#f5f3ee] border border-[#2f2c26]"
                        : "text-[#9f9a91] hover:bg-[#141312] border border-transparent"
                    }`}
                  >
                    <button
                      type="button"
                      onClick={() => void loadArena(r.arena_id)}
                      className="flex-1 min-w-0 text-left space-y-0.5"
                    >
                      <div className="truncate font-medium">{r.title}</div>
                      <div className="flex items-center gap-1.5 font-mono-code text-[10px] text-[#6f6a63]">
                        <span
                          className={
                            r.status === "completed"
                              ? "text-[#6fae8a]"
                              : r.status === "running"
                              ? "text-[#c4a97d]"
                              : "text-[#858078]"
                          }
                        >
                          {r.status}
                        </span>
                        {r.winner_session_id && <Trophy className="h-2.5 w-2.5 text-[#c4a97d]" />}
                      </div>
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleDeleteArena(r.arena_id)}
                      className="opacity-0 transition group-hover:opacity-100 rounded p-1 text-[#59554f] hover:text-[#d45b66]"
                      title="Delete arena & clean up worktrees"
                    >
                      <Trash2 className="h-3 w-3" />
                    </button>
                  </div>
                );
              })
            )}
          </div>
        </aside>

        {/* Main Canvas */}
        <main className="flex-1 overflow-y-auto p-6">
          {errorMsg && (
            <div className="mx-auto mb-4 flex max-w-5xl items-center justify-between rounded-[5px] border border-[#a61c28]/50 bg-[#1a0d0f] px-3.5 py-2 text-xs text-[#e5a2a8]">
              <span>{errorMsg}</span>
              <button type="button" onClick={() => setErrorMsg(null)}>
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          )}

          {!activeArena ? (
            /* Launch New Best-of-N Worktree Competition */
            <form onSubmit={handleLaunch} className="mx-auto max-w-4xl space-y-6">
              <div className="space-y-2">
                <div className="font-mono-code text-[10px] uppercase tracking-[0.22em] text-[#c4a97d]">
                  Parallel Isolated Worktrees · Best-of-N Evaluation
                </div>
                <h1 className="font-editorial text-3xl font-normal tracking-tight text-[#f5f3ee]">
                  Compare Solutions Side by Side
                </h1>
                <p className="text-sm text-[#858078] leading-relaxed">
                  Dispatch the same engineering task to two isolated Git worktrees simultaneously,
                  run your verification suite across both branches, compare their unified diffs, and
                  merge only the winning solution into <code className="text-[#ccc8bf]">main</code>.
                </p>
              </div>

              <div className="rounded-[6px] border border-[#242320] bg-[#111110] p-5 space-y-4">
                <label className="block space-y-1.5">
                  <span className="font-mono-code text-[10px] uppercase tracking-[0.16em] text-[#7a7670]">
                    Task Prompt
                  </span>
                  <textarea
                    rows={4}
                    value={prompt}
                    onChange={(e) => setPrompt(e.target.value)}
                    placeholder="Describe the feature, refactor, or bug fix to race across two isolated worktrees..."
                    className="w-full resize-none rounded-[5px] border border-[#262421] bg-[#0c0c0b] p-3 text-sm text-[#f5f3ee] outline-none placeholder:text-[#59554f] focus:border-[#c4a97d]/60"
                  />
                </label>

                <label className="block space-y-1.5">
                  <span className="font-mono-code text-[10px] uppercase tracking-[0.16em] text-[#7a7670]">
                    Verification Command (Optional — runs inside each worktree)
                  </span>
                  <input
                    type="text"
                    value={verifyCmd}
                    onChange={(e) => setVerifyCmd(e.target.value)}
                    placeholder="e.g. pytest -q, npm run typecheck, ruff check src"
                    className="w-full rounded-[5px] border border-[#262421] bg-[#0c0c0b] px-3 py-2 font-mono-code text-xs text-[#f5f3ee] outline-none placeholder:text-[#59554f] focus:border-[#c4a97d]/60"
                  />
                </label>

                {/* Two Candidate Cards */}
                <div className="grid grid-cols-1 md:grid-cols-2 gap-3 pt-1">
                  <div className="rounded-[5px] border border-[#242320] bg-[#0c0c0b] p-3.5 space-y-2.5 text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <input
                        type="text"
                        value={candALabel}
                        onChange={(e) => setCandALabel(e.target.value)}
                        className="flex-1 bg-transparent font-medium text-[#f5f3ee] outline-none border-b border-transparent focus:border-[#c4a97d]/50"
                      />
                      <select
                        value={candATier}
                        onChange={(e) => setCandATier(e.target.value as "reasoning" | "fast")}
                        className="rounded-[3px] border border-[#262421] bg-[#141312] px-2 py-0.5 font-mono-code text-[10px] text-[#c4a97d] outline-none"
                      >
                        <option value="reasoning">Reasoning</option>
                        <option value="fast">Fast</option>
                      </select>
                    </div>
                    <input
                      type="text"
                      value={candAHint}
                      onChange={(e) => setCandAHint(e.target.value)}
                      placeholder="Strategy guidance for Candidate A..."
                      className="w-full rounded-[4px] border border-[#1f1e1c] bg-[#121211] px-2.5 py-1.5 text-[11px] text-[#aba69d] outline-none focus:border-[#c4a97d]/50"
                    />
                  </div>

                  <div className="rounded-[5px] border border-[#242320] bg-[#0c0c0b] p-3.5 space-y-2.5 text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <input
                        type="text"
                        value={candBLabel}
                        onChange={(e) => setCandBLabel(e.target.value)}
                        className="flex-1 bg-transparent font-medium text-[#f5f3ee] outline-none border-b border-transparent focus:border-[#c4a97d]/50"
                      />
                      <select
                        value={candBTier}
                        onChange={(e) => setCandBTier(e.target.value as "reasoning" | "fast")}
                        className="rounded-[3px] border border-[#262421] bg-[#141312] px-2 py-0.5 font-mono-code text-[10px] text-[#c4a97d] outline-none"
                      >
                        <option value="reasoning">Reasoning</option>
                        <option value="fast">Fast</option>
                      </select>
                    </div>
                    <input
                      type="text"
                      value={candBHint}
                      onChange={(e) => setCandBHint(e.target.value)}
                      placeholder="Strategy guidance for Candidate B..."
                      className="w-full rounded-[4px] border border-[#1f1e1c] bg-[#121211] px-2.5 py-1.5 text-[11px] text-[#aba69d] outline-none focus:border-[#c4a97d]/50"
                    />
                  </div>
                </div>

                <div className="flex items-center justify-end pt-1">
                  <button
                    type="submit"
                    disabled={creating || !prompt.trim()}
                    className="inline-flex items-center gap-2 rounded-[5px] bg-[#f5f3ee] px-4 py-2 text-xs font-medium text-[#0a0a0a] transition hover:bg-[#e5e1d8] disabled:opacity-40"
                  >
                    {creating ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <ArrowRight className="h-3.5 w-3.5" />
                    )}
                    Launch Parallel Arena
                  </button>
                </div>
              </div>
            </form>
          ) : (
            /* Active Arena Side-by-Side Comparison View */
            <div className="mx-auto max-w-6xl space-y-5">
              {/* Arena Header & Verification Bar */}
              <div className="flex flex-wrap items-start justify-between gap-4 border-b border-[#1f1e1c] pb-4">
                <div className="space-y-1 min-w-0">
                  <div className="flex items-center gap-2 font-mono-code text-[10px] uppercase tracking-[0.18em]">
                    <span className="text-[#c4a97d]">{activeArena.arena_id}</span>
                    <span className="text-[#32302c]">·</span>
                    <span
                      className={
                        activeArena.status === "completed"
                          ? "text-[#6fae8a]"
                          : activeArena.status === "running"
                          ? "text-[#c4a97d]"
                          : "text-[#ccc8bf]"
                      }
                    >
                      {activeArena.status}
                    </span>
                  </div>
                  <h2 className="font-editorial text-2xl font-normal text-[#f5f3ee]">
                    {activeArena.title}
                  </h2>
                  {activeArena.winner_merge_message && (
                    <div className="inline-flex items-center gap-1.5 rounded-[4px] border border-[#27382e] bg-[#0f1913] px-2.5 py-1 font-mono-code text-[11px] text-[#6fae8a]">
                      <Check className="h-3 w-3" />
                      {activeArena.winner_merge_message}
                    </div>
                  )}
                </div>

                {/* Parallel Verify Toolbar */}
                <div className="flex flex-wrap items-center gap-2">
                  <input
                    type="text"
                    value={liveVerifyCmd}
                    onChange={(e) => setLiveVerifyCmd(e.target.value)}
                    placeholder="Verify command (e.g. pytest -q)"
                    className="w-56 rounded-[4px] border border-[#262421] bg-[#121211] px-2.5 py-1.5 font-mono-code text-[11px] text-[#f5f3ee] outline-none focus:border-[#c4a97d]/60"
                  />
                  <button
                    type="button"
                    disabled={verifying || !liveVerifyCmd.trim()}
                    onClick={() => void handleVerify()}
                    className="inline-flex items-center gap-1.5 rounded-[4px] border border-[#3a3328] bg-[#1a1712] px-3 py-1.5 font-mono-code text-[11px] text-[#c4a97d] transition hover:border-[#c4a97d] hover:text-[#f5f3ee] disabled:opacity-40"
                  >
                    {verifying ? (
                      <Loader2 className="h-3 w-3 animate-spin" />
                    ) : (
                      <Play className="h-3 w-3" />
                    )}
                    Verify Both
                  </button>
                  <button
                    type="button"
                    onClick={() => void loadArena(activeArena.arena_id)}
                    className="rounded-[4px] border border-[#262421] bg-[#141312] p-1.5 text-[#858078] hover:text-[#f5f3ee]"
                    title="Refresh candidate status & diffs"
                  >
                    <RefreshCw className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>

              {/* Side-by-Side Candidate Columns */}
              <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                {activeArena.candidates.map((cand) => (
                  <CandidateCard
                    key={cand.session_id}
                    cand={cand}
                    isWinner={activeArena.winner_session_id === cand.session_id}
                    arenaCompleted={activeArena.status === "completed"}
                    picking={pickingId === cand.session_id}
                    onOpenThread={() => onSwitchToWorkspace(cand.session_id)}
                    onPickWinner={() => void handlePickWinner(cand.session_id)}
                  />
                ))}
              </div>
            </div>
          )}
        </main>
      </div>
    </div>
  );
}

function CandidateCard({
  cand,
  isWinner,
  arenaCompleted,
  picking,
  onOpenThread,
  onPickWinner,
}: {
  cand: ArenaCandidateDetail;
  isWinner: boolean;
  arenaCompleted: boolean;
  picking: boolean;
  onOpenThread: () => void;
  onPickWinner: () => void;
}) {
  const running = cand.session_status === "running" || cand.session_status === "awaiting_approval";
  const vr = cand.verify_result;

  return (
    <div
      className={`flex flex-col rounded-[6px] border bg-[#0e0e0d] overflow-hidden ${
        isWinner ? "border-[#c4a97d]" : "border-[#242320]"
      }`}
    >
      {/* Candidate Header */}
      <div className="flex items-center justify-between gap-2 border-b border-[#1f1e1c] bg-[#131210] px-4 py-3">
        <div className="min-w-0 space-y-0.5">
          <div className="flex items-center gap-2">
            {isWinner && <Trophy className="h-3.5 w-3.5 text-[#c4a97d] shrink-0" />}
            <span className="truncate text-sm font-medium text-[#f5f3ee]">{cand.label}</span>
            <span className="rounded-[3px] border border-[#2c2a26] bg-[#1a1917] px-1.5 py-0.5 font-mono-code text-[10px] text-[#c4a97d]">
              {cand.tier}
            </span>
          </div>
          <div className="flex items-center gap-2 font-mono-code text-[10px] text-[#6f6a63]">
            {cand.worktree_branch && (
              <span className="inline-flex items-center gap-1 text-[#9f9a91]">
                <GitBranch className="h-2.5 w-2.5 text-[#c4a97d]" />
                {cand.worktree_branch}
              </span>
            )}
            <span>·</span>
            <span>{cand.total_tokens.toLocaleString()} tok</span>
            <span>·</span>
            <span className="text-[#c4a97d]">${cand.estimated_cost_usd.toFixed(4)}</span>
          </div>
        </div>

        <div className="flex items-center gap-1.5 shrink-0 font-mono-code text-[10px]">
          {running ? (
            <span className="inline-flex items-center gap-1 text-[#c4a97d]">
              <Loader2 className="h-3 w-3 animate-spin" />
              Running
            </span>
          ) : (
            <span className="text-[#6fae8a] uppercase">{cand.session_status}</span>
          )}
        </div>
      </div>

      {/* Verification Status & Diff Stats */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#1b1a18] bg-[#0b0b0a] px-4 py-2 font-mono-code text-[11px]">
        <div className="flex items-center gap-2">
          <span className="text-[#858078]">{cand.files.length} files</span>
          <span className="text-[#6fae8a]">+{cand.added}</span>
          <span className="text-[#d45b66]">-{cand.removed}</span>
        </div>
        {vr && (
          <span
            className={`rounded-[3px] px-1.5 py-0.5 text-[10px] ${
              vr.exit_code === 0
                ? "border border-[#27382e] bg-[#0f1913] text-[#6fae8a]"
                : "border border-[#a61c28]/50 bg-[#1a0d0f] text-[#d45b66]"
            }`}
          >
            {vr.exit_code === 0 ? "VERIFY PASS" : `VERIFY FAIL (exit ${vr.exit_code})`} ·{" "}
            {Math.round(vr.duration_ms)}ms
          </span>
        )}
      </div>

      {/* Summary + Verification Output + Diff Preview */}
      <div className="flex-1 space-y-3 p-4 text-xs">
        {cand.summary && (
          <div className="rounded-[4px] border border-[#1d1c1a] bg-[#0a0a0a] p-2.5 text-[#ccc8bf] line-clamp-5 whitespace-pre-wrap leading-relaxed">
            {cand.summary}
          </div>
        )}

        {vr && (vr.stdout || vr.stderr) && (
          <pre className="max-h-28 overflow-auto rounded-[4px] border border-[#1d1c1a] bg-[#070707] p-2 font-mono-code text-[10px] text-[#aba69d] whitespace-pre-wrap">
            {[vr.stdout.trim(), vr.stderr.trim()].filter(Boolean).join("\n")}
          </pre>
        )}

        {cand.diff ? (
          <pre className="max-h-72 overflow-auto rounded-[4px] border border-[#1d1c1a] bg-[#070707] p-2.5 font-mono-code text-[10px] leading-4">
            {cand.diff.split("\n").slice(0, 180).map((line, i) => (
              <div
                key={i}
                className={
                  line.startsWith("+") && !line.startsWith("+++")
                    ? "bg-[#112418] text-[#7cc297]"
                    : line.startsWith("-") && !line.startsWith("---")
                    ? "bg-[#241215] text-[#df747e]"
                    : line.startsWith("@@") || line.startsWith("diff --git")
                    ? "text-[#c4a97d]"
                    : "text-[#858078]"
                }
              >
                {line || " "}
              </div>
            ))}
          </pre>
        ) : (
          <div className="rounded-[4px] border border-dashed border-[#22211f] py-8 text-center font-mono-code text-[11px] text-[#59554f]">
            {running ? "Waiting for workspace edits..." : "No file modifications in this worktree."}
          </div>
        )}
      </div>

      {/* Footer Actions */}
      <div className="flex items-center justify-between gap-2 border-t border-[#1f1e1c] bg-[#0b0b0a] px-4 py-2.5">
        <button
          type="button"
          onClick={onOpenThread}
          className="inline-flex items-center gap-1 rounded-[4px] border border-[#262421] bg-[#141312] px-2.5 py-1.5 font-mono-code text-[11px] text-[#aba69d] transition hover:border-[#c4a97d]/50 hover:text-[#f5f3ee]"
        >
          <ExternalLink className="h-3 w-3" />
          Open Thread
        </button>

        {!arenaCompleted && (
          <button
            type="button"
            disabled={running || picking || !cand.worktree_branch}
            onClick={onPickWinner}
            className="inline-flex items-center gap-1.5 rounded-[4px] bg-[#f5f3ee] px-3 py-1.5 text-[11px] font-medium text-[#0a0a0a] transition hover:bg-[#e5e1d8] disabled:opacity-40"
          >
            {picking ? (
              <Loader2 className="h-3 w-3 animate-spin" />
            ) : (
              <GitMerge className="h-3 w-3" />
            )}
            Merge Winner
          </button>
        )}
      </div>
    </div>
  );
}
