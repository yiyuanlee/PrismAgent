"use client";

import type { TracesResponse } from "@/lib/types";

interface TracePanelProps {
  traces: TracesResponse | null;
}

export function TracePanel({ traces }: TracePanelProps) {
  if (!traces) {
    return (
      <div className="rounded-[5px] border border-dashed border-[#242320] p-6 text-center text-xs text-[#59554f]">
        No trace metrics recorded yet.
      </div>
    );
  }

  const { summary } = traces;

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-2">
        <MetricCard label="LLM Calls" value={String(summary.llm_calls)} />
        <MetricCard label="Tool Calls" value={String(summary.tool_calls)} />
        <MetricCard label="Total Tokens" value={summary.total_tokens.toLocaleString()} />
        <MetricCard
          label="Est. Cost"
          value={`$${summary.estimated_cost_usd.toFixed(5)}`}
          accent
        />
      </div>

      <div className="overflow-x-auto rounded-[5px] border border-[#1f1e1c] bg-[#0a0a0a]">
        <table className="w-full text-left text-[11px]">
          <thead className="border-b border-[#22211f] bg-[#131211] text-[10px] uppercase tracking-[0.08em] text-[#7a7670]">
            <tr>
              <th className="px-2.5 py-2 font-medium">Step</th>
              <th className="px-2.5 py-2 font-medium">Model / Tool</th>
              <th className="px-2.5 py-2 font-medium text-right">Tokens</th>
              <th className="px-2.5 py-2 font-medium text-right">Latency</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[#1a1917] font-mono-code">
            {traces.traces.map((t, idx) => (
              <tr key={idx} className="hover:bg-[#131211]">
                <td className="px-2.5 py-2 text-[#ccc8bf]">{t.step_type}</td>
                <td className="px-2.5 py-2 text-[#858078] truncate max-w-[140px]">
                  {t.model || String(t.detail.tool || "-")}
                </td>
                <td className="px-2.5 py-2 text-right text-[#aba69d]">
                  {t.prompt_tokens + t.completion_tokens || "-"}
                </td>
                <td className="px-2.5 py-2 text-right text-[#7a7670]">
                  {t.latency_ms ? `${Math.round(t.latency_ms)}ms` : "-"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function MetricCard({
  label,
  value,
  accent = false,
}: {
  label: string;
  value: string;
  accent?: boolean;
}) {
  return (
    <div className="rounded-[5px] border border-[#1f1e1c] bg-[#10100f] p-3">
      <div className="text-[10px] uppercase tracking-[0.12em] text-[#7a7670]">{label}</div>
      <div
        className={`mt-1 font-mono-code text-sm font-semibold ${
          accent ? "text-[#c4a97d]" : "text-[#f5f3ee]"
        }`}
      >
        {value}
      </div>
    </div>
  );
}
