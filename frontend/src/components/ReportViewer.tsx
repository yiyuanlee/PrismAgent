"use client";

import { useMemo, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  Check,
  Copy,
  Download,
  ExternalLink,
  Loader2,
  Send,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import type { Evidence, VerificationResult } from "@/lib/types";

interface ReportViewerProps {
  topic: string;
  report: string;
  evidences: Evidence[];
  status: string;
  isStreaming: boolean;
  verification?: VerificationResult | null;
  followUpLoading?: boolean;
  onFollowUp?: (question: string) => Promise<void>;
}

/**
 * Convert standalone inline citations like [1] or [12] into interactive anchor links [1](#cite-1),
 * without touching existing markdown links [text](url).
 */
function linkifyCitations(markdown: string): string {
  return markdown.replace(/\[(\d+)\](?!\()/g, "[$1](#cite-$1)");
}

export function ReportViewer({
  topic,
  report,
  evidences,
  status,
  isStreaming,
  verification,
  followUpLoading = false,
  onFollowUp,
}: ReportViewerProps) {
  const [activeCiteId, setActiveCiteId] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [followUpText, setFollowUpText] = useState("");
  const cardRefs = useRef<Record<string, HTMLDivElement | null>>({});

  const evidenceMap = useMemo(() => {
    const map = new Map<string, Evidence>();
    for (const ev of evidences) {
      map.set(ev.id, ev);
    }
    return map;
  }, [evidences]);

  const linkedReport = useMemo(() => linkifyCitations(report), [report]);
  const activeEvidence = activeCiteId ? evidenceMap.get(activeCiteId) ?? null : null;

  const focusCitation = (citeId: string) => {
    setActiveCiteId(citeId);
    const el = cardRefs.current[citeId];
    if (el) {
      el.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  };

  const handleCopy = async () => {
    if (!report) return;
    await navigator.clipboard.writeText(report);
    setCopied(true);
    setTimeout(() => setCopied(false), 1800);
  };

  const handleDownload = () => {
    if (!report) return;
    const safeName =
      topic
        .toLowerCase()
        .replace(/[^a-z0-9\u4e00-\u9fa5]+/g, "-")
        .replace(/^-|-$/g, "")
        .slice(0, 48) || "prismagent-report";
    const blob = new Blob([report], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${safeName}.md`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
      {/* Main Report Column */}
      <div className="lg:col-span-2 rounded-xl border border-slate-800 bg-slate-900/60 flex flex-col">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 px-5 py-3">
          <div className="flex flex-wrap items-center gap-2 text-xs">
            {isStreaming ? (
              <span className="inline-flex items-center gap-1.5 rounded-full bg-blue-500/15 px-2.5 py-0.5 text-blue-300 font-medium">
                <Loader2 className="h-3 w-3 animate-spin" />
                正在实时流式撰写报告...
              </span>
            ) : status === "verifying" ? (
              <span className="inline-flex items-center gap-1.5 rounded-full bg-amber-500/15 px-2.5 py-0.5 text-amber-300 font-medium">
                <Loader2 className="h-3 w-3 animate-spin" />
                VerifierAgent 正在核验事实与引用...
              </span>
            ) : verification ? (
              <span
                title={verification.summary}
                className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 font-medium ${
                  verification.passed
                    ? "bg-emerald-500/15 text-emerald-300"
                    : "bg-amber-500/15 text-amber-300"
                }`}
              >
                <ShieldCheck className="h-3.5 w-3.5" />
                {verification.revised
                  ? "已自动反思修订并通过自检"
                  : verification.passed
                  ? "事实与引用自检通过"
                  : "存在待核验声明"}
              </span>
            ) : report ? (
              <span className="inline-flex items-center gap-1.5 text-slate-400">
                <Sparkles className="h-3.5 w-3.5 text-emerald-400" />
                点击正文中的 <span className="font-mono text-blue-300">[1]</span> 可联动定位右侧来源
              </span>
            ) : (
              <span className="text-slate-500">等待报告生成...</span>
            )}
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={!report}
              onClick={handleCopy}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1 text-xs text-slate-200 hover:bg-slate-800 disabled:opacity-40"
            >
              {copied ? (
                <>
                  <Check className="h-3.5 w-3.5 text-emerald-400" />
                  已复制
                </>
              ) : (
                <>
                  <Copy className="h-3.5 w-3.5" />
                  复制 Markdown
                </>
              )}
            </button>
            <button
              type="button"
              disabled={!report}
              onClick={handleDownload}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1 text-xs text-slate-200 hover:bg-slate-800 disabled:opacity-40"
            >
              <Download className="h-3.5 w-3.5" />
              导出 .md
            </button>
          </div>
        </div>

        <div className="p-6">
          {report ? (
            <article className="markdown-body">
              <ReactMarkdown
                remarkPlugins={[remarkGfm]}
                components={{
                  table: ({ children, ...props }) => (
                    <div className="markdown-table-wrap">
                      <table {...props}>{children}</table>
                    </div>
                  ),
                  a: ({ href, children }) => {
                    if (href?.startsWith("#cite-")) {
                      const citeId = href.replace("#cite-", "");
                      const isSelected = activeCiteId === citeId;
                      return (
                        <button
                          type="button"
                          onClick={() => focusCitation(citeId)}
                          onMouseEnter={() => setActiveCiteId(citeId)}
                          className={`mx-0.5 inline-flex items-center rounded px-1.5 py-0.5 font-mono text-[11px] font-semibold transition cursor-pointer ${
                            isSelected
                              ? "bg-blue-500 text-white shadow-sm"
                              : "bg-blue-500/20 text-blue-300 hover:bg-blue-500/40"
                          }`}
                          title={evidenceMap.get(citeId)?.title || `查看证据 [${citeId}]`}
                        >
                          [{children}]
                        </button>
                      );
                    }
                    return (
                      <a href={href} target="_blank" rel="noreferrer">
                        {children}
                      </a>
                    );
                  },
                }}
              >
                {linkedReport}
              </ReactMarkdown>
              {isStreaming && (
                <span className="inline-block h-4 w-2 animate-pulse bg-blue-400 align-middle ml-1" />
              )}
            </article>
          ) : (
            <div className="py-12 text-center text-sm text-slate-400">
              报告尚未生成（当前状态：{status}）
            </div>
          )}
        </div>

        {/* Follow-up Deep Dive Box */}
        {status === "completed" && onFollowUp && (
          <form
            onSubmit={async (e) => {
              e.preventDefault();
              if (!followUpText.trim() || followUpLoading) return;
              const q = followUpText.trim();
              setFollowUpText("");
              await onFollowUp(q);
            }}
            className="border-t border-slate-800 bg-slate-950/60 p-4 space-y-2.5 rounded-b-xl"
          >
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <span className="font-medium text-slate-300">
                追问与局部深挖（复用当前证据库 + 定向补充检索）
              </span>
              <div className="flex flex-wrap gap-1.5">
                {[
                  "补充最新成本与延迟量化数据对比",
                  "展开分析生产落地风险与反例",
                ].map((preset) => (
                  <button
                    key={preset}
                    type="button"
                    onClick={() => setFollowUpText(preset)}
                    className="rounded-full border border-slate-800 bg-slate-900 px-2.5 py-0.5 text-[11px] text-slate-400 hover:border-slate-600 hover:text-slate-200"
                  >
                    {preset}
                  </button>
                ))}
              </div>
            </div>
            <div className="flex gap-2">
              <input
                type="text"
                value={followUpText}
                onChange={(e) => setFollowUpText(e.target.value)}
                placeholder="针对报告中的某一部分继续深挖..."
                className="flex-1 rounded-lg border border-slate-700 bg-slate-900 px-3.5 py-2 text-xs text-slate-100 outline-none focus:border-blue-500 placeholder:text-slate-500"
              />
              <button
                type="submit"
                disabled={followUpLoading || !followUpText.trim()}
                className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-4 py-2 text-xs font-medium text-white hover:bg-blue-500 disabled:opacity-50"
              >
                {followUpLoading ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Send className="h-3.5 w-3.5" />
                )}
                定向深挖
              </button>
            </div>
          </form>
        )}
      </div>

      {/* Right Evidence Panel with Active Citation Preview */}
      <div className="space-y-3">
        <div className="flex items-center justify-between">
          <span className="text-xs font-semibold uppercase tracking-wider text-slate-400">
            溯源证据库 ({evidences.length})
          </span>
          {activeEvidence && (
            <button
              type="button"
              onClick={() => setActiveCiteId(null)}
              className="text-[11px] text-slate-400 hover:text-slate-200"
            >
              清除高亮
            </button>
          )}
        </div>

        {activeEvidence && (
          <div className="rounded-xl border border-blue-500/60 bg-blue-950/35 p-3.5 space-y-1.5">
            <div className="flex items-center justify-between">
              <span className="text-[11px] font-semibold text-blue-300">
                当前聚焦来源 [{activeEvidence.id}]
              </span>
              {activeEvidence.url && (
                <a
                  href={activeEvidence.url}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1 text-[11px] text-blue-300 hover:underline"
                >
                  打开原文 <ExternalLink className="h-3 w-3" />
                </a>
              )}
            </div>
            <div className="text-xs font-semibold text-slate-100">{activeEvidence.title}</div>
            <p className="text-[11px] text-slate-300 leading-relaxed">{activeEvidence.snippet}</p>
          </div>
        )}

        <div className="space-y-2.5 max-h-[680px] overflow-y-auto pr-1">
          {evidences.length === 0 ? (
            <div className="rounded-xl border border-slate-800 bg-slate-900/40 p-4 text-xs text-slate-500">
              等待 Sub-Agent 收集证据...
            </div>
          ) : (
            evidences.map((ev) => {
              const isHighlighted = activeCiteId === ev.id;
              return (
                <div
                  key={ev.id}
                  ref={(el) => {
                    cardRefs.current[ev.id] = el;
                  }}
                  onClick={() => setActiveCiteId(ev.id)}
                  className={`rounded-xl border p-3.5 space-y-1.5 transition cursor-pointer ${
                    isHighlighted
                      ? "border-blue-500 bg-blue-950/30 ring-1 ring-blue-500/50"
                      : "border-slate-800 bg-slate-900/70 hover:border-slate-700"
                  }`}
                >
                  <div className="flex items-start justify-between gap-2">
                    <span className="rounded bg-blue-600/20 px-1.5 py-0.5 font-mono text-[11px] text-blue-300">
                      [{ev.id}]
                    </span>
                    {ev.url && (
                      <a
                        href={ev.url}
                        target="_blank"
                        rel="noreferrer"
                        onClick={(e) => e.stopPropagation()}
                        className="inline-flex items-center gap-1 text-[11px] text-blue-400 hover:underline"
                      >
                        来源 <ExternalLink className="h-3 w-3" />
                      </a>
                    )}
                  </div>
                  <div className="text-xs font-semibold text-slate-200">{ev.title}</div>
                  <p className="text-[11px] text-slate-400 leading-relaxed">{ev.snippet}</p>
                </div>
              );
            })
          )}
        </div>
      </div>
    </div>
  );
}
