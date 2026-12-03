"use client";

import { useState } from "react";
import {
  AlertTriangle,
  Bot,
  CheckCircle2,
  Clock,
  Code2,
  FileSearch,
  Globe,
  Layers,
  Sparkles,
} from "lucide-react";
import type { LiveEventItem } from "@/lib/types";

interface ActivityFeedProps {
  events: LiveEventItem[];
}

function formatHumanEvent(ev: LiveEventItem): {
  icon: React.ReactNode;
  title: string;
  subtitle?: string;
  tone: string;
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
        icon: <Layers className="h-4 w-4 text-blue-400" />,
        title: labels[st] || `状态更新：${st}`,
        tone: "border-blue-500/25 bg-blue-950/15",
      };
    }
    case "plan_ready":
      return {
        icon: <Sparkles className="h-4 w-4 text-amber-400" />,
        title: d.requires_approval
          ? "研究计划已生成，等待你审批确认（HITL）"
          : "研究计划已生成，自动进入并行调研",
        tone: "border-amber-500/30 bg-amber-950/15",
      };
    case "subagent_start":
      return {
        icon: <Bot className="h-4 w-4 text-indigo-400" />,
        title: `研究员 [${d.subtask_id}] 开始独立调研`,
        subtitle: String(d.question || ""),
        tone: "border-slate-800 bg-slate-900/60",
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
            <FileSearch className="h-4 w-4 text-sky-400" />
          ) : (
            <Globe className="h-4 w-4 text-cyan-400" />
          ),
        title: `${d.agent} 调用工具 ${tool}`,
        subtitle: argHint,
        tone: "border-slate-800 bg-slate-900/50",
      };
    }
    case "tool_result": {
      const ok = Boolean(d.ok);
      const art = d.artifact_id ? ` · 已卸载至 Artifact (${d.artifact_id})` : "";
      return {
        icon: ok ? (
          <CheckCircle2 className="h-4 w-4 text-emerald-400" />
        ) : (
          <AlertTriangle className="h-4 w-4 text-rose-400" />
        ),
        title: `${d.agent} 完成 ${d.tool}（${Number(d.latency_ms || 0).toFixed(0)} ms）${art}`,
        tone: ok ? "border-slate-800/80 bg-slate-900/40" : "border-rose-500/30 bg-rose-950/20",
      };
    }
    case "subagent_done":
      return {
        icon: <CheckCircle2 className="h-4 w-4 text-emerald-400" />,
        title: `研究员 [${d.subtask_id}] 调研完成，提取 ${d.evidence_count ?? 0} 条证据`,
        tone: "border-emerald-500/25 bg-emerald-950/15",
      };
    case "verification":
      return {
        icon: d.passed ? (
          <CheckCircle2 className="h-4 w-4 text-emerald-400" />
        ) : (
          <AlertTriangle className="h-4 w-4 text-amber-400" />
        ),
        title: d.revising
          ? "VerifierAgent 发现潜在偏差，正在自动触发一轮修订..."
          : d.revised
          ? "VerifierAgent 自动修订完成，事实与引用校验通过"
          : "VerifierAgent 在线事实与引用自检通过",
        subtitle: String(d.summary || ""),
        tone: d.passed
          ? "border-emerald-500/35 bg-emerald-950/20"
          : "border-amber-500/35 bg-amber-950/20",
      };
    case "followup_start":
      return {
        icon: <FileSearch className="h-4 w-4 text-blue-400" />,
        title: `启动局部追问深挖 [${d.followup_id}]`,
        subtitle: String(d.question || ""),
        tone: "border-blue-500/30 bg-blue-950/15",
      };
    case "followup_done":
      return {
        icon: <Sparkles className="h-4 w-4 text-emerald-400" />,
        title: `追问深挖完成，新增 ${d.new_evidence_count ?? 0} 条证据并已追加至报告`,
        tone: "border-emerald-500/35 bg-emerald-950/20",
      };
    case "done":
      return {
        icon: <Sparkles className="h-4 w-4 text-emerald-400" />,
        title: `深度调研报告生成完成（共 ${d.evidence_count ?? 0} 条引用 · ${d.total_tokens ?? 0} tokens）`,
        tone: "border-emerald-500/40 bg-emerald-950/20",
      };
    case "error":
      return {
        icon: <AlertTriangle className="h-4 w-4 text-rose-400" />,
        title: `执行出错：${String(d.error || "未知错误")}`,
        tone: "border-rose-500/40 bg-rose-950/25",
      };
    default:
      return {
        icon: <Bot className="h-4 w-4 text-slate-400" />,
        title: ev.event,
        subtitle: JSON.stringify(d),
        tone: "border-slate-800 bg-slate-900/50",
      };
  }
}

export function ActivityFeed({ events }: ActivityFeedProps) {
  const [devMode, setDevMode] = useState(false);

  return (
    <div className="rounded-xl border border-slate-800 bg-[#0b0e14] p-4 space-y-3">
      <div className="flex items-center justify-between border-b border-slate-800/80 pb-2.5">
        <span className="text-xs font-medium text-slate-300">
          实时调研进度（共 {events.length} 条事件）
        </span>
        <button
          type="button"
          onClick={() => setDevMode((v) => !v)}
          className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-[11px] font-medium transition ${
            devMode
              ? "border-blue-500/50 bg-blue-500/15 text-blue-300"
              : "border-slate-700 bg-slate-900 text-slate-400 hover:text-slate-200"
          }`}
        >
          <Code2 className="h-3.5 w-3.5" />
          {devMode ? "切换为人类可读视图" : "开发者 JSON 视图"}
        </button>
      </div>

      <div className="space-y-2 max-h-[460px] overflow-y-auto pr-1">
        {events.length === 0 ? (
          <div className="py-8 text-center text-xs text-slate-500">
            暂无实时 SSE 事件（新建调研或在 HITL 审批后将实时显示）
          </div>
        ) : devMode ? (
          events.map((ev) => (
            <div
              key={ev.id}
              className="flex items-start gap-3 rounded-lg border border-slate-800/70 bg-slate-900/50 px-3 py-2 font-mono text-xs"
            >
              <span className="inline-flex items-center gap-1 text-slate-500 shrink-0">
                <Clock className="h-3 w-3" />
                {ev.receivedAt}
              </span>
              <span className="rounded bg-blue-500/15 px-1.5 py-0.5 text-blue-300 shrink-0">
                {ev.event}
              </span>
              <span className="text-slate-300 break-all">{JSON.stringify(ev.data)}</span>
            </div>
          ))
        ) : (
          events.map((ev) => {
            const view = formatHumanEvent(ev);
            return (
              <div
                key={ev.id}
                className={`flex items-start gap-3 rounded-lg border px-3.5 py-2.5 ${view.tone}`}
              >
                <div className="mt-0.5 shrink-0">{view.icon}</div>
                <div className="min-w-0 flex-1">
                  <div className="text-xs font-medium text-slate-100">{view.title}</div>
                  {view.subtitle && (
                    <div className="mt-0.5 text-[11px] text-slate-400 truncate">
                      {view.subtitle}
                    </div>
                  )}
                </div>
                <span className="text-[10px] font-mono text-slate-500 shrink-0">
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
