"use client";

import { useState } from "react";
import { AlertTriangle, Check, Clock, Code2, Globe, Layers, Search } from "lucide-react";
import type { LiveEventItem } from "@/lib/types";

interface ActivityFeedProps {
  events: LiveEventItem[];
}

function formatHumanEvent(ev: LiveEventItem): {
  icon: React.ReactNode;
  title: string;
  subtitle?: string;
  accent: string;
} {
  const d = ev.data;
  switch (ev.event) {
    case "status": {
      const st = String(d.status || "");
      const labels: Record<string, string> = {
        planning: "PlannerAgent 正在拆解调研问题...",
        researching: `正在并行拉起 ${d.subtask_count ?? ""} 个隔离 Sub-Agent 开展调研`,
        synthesizing: `已汇总 ${d.evidence_count ?? 0} 条证据，SynthesizerAgent 正在撰写报告`,
        verifying: "VerifierAgent 正在执行在线事实与引用自检...",
      };
      return {
        icon: <Layers className="h-3.5 w-3.5 text-[#c4a97d]" />,
        title: labels[st] || `状态更新：${st}`,
        accent: "border-[#242320] bg-[#111110]",
      };
    }
    case "plan_ready":
      return {
        icon: <Layers className="h-3.5 w-3.5 text-[#c4a97d]" />,
        title: d.requires_approval
          ? "研究计划已生成，等待人工审批确认（HITL）"
          : "研究计划已生成，自动进入并行调研",
        accent: "border-[#332e26] bg-[#131210]",
      };
    case "subagent_start":
      return {
        icon: <Search className="h-3.5 w-3.5 text-[#aba69d]" />,
        title: `研究员 [${d.subtask_id}] 开始独立调研`,
        subtitle: String(d.question || ""),
        accent: "border-[#1f1e1c] bg-[#0e0e0d]",
      };
    case "tool_call": {
      const tool = String(d.tool || "");
      const args = (d.arguments as Record<string, unknown>) || {};
      const argHint = args.query
        ? `搜索：${String(args.query)}`
        : args.url
        ? `读取网页：${String(args.url)}`
        : JSON.stringify(args);
      return {
        icon:
          tool === "web_search" ? (
            <Search className="h-3.5 w-3.5 text-[#858078]" />
          ) : (
            <Globe className="h-3.5 w-3.5 text-[#858078]" />
          ),
        title: `${d.agent} · ${tool}`,
        subtitle: argHint,
        accent: "border-[#1d1c1a] bg-[#0d0d0c]",
      };
    }
    case "tool_result": {
      const ok = Boolean(d.ok);
      const art = d.artifact_id ? ` · Artifact (${d.artifact_id})` : "";
      return {
        icon: ok ? (
          <Check className="h-3.5 w-3.5 text-[#6fae8a]" />
        ) : (
          <AlertTriangle className="h-3.5 w-3.5 text-[#d45b66]" />
        ),
        title: `${d.agent} 完成 ${d.tool}（${Number(d.latency_ms || 0).toFixed(0)} ms）${art}`,
        accent: ok ? "border-[#1b1a18] bg-[#0b0b0a]" : "border-[#a61c28]/40 bg-[#1a0d0f]",
      };
    }
    case "subagent_done":
      return {
        icon: <Check className="h-3.5 w-3.5 text-[#6fae8a]" />,
        title: `研究员 [${d.subtask_id}] 调研完成，提取 ${d.evidence_count ?? 0} 条证据`,
        accent: "border-[#242320] bg-[#10100f]",
      };
    case "verification":
      return {
        icon: d.passed ? (
          <Check className="h-3.5 w-3.5 text-[#6fae8a]" />
        ) : (
          <AlertTriangle className="h-3.5 w-3.5 text-[#c4a97d]" />
        ),
        title: d.revising
          ? "VerifierAgent 发现潜在偏差，正在自动触发一轮修订..."
          : d.revised
          ? "VerifierAgent 自动修订完成，事实与引用校验通过"
          : "VerifierAgent 在线事实与引用自检通过",
        subtitle: String(d.summary || ""),
        accent: "border-[#2a2722] bg-[#12110f]",
      };
    case "followup_start":
      return {
        icon: <Search className="h-3.5 w-3.5 text-[#c4a97d]" />,
        title: `启动局部追问深挖 [${d.followup_id}]`,
        subtitle: String(d.question || ""),
        accent: "border-[#242320] bg-[#111110]",
      };
    case "followup_done":
      return {
        icon: <Check className="h-3.5 w-3.5 text-[#6fae8a]" />,
        title: `追问深挖完成，新增 ${d.new_evidence_count ?? 0} 条证据并已追加至报告`,
        accent: "border-[#242320] bg-[#10100f]",
      };
    case "done":
      return {
        icon: <Check className="h-3.5 w-3.5 text-[#c4a97d]" />,
        title: `深度调研报告生成完成（${d.evidence_count ?? 0} 条引用 · ${d.total_tokens ?? 0} tokens）`,
        accent: "border-[#332e26] bg-[#131210]",
      };
    case "error":
      return {
        icon: <AlertTriangle className="h-3.5 w-3.5 text-[#d45b66]" />,
        title: `执行出错：${String(d.error || "未知错误")}`,
        accent: "border-[#a61c28]/50 bg-[#1a0d0f]",
      };
    default:
      return {
        icon: <Layers className="h-3.5 w-3.5 text-[#7a7670]" />,
        title: ev.event,
        subtitle: JSON.stringify(d),
        accent: "border-[#1d1c1a] bg-[#0e0e0d]",
      };
  }
}

