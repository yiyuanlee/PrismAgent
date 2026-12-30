"use client";

import { useEffect, useRef, useState } from "react";
import { CornerDownLeft, Loader2, Send, Terminal as TerminalIcon, Trash2 } from "lucide-react";
import { execTerminalCommand } from "@/lib/api";
import type { TerminalChunk, TerminalExecResult } from "@/lib/types";

interface InteractiveTerminalProps {
  sessionId?: string | null;
  workspaceName: string;
  agentLogs: TerminalChunk[];
  onClearAgentLogs: () => void;
  onSendToAgent: (snippet: string) => void;
}

interface CommandBlock extends TerminalExecResult {
  id: string;
  timestamp: string;
}

const QUICK_COMMANDS = ["git status", "git log -5 --oneline", "ls -la"];

export function InteractiveTerminal({
  sessionId,
  workspaceName,
  agentLogs,
  onClearAgentLogs,
  onSendToAgent,
}: InteractiveTerminalProps) {
  const [viewMode, setViewMode] = useState<"shell" | "agent">("shell");
  const [cwd, setCwd] = useState(".");
  const [cmdInput, setCmdInput] = useState("");
  const [running, setRunning] = useState(false);
  const [blocks, setBlocks] = useState<CommandBlock[]>([]);
  const [cmdHistory, setCmdHistory] = useState<string[]>([]);
  const [historyIdx, setHistoryIdx] = useState<number>(-1);
  const endRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    setCwd(".");
  }, [workspaceName, sessionId]);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [blocks, agentLogs, viewMode]);

  const runCommand = async (rawCmd?: string) => {
    const command = (rawCmd ?? cmdInput).trim();
    if (!command || running) return;
    if (!rawCmd) setCmdInput("");
    setHistoryIdx(-1);
    setCmdHistory((prev) => [command, ...prev.filter((c) => c !== command)].slice(0, 50));
    setRunning(true);
    try {
      const res = await execTerminalCommand({
        command,
        cwd,
        session_id: sessionId,
      });
      setCwd(res.cwd || ".");
      setBlocks((prev) => [
        ...prev.slice(-60),
        {
          ...res,
          id: `cmd-${Date.now()}-${Math.random().toString(16).slice(2, 6)}`,
          timestamp: new Date().toLocaleTimeString([], {
            hour: "2-digit",
            minute: "2-digit",
            second: "2-digit",
          }),
        },
      ]);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Command execution failed";
      setBlocks((prev) => [
        ...prev.slice(-60),
        {
          id: `cmd-${Date.now()}`,
          command,
          cwd,
          exit_code: 1,
          stdout: "",
          stderr: msg,
          duration_ms: 0,
          timestamp: new Date().toLocaleTimeString([], {
            hour: "2-digit",
            minute: "2-digit",
            second: "2-digit",
          }),
        },
      ]);
    } finally {
      setRunning(false);
      requestAnimationFrame(() => inputRef.current?.focus());
    }
  };

  const formatBlockForAgent = (b: CommandBlock): string => {
    const output = [b.stdout.trim(), b.stderr.trim()].filter(Boolean).join("\n");
    const header =
      b.exit_code !== 0
        ? `Fix this terminal error (exit ${b.exit_code}) from \`${b.command}\` in \`${b.cwd}\`:`
        : `Context from terminal command \`${b.command}\` in \`${b.cwd}\`:`;
    return `${header}\n\`\`\`\n${output.slice(0, 4000) || "(no output)"}\n\`\`\`\n`;
  };

  return (
    <div className="flex h-full flex-col bg-[#070707]">
      {/* Top Sub-bar */}
      <div className="flex items-center justify-between gap-2 border-b border-[#1f1e1c] bg-[#0d0d0c] px-3 py-2 text-xs">
        <div className="flex items-center gap-1 rounded-[4px] border border-[#22211f] bg-[#121211] p-0.5 font-mono-code text-[10px]">
          <button
            type="button"
            onClick={() => setViewMode("shell")}
            className={`rounded-[3px] px-2 py-0.5 transition ${
              viewMode === "shell"
                ? "bg-[#1f1e1c] text-[#f5f3ee]"
                : "text-[#7a7670] hover:text-[#ccc8bf]"
            }`}
          >
            Interactive Shell
          </button>
          <button
            type="button"
            onClick={() => setViewMode("agent")}
            className={`rounded-[3px] px-2 py-0.5 transition ${
              viewMode === "agent"
                ? "bg-[#1f1e1c] text-[#f5f3ee]"
                : "text-[#7a7670] hover:text-[#ccc8bf]"
            }`}
          >
            Agent Log{agentLogs.length > 0 ? ` · ${agentLogs.length}` : ""}
          </button>
        </div>

        <button
          type="button"
          onClick={() => {
            if (viewMode === "shell") setBlocks([]);
            else onClearAgentLogs();
          }}
          className="inline-flex items-center gap-1 rounded-[4px] border border-[#262421] bg-[#141312] px-2 py-1 text-[11px] text-[#858078] transition hover:text-[#f5f3ee]"
        >
          <Trash2 className="h-3 w-3" />
          Clear
        </button>
      </div>

      {viewMode === "shell" ? (
        <>
          {/* Quick Command Chips */}
          <div className="flex items-center gap-1.5 border-b border-[#181715] bg-[#0a0a0a] px-3 py-1.5 overflow-x-auto">
            <span className="font-mono-code text-[10px] text-[#59554f] shrink-0">
              {workspaceName}/{cwd === "." ? "" : cwd}
            </span>
            <span className="text-[#262421]">·</span>
            {QUICK_COMMANDS.map((q) => (
              <button
                key={q}
                type="button"
                disabled={running}
                onClick={() => void runCommand(q)}
                className="shrink-0 rounded-[3px] border border-[#22211f] bg-[#121211] px-1.5 py-0.5 font-mono-code text-[10px] text-[#858078] transition hover:border-[#c4a97d]/50 hover:text-[#f5f3ee] disabled:opacity-40"
              >
                {q}
              </button>
            ))}
          </div>

          {/* Command Output Blocks */}
          <div className="flex-1 overflow-y-auto p-3 space-y-2.5 font-mono-code text-[11px] leading-5">
            {blocks.length === 0 ? (
              <div className="py-10 text-center space-y-2">
                <TerminalIcon className="mx-auto h-4 w-4 text-[#47443f]" />
                <div className="text-xs text-[#6f6a63]">
                  Run commands directly inside{" "}
                  <span className="text-[#c4a97d]">{workspaceName}</span>.
                </div>
                <div className="text-[10px] text-[#4c4842]">
                  Supports <code className="text-[#858078]">cd</code>, ↑↓ history, and one-click{" "}
                  <span className="text-[#c4a97d]">Send to Agent</span> on any error.
                </div>
              </div>
            ) : (
              blocks.map((b) => {
                const failed = b.exit_code !== 0;
                return (
                  <div
                    key={b.id}
                    className={`rounded-[5px] border bg-[#0c0c0b] overflow-hidden ${
                      failed ? "border-[#a61c28]/45" : "border-[#1d1c1a]"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2 border-b border-[#181715] bg-[#111110] px-2.5 py-1.5">
                      <div className="flex items-center gap-1.5 min-w-0">
                        <span className="text-[#c4a97d]">❯</span>
                        <span className="truncate text-[#f5f3ee]">{b.command}</span>
                      </div>
                      <div className="flex items-center gap-1.5 shrink-0">
                        <span
                          className={`rounded-[3px] px-1.5 py-0 text-[9px] ${
                            failed
                              ? "border border-[#a61c28]/50 bg-[#1a0d0f] text-[#d45b66]"
                              : "border border-[#27382e] bg-[#0f1913] text-[#6fae8a]"
                          }`}
                        >
                          {failed ? `exit ${b.exit_code}` : "ok"}
                        </span>
                        <span className="text-[10px] text-[#59554f]">
                          {Math.round(b.duration_ms)}ms
                        </span>
                        <button
                          type="button"
                          onClick={() => onSendToAgent(formatBlockForAgent(b))}
                          className={`inline-flex items-center gap-1 rounded-[3px] border px-1.5 py-0.5 text-[10px] transition ${
                            failed
                              ? "border-[#c4a97d]/60 bg-[#1c1913] text-[#c4a97d] hover:bg-[#262118] hover:text-[#f5f3ee]"
                              : "border-[#262421] bg-[#141312] text-[#858078] hover:border-[#c4a97d]/50 hover:text-[#f5f3ee]"
                          }`}
                          title="Send command & output to Agent Composer"
                        >
                          <Send className="h-2.5 w-2.5" />
                          Agent
                        </button>
                      </div>
                    </div>

                    {(b.stdout || b.stderr) && (
                      <div className="max-h-56 overflow-auto p-2.5 space-y-1">
                        {b.stdout && (
                          <pre className="whitespace-pre-wrap break-all text-[#ccc8bf]">
                            {b.stdout}
                          </pre>
                        )}
                        {b.stderr && (
                          <pre className="whitespace-pre-wrap break-all text-[#d45b66]">
                            {b.stderr}
                          </pre>
                        )}
                      </div>
                    )}
                  </div>
                );
              })
            )}
            <div ref={endRef} />
          </div>

          {/* Interactive Shell Input */}
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void runCommand();
            }}
            className="flex items-center gap-2 border-t border-[#1f1e1c] bg-[#0c0c0b] px-3 py-2"
          >
            <span className="font-mono-code text-xs text-[#c4a97d] shrink-0">❯</span>
            <input
              ref={inputRef}
              type="text"
              value={cmdInput}
              disabled={running}
              onChange={(e) => setCmdInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "ArrowUp" && cmdHistory.length > 0) {
                  e.preventDefault();
                  const next = Math.min(historyIdx + 1, cmdHistory.length - 1);
                  setHistoryIdx(next);
                  setCmdInput(cmdHistory[next]);
                } else if (e.key === "ArrowDown") {
                  e.preventDefault();
                  const next = historyIdx - 1;
                  if (next < 0) {
                    setHistoryIdx(-1);
                    setCmdInput("");
                  } else {
                    setHistoryIdx(next);
                    setCmdInput(cmdHistory[next]);
                  }
                }
              }}
              placeholder="Run command (e.g. pytest, git status, cd src)..."
              className="flex-1 bg-transparent font-mono-code text-xs text-[#f5f3ee] outline-none placeholder:text-[#59554f]"
            />
            <button
              type="submit"
              disabled={running || !cmdInput.trim()}
              className="inline-flex items-center gap-1 rounded-[4px] border border-[#2c2a26] bg-[#161513] px-2 py-1 font-mono-code text-[10px] text-[#ccc8bf] transition hover:border-[#c4a97d]/60 hover:text-[#f5f3ee] disabled:opacity-35"
            >
              {running ? (
                <Loader2 className="h-3 w-3 animate-spin text-[#c4a97d]" />
              ) : (
                <CornerDownLeft className="h-3 w-3" />
              )}
              Run
            </button>
          </form>
        </>
      ) : (
        <div className="flex-1 overflow-auto p-3 font-mono-code text-[11px] leading-5 space-y-0.5">
          {agentLogs.length === 0 ? (
            <div className="text-[#59554f]">No agent command output yet.</div>
          ) : (
            agentLogs.map((chunk) => (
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
          <div ref={endRef} />
        </div>
      )}
    </div>
  );
}
