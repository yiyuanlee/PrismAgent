"use client";

import { useEffect, useState } from "react";
import { Bell, Check, Loader2, Plus, RefreshCw, Shield, Trash2, X } from "lucide-react";
import {
  createSecurityRule,
  deleteSecurityRule,
  getRuntimeSettings,
  listSecurityRules,
  probeProviderModels,
  updateRuntimeSettings,
} from "@/lib/api";
import {
  getNotificationPermission,
  isNotificationSoundEnabled,
  isNotificationsEnabled,
  notifyDesktopEvent,
  requestNotificationPermission,
  setNotificationSoundEnabled,
  setNotificationsEnabled,
} from "@/lib/notifications";
import type { ApprovalMode, ApprovalRule, RuleEffect, RuleScope, RuntimeSettings } from "@/lib/types";

interface SettingsModalProps {
  open: boolean;
  onClose: () => void;
  onSaved: (settings: RuntimeSettings) => void;
}

const PROVIDER_PRESETS = [
  {
    label: "MiniMax CN",
    provider: "openai_compatible" as const,
    base_url: "https://api.minimaxi.com/v1",
    reasoning_model: "MiniMax-M4",
    fast_model: "MiniMax-M3.1-Flash",
  },
  {
    label: "MiniMax Global",
    provider: "openai_compatible" as const,
    base_url: "https://api.minimax.io/v1",
    reasoning_model: "MiniMax-M4",
    fast_model: "MiniMax-M3.1-Flash",
  },
  {
    label: "DeepSeek",
    provider: "openai_compatible" as const,
    base_url: "https://api.deepseek.com/v1",
    reasoning_model: "deepseek-reasoner",
    fast_model: "deepseek-chat",
  },
  {
    label: "Qwen",
    provider: "openai_compatible" as const,
    base_url: "https://dashscope.aliyuncs.com/compatible-mode/v1",
    reasoning_model: "qwen-max",
    fast_model: "qwen-turbo",
  },
  {
    label: "OpenAI",
    provider: "openai_compatible" as const,
    base_url: "https://api.openai.com/v1",
    reasoning_model: "gpt-4o",
    fast_model: "gpt-4o-mini",
  },
  {
    label: "Offline Mock",
    provider: "mock" as const,
    base_url: "https://api.minimaxi.com/v1",
    reasoning_model: "mock-reasoning",
    fast_model: "mock-fast",
  },
];