export function ActivityFeed({ events }: ActivityFeedProps) {
  const [devMode, setDevMode] = useState(false);

  return (
    <div className="rounded-[6px] border border-[#1f1e1c] bg-[#0c0c0b] p-4 space-y-3">
      <div className="flex items-center justify-between border-b border-[#1f1e1c] pb-2.5">
        <span className="font-mono-code text-[11px] uppercase tracking-[0.12em] text-[#858078]">
          Live Event Stream · {events.length}
        </span>
        <button
          type="button"
          onClick={() => setDevMode((v) => !v)}
          className={`inline-flex items-center gap-1.5 rounded-[4px] border px-2.5 py-1 font-mono-code text-[11px] transition ${
            devMode
              ? "border-[#c4a97d]/50 bg-[#1a1712] text-[#c4a97d]"
              : "border-[#262421] bg-[#141312] text-[#858078] hover:text-[#f5f3ee]"
          }`}
        >
          <Code2 className="h-3 w-3" />
          {devMode ? "Readable View" : "Raw JSON"}
        </button>
      </div>

      <div className="space-y-1.5 max-h-[480px] overflow-y-auto pr-1">
        {events.length === 0 ? (
          <div className="py-10 text-center text-xs text-[#59554f]">
            No SSE events yet. Start a research task to stream progress.
          </div>
        ) : devMode ? (
          events.map((ev) => (
            <div
              key={ev.id}
              className="flex items-start gap-3 rounded-[4px] border border-[#1d1c1a] bg-[#0a0a0a] px-3 py-2 font-mono-code text-[11px]"
            >
              <span className="inline-flex items-center gap-1 text-[#59554f] shrink-0">
                <Clock className="h-3 w-3" />
                {ev.receivedAt}
              </span>
              <span className="text-[#c4a97d] shrink-0">{ev.event}</span>
              <span className="text-[#aba69d] break-all">{JSON.stringify(ev.data)}</span>
            </div>
          ))
        ) : (
          events.map((ev) => {
            const view = formatHumanEvent(ev);
            return (
              <div
                key={ev.id}
                className={`flex items-start gap-3 rounded-[5px] border px-3.5 py-2.5 ${view.accent}`}
              >
                <div className="mt-0.5 shrink-0">{view.icon}</div>
                <div className="min-w-0 flex-1">
                  <div className="text-xs font-medium text-[#e6e2da]">{view.title}</div>
                  {view.subtitle && (
                    <div className="mt-0.5 text-[11px] text-[#7a7670] truncate">
                      {view.subtitle}
                    </div>
                  )}
                </div>
                <span className="font-mono-code text-[10px] text-[#59554f] shrink-0">
                  {ev.receivedAt}
                </span>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}
