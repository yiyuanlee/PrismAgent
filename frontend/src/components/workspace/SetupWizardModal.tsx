"use client";

import { useState } from "react";
import { ArrowRight, Check, Loader2, RefreshCw, X } from "lucide-react";
import { probeProviderModels, updateRuntimeSettings } from "@/lib/api";
import type { RuntimeSettings } from "@/lib/types";

interface SetupWizardModalProps {
  open: boolean;
  onClose: () => void;
  onCompleted: (settings: RuntimeSettings) => void;
}

const PRESETS = [
  {
    id: "minimax-cn",
    label: "MiniMax Token Plan (CN)",
    base_url: "https://api.minimaxi.com/v1",
    reasoning_model: "MiniMax-M4",
    fast_model: "MiniMax-M3.1-Flash",
  },
  {
    id: "minimax-global",
    label: "MiniMax Global",
    base_url: "https://api.minimax.io/v1",
    reasoning_model: "MiniMax-M4",
    fast_model: "MiniMax-M3.1-Flash",
  },
  {
    id: "deepseek",
    label: "DeepSeek",
    base_url: "https://api.deepseek.com/v1",
    reasoning_model: "deepseek-reasoner",
    fast_model: "deepseek-chat",
  },
  {
    id: "openai",
    label: "OpenAI",
    base_url: "https://api.openai.com/v1",
    reasoning_model: "gpt-4o",
    fast_model: "gpt-4o-mini",
  },
];