export function SettingsModal({ open, onClose, onSaved }: SettingsModalProps) {
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [probing, setProbing] = useState(false);

  const [provider, setProvider] = useState<"openai_compatible" | "mock">("openai_compatible");
  const [baseUrl, setBaseUrl] = useState("https://api.minimaxi.com/v1");
  const [apiKey, setApiKey] = useState("");
  const [maskedKey, setMaskedKey] = useState("");
  const [reasoningModel, setReasoningModel] = useState("MiniMax-M4");
  const [fastModel, setFastModel] = useState("MiniMax-M3.1-Flash");
  const [approvalMode, setApprovalMode] = useState<ApprovalMode>("auto-edit");
  const [persistEnv, setPersistEnv] = useState(true);
  const [discoveredModels, setDiscoveredModels] = useState<string[]>([]);
  const [probeStatus, setProbeStatus] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [notifyEnabled, setNotifyEnabled] = useState(false);
  const [notifySound, setNotifySound] = useState(true);
  const [notifyPerm, setNotifyPerm] = useState<NotificationPermission | "unsupported">("default");
  const [rules, setRules] = useState<ApprovalRule[]>([]);
  const [rulePattern, setRulePattern] = useState("");
  const [ruleEffect, setRuleEffect] = useState<RuleEffect>("allow");
  const [ruleScope, setRuleScope] = useState<RuleScope>("workspace");
  const [addingRule, setAddingRule] = useState(false);

  useEffect(() => {
    if (!open) return;
    setErrorMsg(null);
    setProbeStatus(null);
    setApiKey("");
    setRulePattern("");
    setNotifyEnabled(isNotificationsEnabled());
    setNotifySound(isNotificationSoundEnabled());
    setNotifyPerm(getNotificationPermission());
    setLoading(true);
    void Promise.all([
      getRuntimeSettings(),
      listSecurityRules().catch(() => [] as ApprovalRule[]),
    ])
      .then(([s, ruleList]) => {
        setProvider(s.llm_provider);
        setBaseUrl(s.base_url);
        setMaskedKey(s.api_key_masked);
        setReasoningModel(s.reasoning_model);
        setFastModel(s.fast_model);
        setApprovalMode(s.approval_mode);
        setRules(ruleList);
      })
      .catch((err) => {
        setErrorMsg(err instanceof Error ? err.message : "Failed to load settings");
      })
      .finally(() => setLoading(false));
  }, [open]);

  if (!open) return null;

  const handleAddRule = async () => {
    const pat = rulePattern.trim();
    if (!pat) return;
    setAddingRule(true);
    setErrorMsg(null);
    try {
      await createSecurityRule({ pattern: pat, effect: ruleEffect, scope: ruleScope });
      setRulePattern("");
      setRules(await listSecurityRules());
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to add security rule");
    } finally {
      setAddingRule(false);
    }
  };

  const handleDeleteRule = async (ruleId: string) => {
    try {
      await deleteSecurityRule(ruleId);
      setRules((prev) => prev.filter((r) => r.rule_id !== ruleId));
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to delete rule");
    }
  };

  const handleProbeModels = async () => {
    setProbing(true);
    setErrorMsg(null);
    setProbeStatus(null);
    try {
      const res = await probeProviderModels({
        base_url: baseUrl,
        api_key: apiKey.trim() || undefined,
      });
      setDiscoveredModels(res.models);
      setProbeStatus(`Connected (${res.latency_ms}ms) · ${res.models.length} models discovered`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Model discovery failed");
    } finally {
      setProbing(false);
    }
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setErrorMsg(null);
    try {
      const updated = await updateRuntimeSettings({
        llm_provider: provider,
        base_url: baseUrl,
        api_key: apiKey.trim() || undefined,
        reasoning_model: reasoningModel,
        fast_model: fastModel,
        approval_mode: approvalMode,
        persist_env: persistEnv,
      });
      onSaved(updated);
      onClose();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to save settings");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm">
      <div className="flex max-h-[88vh] w-full max-w-xl flex-col rounded-[8px] border border-[#2c2a26] bg-[#0e0e0d] shadow-2xl">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-[#1f1e1c] px-5 py-3.5">
          <div>
            <div className="font-mono-code text-[10px] uppercase tracking-[0.2em] text-[#c4a97d]">
              Runtime Configuration
            </div>
            <h2 className="font-editorial text-lg font-normal text-[#f5f3ee]">
              Model & API Settings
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

        {loading ? (
          <div className="flex items-center justify-center gap-2 py-12 text-xs text-[#858078]">
            <Loader2 className="h-4 w-4 animate-spin text-[#c4a97d]" />
            Loading configuration...
          </div>
        ) : (
          <form onSubmit={handleSave} className="overflow-y-auto p-5 space-y-4 text-xs">
            {errorMsg && (
              <div className="rounded-[5px] border border-[#a61c28]/50 bg-[#1a0d0f] px-3 py-2 text-[#e5a2a8]">
                {errorMsg}
              </div>
            )}
            {probeStatus && (
              <div className="rounded-[5px] border border-[#27382e] bg-[#0f1913] px-3 py-2 font-mono-code text-[11px] text-[#6fae8a]">
                ✓ {probeStatus}
              </div>
            )}

            {/* Quick Provider Presets */}
            <div className="space-y-1.5">
              <div className="font-mono-code text-[10px] uppercase tracking-[0.14em] text-[#7a7670]">
                Quick Presets
              </div>
              <div className="flex flex-wrap gap-1.5">
                {PROVIDER_PRESETS.map((p) => (
                  <button
                    key={p.label}
                    type="button"
                    onClick={() => {
                      setProvider(p.provider);
                      setBaseUrl(p.base_url);
                      setReasoningModel(p.reasoning_model);
                      setFastModel(p.fast_model);
                    }}
                    className="rounded-[4px] border border-[#262421] bg-[#141312] px-2.5 py-1 font-mono-code text-[11px] text-[#ccc8bf] transition hover:border-[#c4a97d]/60 hover:text-[#f5f3ee]"
                  >
                    {p.label}
                  </button>
                ))}
              </div>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <label className="space-y-1">
                <span className="font-mono-code text-[10px] uppercase tracking-wider text-[#7a7670]">
                  Provider Mode
                </span>
                <select
                  value={provider}
                  onChange={(e) =>
                    setProvider(e.target.value as "openai_compatible" | "mock")
                  }
                  className="w-full rounded-[5px] border border-[#262421] bg-[#131211] px-3 py-2 text-xs text-[#f5f3ee] outline-none focus:border-[#c4a97d]/60"
                >
                  <option value="openai_compatible">OpenAI-Compatible API</option>
                  <option value="mock">Offline Mock</option>
                </select>
              </label>

              <label className="space-y-1">
                <span className="font-mono-code text-[10px] uppercase tracking-wider text-[#7a7670]">
                  Default Approval Policy
                </span>
                <select
                  value={approvalMode}
                  onChange={(e) => setApprovalMode(e.target.value as ApprovalMode)}
                  className="w-full rounded-[5px] border border-[#262421] bg-[#131211] px-3 py-2 text-xs text-[#f5f3ee] outline-none focus:border-[#c4a97d]/60"
                >
                  <option value="suggest">Suggest (Confirm Writes & Exec)</option>
                  <option value="auto-edit">Auto-Edit (Recommended)</option>
                  <option value="full-auto">Full-Auto (Sandboxed)</option>
                </select>
              </label>
            </div>

            <label className="block space-y-1">
              <span className="font-mono-code text-[10px] uppercase tracking-wider text-[#7a7670]">
                Base URL
              </span>
              <input
                type="text"
                value={baseUrl}
                onChange={(e) => setBaseUrl(e.target.value)}
                className="w-full rounded-[5px] border border-[#262421] bg-[#131211] px-3 py-2 font-mono-code text-xs text-[#f5f3ee] outline-none focus:border-[#c4a97d]/60"
              />
            </label>

            <div className="space-y-1">
              <div className="flex items-center justify-between">
                <span className="font-mono-code text-[10px] uppercase tracking-wider text-[#7a7670]">
                  API Key {maskedKey ? `(Current: ${maskedKey})` : "(Not set)"}
                </span>
                <button
                  type="button"
                  disabled={probing || provider === "mock"}
                  onClick={() => void handleProbeModels()}
                  className="inline-flex items-center gap-1 font-mono-code text-[10px] text-[#c4a97d] hover:underline disabled:opacity-40"
                >
                  <RefreshCw className={`h-3 w-3 ${probing ? "animate-spin" : ""}`} />
                  Test & Fetch Models
                </button>
              </div>
              <input
                type="password"
                value={apiKey}
                onChange={(e) => setApiKey(e.target.value)}
                placeholder={
                  maskedKey
                    ? "Leave blank to keep existing key, or paste a new key..."
                    : "Paste your MiniMax / DeepSeek / OpenAI API key..."
                }
                className="w-full rounded-[5px] border border-[#262421] bg-[#131211] px-3 py-2 font-mono-code text-xs text-[#f5f3ee] outline-none placeholder:text-[#59554f] focus:border-[#c4a97d]/60"
              />
            </div>

            {discoveredModels.length > 0 && (
              <div className="space-y-1.5">
                <div className="font-mono-code text-[10px] uppercase tracking-wider text-[#7a7670]">
                  Available Models (click to set Reasoning / Shift-click for Fast)
                </div>
                <div className="flex flex-wrap gap-1.5 max-h-24 overflow-y-auto">
                  {discoveredModels.map((m) => (
                    <button
                      key={m}
                      type="button"
                      onClick={(e) => {
                        if (e.shiftKey) setFastModel(m);
                        else setReasoningModel(m);
                      }}
                      className={`rounded-[3px] border px-2 py-0.5 font-mono-code text-[10px] transition ${
                        m === reasoningModel || m === fastModel
                          ? "border-[#c4a97d] bg-[#1c1913] text-[#f5f3ee]"
                          : "border-[#242320] bg-[#121211] text-[#858078] hover:text-[#f5f3ee]"
                      }`}
                    >
                      {m}
                    </button>
                  ))}
                </div>
              </div>
            )}

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <label className="space-y-1">
                <span className="font-mono-code text-[10px] uppercase tracking-wider text-[#7a7670]">
                  Reasoning Model (Primary)
                </span>
                <input
                  type="text"
                  value={reasoningModel}
                  onChange={(e) => setReasoningModel(e.target.value)}
                  className="w-full rounded-[5px] border border-[#262421] bg-[#131211] px-3 py-2 font-mono-code text-xs text-[#f5f3ee] outline-none focus:border-[#c4a97d]/60"
                />
              </label>
              <label className="space-y-1">
                <span className="font-mono-code text-[10px] uppercase tracking-wider text-[#7a7670]">
                  Fast Model (Subagents / Compact)
                </span>
                <input
                  type="text"
                  value={fastModel}
                  onChange={(e) => setFastModel(e.target.value)}
                  className="w-full rounded-[5px] border border-[#262421] bg-[#131211] px-3 py-2 font-mono-code text-xs text-[#f5f3ee] outline-none focus:border-[#c4a97d]/60"
                />
              </label>
            </div>

            <label className="inline-flex items-center gap-2 text-[11px] text-[#858078] cursor-pointer">
              <input
                type="checkbox"
                checked={persistEnv}
                onChange={(e) => setPersistEnv(e.target.checked)}
                className="accent-[#c4a97d]"
              />
              Persist updated settings to local <code className="text-[#ccc8bf]">.env</code>
            </label>

            {/* Desktop Notifications Preference */}
            <div className="rounded-[5px] border border-[#1f1e1c] bg-[#121211] p-3 space-y-2">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <Bell className="h-3.5 w-3.5 text-[#c4a97d]" />
                  <span className="font-mono-code text-[10px] uppercase tracking-[0.14em] text-[#ccc8bf]">
                    Desktop Notifications
                  </span>
                </div>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={async () => {
                      const next = !notifyEnabled;
                      if (next && notifyPerm !== "granted" && notifyPerm !== "unsupported") {
                        const res = await requestNotificationPermission();
                        setNotifyPerm(res);
                      }
                      setNotifyEnabled(next);
                      setNotificationsEnabled(next);
                    }}
                    className={`rounded-[4px] border px-2 py-0.5 font-mono-code text-[10px] transition ${
                      notifyEnabled
                        ? "border-[#c4a97d]/70 bg-[#1c1913] text-[#c4a97d]"
                        : "border-[#262421] bg-[#161513] text-[#7a7670] hover:text-[#f5f3ee]"
                    }`}
                  >
                    {notifyEnabled ? "Enabled" : "Disabled"}
                  </button>
                  <button
                    type="button"
                    onClick={() =>
                      notifyDesktopEvent({
                        kind: "done",
                        title: "PRISM · Notifications Active",
                        body: "You will be notified when approvals are required or long runs complete.",
                        force: true,
                      })
                    }
                    className="rounded-[4px] border border-[#262421] bg-[#161513] px-2 py-0.5 font-mono-code text-[10px] text-[#aba69d] transition hover:border-[#c4a97d]/50 hover:text-[#f5f3ee]"
                  >
                    Test
                  </button>
                </div>
              </div>
              <div className="flex items-center justify-between text-[11px] text-[#7a7670]">
                <span>Alert on approval requests, turn completion & errors when unfocused.</span>
                <label className="inline-flex items-center gap-1.5 cursor-pointer shrink-0 ml-2">
                  <input
                    type="checkbox"
                    checked={notifySound}
                    onChange={(e) => {
                      setNotifySound(e.target.checked);
                      setNotificationSoundEnabled(e.target.checked);
                    }}
                    className="accent-[#c4a97d]"
                  />
                  <span className="font-mono-code text-[10px]">Chime</span>
                </label>
              </div>
            </div>

            {/* Persistent Command Security Rules */}
            <div className="rounded-[5px] border border-[#1f1e1c] bg-[#121211] p-3 space-y-2.5">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <Shield className="h-3.5 w-3.5 text-[#c4a97d]" />
                  <span className="font-mono-code text-[10px] uppercase tracking-[0.14em] text-[#ccc8bf]">
                    Command Approval Rules · {rules.length}
                  </span>
                </div>
                <span className="font-mono-code text-[10px] text-[#59554f]">
                  Deny overrides Full-Auto
                </span>
              </div>

              <div className="flex flex-wrap items-center gap-1.5">
                <input
                  type="text"
                  value={rulePattern}
                  onChange={(e) => setRulePattern(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault();
                      void handleAddRule();
                    }
                  }}
                  placeholder="Pattern e.g. pytest *, npm run *, git push *"
                  className="flex-1 min-w-[160px] rounded-[4px] border border-[#262421] bg-[#0d0d0c] px-2.5 py-1.5 font-mono-code text-[11px] text-[#f5f3ee] outline-none placeholder:text-[#59554f] focus:border-[#c4a97d]/60"
                />
                <select
                  value={ruleEffect}
                  onChange={(e) => setRuleEffect(e.target.value as RuleEffect)}
                  className="rounded-[4px] border border-[#262421] bg-[#0d0d0c] px-2 py-1.5 font-mono-code text-[11px] text-[#ccc8bf] outline-none"
                >
                  <option value="allow">Allow</option>
                  <option value="deny">Deny</option>
                </select>
                <select
                  value={ruleScope}
                  onChange={(e) => setRuleScope(e.target.value as RuleScope)}
                  className="rounded-[4px] border border-[#262421] bg-[#0d0d0c] px-2 py-1.5 font-mono-code text-[11px] text-[#ccc8bf] outline-none"
                >
                  <option value="workspace">Workspace</option>
                  <option value="global">Global</option>
                </select>
                <button
                  type="button"
                  disabled={addingRule || !rulePattern.trim()}
                  onClick={() => void handleAddRule()}
                  className="inline-flex items-center gap-1 rounded-[4px] border border-[#3a3328] bg-[#1a1712] px-2.5 py-1.5 font-mono-code text-[11px] text-[#c4a97d] transition hover:border-[#c4a97d] hover:text-[#f5f3ee] disabled:opacity-40"
                >
                  <Plus className="h-3 w-3" />
                  Add
                </button>
              </div>

              {rules.length > 0 && (
                <div className="divide-y divide-[#1a1917] rounded-[4px] border border-[#1f1e1c] bg-[#0a0a0a] max-h-28 overflow-y-auto">
                  {rules.map((r) => (
                    <div
                      key={r.rule_id}
                      className="flex items-center justify-between gap-2 px-2.5 py-1.5 font-mono-code text-[11px]"
                    >
                      <div className="flex items-center gap-2 min-w-0">
                        <span
                          className={`rounded-[3px] px-1.5 py-0.5 text-[9px] uppercase tracking-wider ${
                            r.effect === "deny"
                              ? "border border-[#a61c28]/50 bg-[#1a0d0f] text-[#d45b66]"
                              : "border border-[#27382e] bg-[#0f1913] text-[#6fae8a]"
                          }`}
                        >
                          {r.effect}
                        </span>
                        <span className="truncate text-[#e6e2da]">{r.pattern}</span>
                        <span className="text-[10px] text-[#59554f]">{r.scope}</span>
                      </div>
                      <button
                        type="button"
                        onClick={() => void handleDeleteRule(r.rule_id)}
                        className="rounded p-0.5 text-[#59554f] hover:text-[#d45b66]"
                        title="Remove rule"
                      >
                        <Trash2 className="h-3 w-3" />
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="flex items-center justify-end gap-2 border-t border-[#1f1e1c] pt-3.5">
              <button
                type="button"
                onClick={onClose}
                className="rounded-[5px] border border-[#262421] bg-[#141312] px-3.5 py-1.5 text-xs text-[#aba69d] hover:text-[#f5f3ee]"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={saving}
                className="inline-flex items-center gap-1.5 rounded-[5px] bg-[#f5f3ee] px-4 py-1.5 text-xs font-medium text-[#0a0a0a] transition hover:bg-[#e5e1d8] disabled:opacity-40"
              >
                {saving ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Check className="h-3.5 w-3.5" />
                )}
                Save & Apply
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
