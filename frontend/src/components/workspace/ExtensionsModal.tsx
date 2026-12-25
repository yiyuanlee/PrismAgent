"use client";

import { useCallback, useEffect, useState } from "react";
import { Check, Loader2, Plug, Plus, Trash2, X } from "lucide-react";
import {
  connectMcpServer,
  deleteWorkspaceSkill,
  getExtensions,
  saveInstructions,
  saveWorkspaceSkill,
} from "@/lib/api";
import type { ExtensionsResponse } from "@/lib/types";

interface ExtensionsModalProps {
  open: boolean;
  onClose: () => void;
  onToolsChanged?: () => void;
}

const MCP_PRESETS = [
  {
    label: "Prism Research MCP",
    name: "prism_research",
    command: "python3",
    args: "-m prismagent.mcp.server",
  },
  {
    label: "Filesystem (npx)",
    name: "filesystem",
    command: "npx",
    args: "-y @modelcontextprotocol/server-filesystem .",
  },
  {
    label: "Playwright (npx)",
    name: "playwright",
    command: "npx",
    args: "-y @playwright/mcp@latest",
  },
];

export function ExtensionsModal({ open, onClose, onToolsChanged }: ExtensionsModalProps) {
  const [tab, setTab] = useState<"memory" | "skills" | "mcp">("memory");
  const [data, setData] = useState<ExtensionsResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // Memory (PRISM.md)
  const [instrContent, setInstrContent] = useState("");
  const [savingInstr, setSavingInstr] = useState(false);

  // New Skill form
  const [skillName, setSkillName] = useState("");
  const [skillDesc, setSkillDesc] = useState("");
  const [skillBody, setSkillBody] = useState("");
  const [savingSkill, setSavingSkill] = useState(false);

  // Live MCP Hot-Mount form
  const [mcpName, setMcpName] = useState("");
  const [mcpCmd, setMcpCmd] = useState("");
  const [mcpArgs, setMcpArgs] = useState("");
  const [connectingMcp, setConnectingMcp] = useState(false);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setErrorMsg(null);
    try {
      const res = await getExtensions();
      setData(res);
      setInstrContent(res.instructions.content || "");
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to load extensions");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (open) {
      setStatusMsg(null);
      setErrorMsg(null);
      void loadAll();
    }
  }, [open, loadAll]);

  if (!open) return null;

  const handleSaveInstructions = async () => {
    setSavingInstr(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      await saveInstructions(instrContent);
      setStatusMsg("Saved PRISM.md — new threads will automatically inherit these rules.");
      await loadAll();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to save PRISM.md");
    } finally {
      setSavingInstr(false);
    }
  };

  const handleCreateSkill = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!skillName.trim() || !skillDesc.trim() || !skillBody.trim()) return;
    setSavingSkill(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const res = await saveWorkspaceSkill({
        name: skillName.trim(),
        description: skillDesc.trim(),
        body: skillBody.trim(),
      });
      setStatusMsg(`Saved skill '${res.name}' at ${res.path}`);
      setSkillName("");
      setSkillDesc("");
      setSkillBody("");
      await loadAll();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to save skill");
    } finally {
      setSavingSkill(false);
    }
  };

  const handleDeleteSkill = async (name: string) => {
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      await deleteWorkspaceSkill(name);
      setStatusMsg(`Deleted workspace skill '${name}'.`);
      await loadAll();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to delete skill");
    }
  };

  const handleConnectMcp = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!mcpName.trim() || !mcpCmd.trim()) return;
    setConnectingMcp(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const argsList = mcpArgs.trim() ? mcpArgs.trim().split(/\s+/) : [];
      const res = await connectMcpServer({
        name: mcpName.trim(),
        command: mcpCmd.trim(),
        args: argsList,
      });
      setStatusMsg(
        `Hot-mounted MCP '${res.server}' (${res.mounted_tools.length} tools live, no restart required).`
      );
      setMcpName("");
      setMcpCmd("");
      setMcpArgs("");
      await loadAll();
      onToolsChanged?.();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to connect MCP server");
    } finally {
      setConnectingMcp(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm">
      <div className="flex max-h-[86vh] w-full max-w-2xl flex-col rounded-[8px] border border-[#2c2a26] bg-[#0e0e0d] shadow-2xl">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-[#1f1e1c] px-5 py-3.5">
          <div>
            <div className="font-mono-code text-[10px] uppercase tracking-[0.2em] text-[#c4a97d]">
              Workspace Intelligence
            </div>
            <h2 className="font-editorial text-lg font-normal text-[#f5f3ee]">
              Memory, Skills & MCP Extensions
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

        {/* Underline Tabs */}
        <div className="flex items-center gap-5 border-b border-[#1f1e1c] px-5">
          {[
            { id: "memory" as const, label: "PRISM.md Memory" },
            { id: "skills" as const, label: `Skills (${data?.skills.length ?? 0})` },
            { id: "mcp" as const, label: `MCP Servers (${data?.mcp_servers.length ?? 0})` },
          ].map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => setTab(t.id)}
              className={`relative py-2.5 text-[11px] font-medium uppercase tracking-[0.12em] transition ${
                tab === t.id ? "text-[#f5f3ee]" : "text-[#7a7670] hover:text-[#ccc8bf]"
              }`}
            >
              {t.label}
              {tab === t.id && (
                <span className="absolute bottom-0 left-0 right-0 h-[1px] bg-[#c4a97d]" />
              )}
            </button>
          ))}
        </div>

        {/* Feedback banners */}
        {(errorMsg || statusMsg) && (
          <div className="px-5 pt-3 space-y-2 text-xs">
            {errorMsg && (
              <div className="rounded-[5px] border border-[#a61c28]/50 bg-[#1a0d0f] px-3 py-2 text-[#e5a2a8]">
                {errorMsg}
              </div>
            )}
            {statusMsg && (
              <div className="rounded-[5px] border border-[#27382e] bg-[#0f1913] px-3 py-2 font-mono-code text-[11px] text-[#6fae8a]">
                ✓ {statusMsg}
              </div>
            )}
          </div>
        )}

        {/* Body */}
        <div className="flex-1 overflow-y-auto p-5 text-xs">
          {loading && !data ? (
            <div className="flex items-center justify-center gap-2 py-12 text-[#858078]">
              <Loader2 className="h-4 w-4 animate-spin text-[#c4a97d]" />
              Loading workspace extensions...
            </div>
          ) : tab === "memory" ? (
            <div className="space-y-3">
              <div className="flex items-center justify-between">
                <p className="text-[#858078]">
                  Project-wide coding conventions, test commands, and architecture rules loaded into
                  every new thread from <code className="text-[#c4a97d]">PRISM.md</code>.
                </p>
              </div>
              <textarea
                rows={13}
                value={instrContent}
                onChange={(e) => setInstrContent(e.target.value)}
                placeholder={`# PRISM.md\n\n- Always run \`pytest -v\` and \`ruff check\` after backend edits.\n- Follow Givenchy obsidian/ivory palette for frontend components.`}
                className="w-full rounded-[5px] border border-[#262421] bg-[#0a0a0a] p-3 font-mono-code text-xs leading-relaxed text-[#e6e2da] outline-none placeholder:text-[#4b4742] focus:border-[#c4a97d]/60"
              />
              <div className="flex justify-end">
                <button
                  type="button"
                  disabled={savingInstr}
                  onClick={() => void handleSaveInstructions()}
                  className="inline-flex items-center gap-1.5 rounded-[5px] bg-[#f5f3ee] px-4 py-1.5 text-xs font-medium text-[#0a0a0a] transition hover:bg-[#e5e1d8] disabled:opacity-40"
                >
                  {savingInstr ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Check className="h-3.5 w-3.5" />
                  )}
                  Save PRISM.md
                </button>
              </div>
            </div>
          ) : tab === "skills" ? (
            <div className="space-y-5">
              {/* Installed Skills */}
              <div className="space-y-2">
                <div className="font-mono-code text-[10px] uppercase tracking-[0.14em] text-[#7a7670]">
                  Installed Skills (Progressive Disclosure)
                </div>
                {!data?.skills.length ? (
                  <div className="rounded-[5px] border border-dashed border-[#242320] p-4 text-center text-[#59554f]">
                    No skills yet. Create one below or use <code className="text-[#c4a97d]">/learn</code> inside any thread.
                  </div>
                ) : (
                  <div className="divide-y divide-[#1b1a18] rounded-[5px] border border-[#22211f] bg-[#0a0a0a]">
                    {data.skills.map((sk) => (
                      <div key={sk.name} className="flex items-start justify-between gap-3 p-3">
                        <div className="min-w-0 space-y-0.5">
                          <div className="flex items-center gap-2">
                            <span className="font-mono-code font-medium text-[#f5f3ee]">
                              {sk.name}
                            </span>
                            <span className="rounded-[3px] border border-[#262421] bg-[#141312] px-1.5 py-0.5 font-mono-code text-[9px] uppercase text-[#c4a97d]">
                              {sk.scope}
                            </span>
                          </div>
                          <div className="text-[#858078]">{sk.description}</div>
                          <div className="font-mono-code text-[10px] text-[#59554f]">{sk.path}</div>
                        </div>
                        {sk.scope === "workspace" && (
                          <button
                            type="button"
                            onClick={() => void handleDeleteSkill(sk.name)}
                            className="rounded p-1 text-[#59554f] hover:bg-[#1a1917] hover:text-[#d45b66]"
                            title="Delete skill"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {/* Create Skill Form */}
              <form
                onSubmit={handleCreateSkill}
                className="space-y-2.5 rounded-[6px] border border-[#22211f] bg-[#111110] p-3.5"
              >
                <div className="font-mono-code text-[10px] uppercase tracking-[0.14em] text-[#c4a97d]">
                  Create Workspace Skill (.prism/skills/&lt;name&gt;/SKILL.md)
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                  <input
                    type="text"
                    value={skillName}
                    onChange={(e) => setSkillName(e.target.value)}
                    placeholder="Skill slug (e.g. release-checklist)"
                    className="rounded-[4px] border border-[#262421] bg-[#0a0a0a] px-2.5 py-1.5 font-mono-code text-xs text-[#f5f3ee] outline-none placeholder:text-[#59554f] focus:border-[#c4a97d]/60"
                  />
                  <input
                    type="text"
                    value={skillDesc}
                    onChange={(e) => setSkillDesc(e.target.value)}
                    placeholder="When should the agent load this skill?"
                    className="rounded-[4px] border border-[#262421] bg-[#0a0a0a] px-2.5 py-1.5 text-xs text-[#f5f3ee] outline-none placeholder:text-[#59554f] focus:border-[#c4a97d]/60"
                  />
                </div>
                <textarea
                  rows={4}
                  value={skillBody}
                  onChange={(e) => setSkillBody(e.target.value)}
                  placeholder="Step-by-step instructions, commands, and verification criteria..."
                  className="w-full rounded-[4px] border border-[#262421] bg-[#0a0a0a] p-2.5 font-mono-code text-xs text-[#e6e2da] outline-none placeholder:text-[#59554f] focus:border-[#c4a97d]/60"
                />
                <div className="flex justify-end">
                  <button
                    type="submit"
                    disabled={savingSkill || !skillName.trim() || !skillDesc.trim() || !skillBody.trim()}
                    className="inline-flex items-center gap-1.5 rounded-[5px] bg-[#f5f3ee] px-3.5 py-1.5 text-xs font-medium text-[#0a0a0a] transition hover:bg-[#e5e1d8] disabled:opacity-40"
                  >
                    <Plus className="h-3.5 w-3.5" />
                    {savingSkill ? "Saving..." : "Save Skill"}
                  </button>
                </div>
              </form>
            </div>
          ) : (
            <div className="space-y-5">
              {/* Connected MCP Servers */}
              <div className="space-y-2">
                <div className="font-mono-code text-[10px] uppercase tracking-[0.14em] text-[#7a7670]">
                  Connected MCP Servers ({data?.mcp_servers.length ?? 0})
                </div>
                {!data?.mcp_servers.length ? (
                  <div className="rounded-[5px] border border-dashed border-[#242320] p-4 text-center text-[#59554f]">
                    No live MCP servers mounted yet. Hot-connect one below without restarting.
                  </div>
                ) : (
                  <div className="space-y-1.5">
                    {data.mcp_servers.map((srv) => {
                      const srvTools = (data.mcp_tools || []).filter(
                        (t) => t.source === `mcp:${srv}`
                      );
                      return (
                        <div
                          key={srv}
                          className="rounded-[5px] border border-[#22211f] bg-[#0a0a0a] p-3 space-y-1"
                        >
                          <div className="flex items-center justify-between">
                            <span className="font-mono-code font-medium text-[#f5f3ee]">{srv}</span>
                            <span className="font-mono-code text-[10px] text-[#6fae8a]">
                              {srvTools.length} tools live
                            </span>
                          </div>
                          {srvTools.length > 0 && (
                            <div className="font-mono-code text-[10px] text-[#7a7670]">
                              {srvTools.map((t) => t.name).join(", ")}
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>

              {/* Hot-Mount MCP Server Form */}
              <form
                onSubmit={handleConnectMcp}
                className="space-y-3 rounded-[6px] border border-[#22211f] bg-[#111110] p-3.5"
              >
                <div className="flex items-center justify-between">
                  <span className="font-mono-code text-[10px] uppercase tracking-[0.14em] text-[#c4a97d]">
                    Hot-Mount Stdio MCP Server
                  </span>
                  <div className="flex flex-wrap gap-1.5">
                    {MCP_PRESETS.map((p) => (
                      <button
                        key={p.label}
                        type="button"
                        onClick={() => {
                          setMcpName(p.name);
                          setMcpCmd(p.command);
                          setMcpArgs(p.args);
                        }}
                        className="rounded-[3px] border border-[#262421] bg-[#171614] px-2 py-0.5 font-mono-code text-[10px] text-[#aba69d] hover:border-[#c4a97d]/50 hover:text-[#f5f3ee]"
                      >
                        {p.label}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                  <input
                    type="text"
                    value={mcpName}
                    onChange={(e) => setMcpName(e.target.value)}
                    placeholder="Server name (e.g. github)"
                    className="rounded-[4px] border border-[#262421] bg-[#0a0a0a] px-2.5 py-1.5 font-mono-code text-xs text-[#f5f3ee] outline-none placeholder:text-[#59554f] focus:border-[#c4a97d]/60"
                  />
                  <input
                    type="text"
                    value={mcpCmd}
                    onChange={(e) => setMcpCmd(e.target.value)}
                    placeholder="Command (e.g. npx / python3)"
                    className="rounded-[4px] border border-[#262421] bg-[#0a0a0a] px-2.5 py-1.5 font-mono-code text-xs text-[#f5f3ee] outline-none placeholder:text-[#59554f] focus:border-[#c4a97d]/60"
                  />
                  <input
                    type="text"
                    value={mcpArgs}
                    onChange={(e) => setMcpArgs(e.target.value)}
                    placeholder="Args (space-separated)"
                    className="rounded-[4px] border border-[#262421] bg-[#0a0a0a] px-2.5 py-1.5 font-mono-code text-xs text-[#f5f3ee] outline-none placeholder:text-[#59554f] focus:border-[#c4a97d]/60"
                  />
                </div>

                <div className="flex justify-end">
                  <button
                    type="submit"
                    disabled={connectingMcp || !mcpName.trim() || !mcpCmd.trim()}
                    className="inline-flex items-center gap-1.5 rounded-[5px] bg-[#f5f3ee] px-3.5 py-1.5 text-xs font-medium text-[#0a0a0a] transition hover:bg-[#e5e1d8] disabled:opacity-40"
                  >
                    {connectingMcp ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Plug className="h-3.5 w-3.5" />
                    )}
                    {connectingMcp ? "Connecting..." : "Connect Live"}
                  </button>
                </div>
              </form>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