export function SetupWizardModal({ open, onClose, onCompleted }: SetupWizardModalProps) {
  const [presetId, setPresetId] = useState("minimax-cn");
  const [baseUrl, setBaseUrl] = useState("https://api.minimaxi.com/v1");
  const [apiKey, setApiKey] = useState("");
  const [reasoningModel, setReasoningModel] = useState("MiniMax-M4");
  const [fastModel, setFastModel] = useState("MiniMax-M3.1-Flash");
  const [discoveredModels, setDiscoveredModels] = useState<string[]>([]);
  const [probing, setProbing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [probeOk, setProbeOk] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  if (!open) return null;

  const handleSelectPreset = (p: (typeof PRESETS)[number]) => {
    setPresetId(p.id);
    setBaseUrl(p.base_url);
    setReasoningModel(p.reasoning_model);
    setFastModel(p.fast_model);
    setProbeOk(null);
    setErrorMsg(null);
  };

  const handleProbe = async () => {
    if (!apiKey.trim()) {
      setErrorMsg("Please enter an API key first.");
      return;
    }
    setProbing(true);
    setErrorMsg(null);
    setProbeOk(null);
    try {
      const res = await probeProviderModels({
        base_url: baseUrl,
        api_key: apiKey.trim(),
      });
      setDiscoveredModels(res.models);
      setProbeOk(`Verified (${res.latency_ms}ms) · ${res.models.length} models ready`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Connection failed");
    } finally {
      setProbing(false);
    }
  };

  const handleFinish = async (useMock = false) => {
    setSaving(true);
    setErrorMsg(null);
    try {
      const updated = await updateRuntimeSettings(
        useMock
          ? {
              llm_provider: "mock",
              persist_env: false,
            }
          : {
              llm_provider: "openai_compatible",
              base_url: baseUrl,
              api_key: apiKey.trim() || undefined,
              reasoning_model: reasoningModel,
              fast_model: fastModel,
              persist_env: true,
            }
      );
      onCompleted(updated);
      onClose();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to save configuration");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4 backdrop-blur-sm">
      <div className="w-full max-w-lg rounded-[8px] border border-[#2c2a26] bg-[#0e0e0d] shadow-2xl">
        {/* Couture Header */}
        <div className="flex items-start justify-between border-b border-[#1f1e1c] px-6 py-4">
          <div className="space-y-1">
            <div className="font-mono-code text-[10px] uppercase tracking-[0.24em] text-[#c4a97d]">
              PRISM · First-Time Setup
            </div>
            <h2 className="font-editorial text-2xl font-normal text-[#f5f3ee]">
              Connect Your Model Provider
            </h2>
            <p className="text-xs text-[#858078]">
              Configure your API key once — saved locally to <code className="text-[#ccc8bf]">.env</code> and hot-loaded immediately.
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded p-1 text-[#7a7670] transition hover:bg-[#1a1917] hover:text-[#f5f3ee]"
            title="Dismiss"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="p-6 space-y-4 text-xs">
          {errorMsg && (
            <div className="rounded-[5px] border border-[#a61c28]/50 bg-[#1a0d0f] px-3 py-2 text-[#e5a2a8]">
              {errorMsg}
            </div>
          )}
          {probeOk && (
            <div className="rounded-[5px] border border-[#27382e] bg-[#0f1913] px-3 py-2 font-mono-code text-[11px] text-[#6fae8a]">
              ✓ {probeOk}
            </div>
          )}

          {/* Step 1: Provider Preset */}
          <div className="space-y-1.5">
            <div className="font-mono-code text-[10px] uppercase tracking-[0.16em] text-[#7a7670]">
              1 · Provider Preset
            </div>
            <div className="grid grid-cols-2 gap-2">
              {PRESETS.map((p) => {
                const active = presetId === p.id;
                return (
                  <button
                    key={p.id}
                    type="button"
                    onClick={() => handleSelectPreset(p)}
                    className={`rounded-[5px] border px-3 py-2 text-left transition ${
                      active
                        ? "border-[#c4a97d]/70 bg-[#181612] text-[#f5f3ee]"
                        : "border-[#242320] bg-[#121211] text-[#9f9a91] hover:border-[#383530] hover:text-[#f5f3ee]"
                    }`}
                  >
                    <div className="font-medium">{p.label}</div>
                    <div className="mt-0.5 truncate font-mono-code text-[10px] text-[#6f6a63]">
                      {p.reasoning_model}
                    </div>
                  </button>
                );
              })}
            </div>
          </div>

          {/* Step 2: Endpoint & API Key */}
          <div className="space-y-2.5">
            <div className="font-mono-code text-[10px] uppercase tracking-[0.16em] text-[#7a7670]">
              2 · Credentials & Verification
            </div>
            <input
              type="text"
              value={baseUrl}
              onChange={(e) => setBaseUrl(e.target.value)}
              placeholder="https://api.minimaxi.com/v1"
              className="w-full rounded-[5px] border border-[#262421] bg-[#131211] px-3 py-2 font-mono-code text-xs text-[#f5f3ee] outline-none focus:border-[#c4a97d]/60"
            />
            <div className="flex gap-2">
              <input
                type="password"
                value={apiKey}
                onChange={(e) => setApiKey(e.target.value)}
                placeholder="Paste your API key..."
                className="flex-1 rounded-[5px] border border-[#262421] bg-[#131211] px-3 py-2 font-mono-code text-xs text-[#f5f3ee] outline-none placeholder:text-[#59554f] focus:border-[#c4a97d]/60"
              />
              <button
                type="button"
                disabled={probing || !apiKey.trim()}
                onClick={() => void handleProbe()}
                className="inline-flex items-center gap-1.5 rounded-[5px] border border-[#3a3328] bg-[#1a1712] px-3 py-2 font-mono-code text-[11px] text-[#c4a97d] transition hover:border-[#c4a97d] hover:text-[#f5f3ee] disabled:opacity-40"
              >
                <RefreshCw className={`h-3 w-3 ${probing ? "animate-spin" : ""}`} />
                Test
              </button>
            </div>
          </div>

          {discoveredModels.length > 0 && (
            <div className="flex flex-wrap gap-1.5 max-h-20 overflow-y-auto">
              {discoveredModels.slice(0, 12).map((m) => (
                <button
                  key={m}
                  type="button"
                  onClick={() => setReasoningModel(m)}
                  className={`rounded-[3px] border px-2 py-0.5 font-mono-code text-[10px] transition ${
                    m === reasoningModel
                      ? "border-[#c4a97d] bg-[#1c1913] text-[#f5f3ee]"
                      : "border-[#242320] bg-[#121211] text-[#858078] hover:text-[#f5f3ee]"
                  }`}
                >
                  {m}
                </button>
              ))}
            </div>
          )}

          {/* Step 3: Models */}
          <div className="grid grid-cols-2 gap-2.5">
            <label className="space-y-1">
              <span className="font-mono-code text-[10px] uppercase tracking-wider text-[#7a7670]">
                Reasoning Model
              </span>
              <input
                type="text"
                value={reasoningModel}
                onChange={(e) => setReasoningModel(e.target.value)}
                className="w-full rounded-[5px] border border-[#262421] bg-[#131211] px-3 py-1.5 font-mono-code text-xs text-[#f5f3ee] outline-none focus:border-[#c4a97d]/60"
              />
            </label>
            <label className="space-y-1">
              <span className="font-mono-code text-[10px] uppercase tracking-wider text-[#7a7670]">
                Fast Model
              </span>
              <input
                type="text"
                value={fastModel}
                onChange={(e) => setFastModel(e.target.value)}
                className="w-full rounded-[5px] border border-[#262421] bg-[#131211] px-3 py-1.5 font-mono-code text-xs text-[#f5f3ee] outline-none focus:border-[#c4a97d]/60"
              />
            </label>
          </div>

          {/* Actions */}
          <div className="flex items-center justify-between border-t border-[#1f1e1c] pt-4">
            <button
              type="button"
              disabled={saving}
              onClick={() => void handleFinish(true)}
              className="font-mono-code text-[11px] text-[#7a7670] transition hover:text-[#ccc8bf]"
            >
              Continue in Offline Mock
            </button>
            <button
              type="button"
              disabled={saving || !apiKey.trim()}
              onClick={() => void handleFinish(false)}
              className="inline-flex items-center gap-1.5 rounded-[5px] bg-[#f5f3ee] px-4 py-2 text-xs font-medium text-[#0a0a0a] transition hover:bg-[#e5e1d8] disabled:opacity-40"
            >
              {saving ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : probeOk ? (
                <Check className="h-3.5 w-3.5" />
              ) : (
                <ArrowRight className="h-3.5 w-3.5" />
              )}
              Save & Enter Workspace
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
