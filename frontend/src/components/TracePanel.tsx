"use client";

import type { TracesResponse } from "@/lib/types";

interface TracePanelProps {
  traces: TracesResponse | null;
}

export function TracePanel({ traces }: TracePanelProps) {
  if (!traces) {
    return (
      <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-8 text-center text-sm text-slate-400">
        暂无 Trace 记录，请先启动或选择一个研究会话。
      </div>
    );
  }

  const { summary } = traces;

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
        <MetricCard label="Total Tokens" value={summary.total_tokens.toLocaleString()} />
        <MetricCard label="Est. Cost" value={`$${summary.estimated_cost_usd.toFixed(5)}`} />
        <MetricCard label="LLM Calls" value={String(summary.llm_calls)} />
        <MetricCard label="Tool Calls" value={String(summary.tool_calls)} />
        <MetricCard
          label="Compactions / Guardrails"
          value={`${summary.compactions} / ${summary.guardrails}`}
        />
      </div>

      <div className="overflow-x-auto rounded-xl border border-slate-800 bg-slate-900/60">
        <table className="w-full text-left text-xs">
          <thead className="border-b border-slate-800 bg-slate-900 text-slate-400">
            <tr>
              <th className="px-3.5 py-2.5 font-medium">Agent</th>
              <th className="px-3.5 py-2.5 font-medium">Step</th>
              <th className="px-3.5 py-2.5 font-medium">Model / Tool</th>
              <th className="px-3.5 py-2.5 font-medium">Tokens (In/Out)</th>
              <th className="px-3.5 py-2.5 font-medium">Latency</th>
              <th className="px-3.5 py-2.5 font-medium">Status</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800/70">
            {traces.traces.map((t, idx) => (
              <tr key={`${t.created_at}-${idx}`} className="hover:bg-slate-800/40">
                <td className="px-3.5 py-2 font-mono text-slate-200">{t.agent_name}</td>
                <td className="px-3.5 py-2">
                  <span className="rounded bg-slate-800 px-2 py-0.5 text-slate-300">
                    {t.step_type}
                  </span>
                </td>
                <td className="px-3.5 py-2 font-mono text-slate-300">
                  {t.model || String(t.detail.tool || t.detail.reason || "-")}
                </td>
                <td className="px-3.5 py-2 font-mono text-slate-400">
                  {t.prompt_tokens > 0 || t.completion_tokens > 0
                    ? `${t.prompt_tokens} / ${t.completion_tokens}`
                    : "-"}
                </td>
                <td className="px-3.5 py-2 font-mono text-slate-300">
                  {t.latency_ms.toFixed(1)} ms
                </td>
                <td className="px-3.5 py-2">
                  <span
                    className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${
                      t.status === "ok"
                        ? "bg-emerald-500/15 text-emerald-300"
                        : t.status === "fallback"
                        ? "bg-amber-500/15 text-amber-300"
                        : "bg-rose-500/15 text-rose-300"
                    }`}
                  >
                    {t.status}
                  </span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function MetricCard({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-3.5">
      <div className="text-[11px] uppercase tracking-wider text-slate-400">{label}</div>
      <div className="mt-1 text-lg font-semibold font-mono text-slate-100">{value}</div>
    </div>
  );
}
