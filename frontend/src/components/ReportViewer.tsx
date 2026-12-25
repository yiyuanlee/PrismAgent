"use client";

import { useMemo, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  ArrowRight,
  ArrowUp,
  Check,
  Copy,
  Download,
  ExternalLink,
  GitBranch,
  Loader2,
  ShieldCheck,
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
  applyingToWorkspace?: boolean;
  onFollowUp?: (question: string) => Promise<void>;
  onApplyToWorkspace?: (isolatedWorktree: boolean) => Promise<void>;
}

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
  applyingToWorkspace = false,
  onFollowUp,
  onApplyToWorkspace,
}: ReportViewerProps) {
  const [activeCiteId, setActiveCiteId] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [followUpText, setFollowUpText] = useState("");
  const [useWorktree, setUseWorktree] = useState(false);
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
      <div className="lg:col-span-2 rounded-[6px] border border-[#1f1e1c] bg-[#0d0d0c] flex flex-col">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#1f1e1c] px-5 py-3">
          <div className="flex flex-wrap items-center gap-2 text-xs">
            {isStreaming ? (
              <span className="inline-flex items-center gap-1.5 font-mono-code text-[11px] text-[#c4a97d]">
                <Loader2 className="h-3 w-3 animate-spin" />
                Streaming synthesis...
              </span>
            ) : status === "verifying" ? (
              <span className="inline-flex items-center gap-1.5 font-mono-code text-[11px] text-[#c4a97d]">
                <Loader2 className="h-3 w-3 animate-spin" />
                Verifying citations & factual grounding...
              </span>
            ) : verification ? (
              <span
                title={verification.summary}
                className={`inline-flex items-center gap-1.5 font-mono-code text-[11px] ${
                  verification.passed ? "text-[#6fae8a]" : "text-[#c4a97d]"
                }`}
              >
                <ShieldCheck className="h-3.5 w-3.5" />
                {verification.revised
                  ? "Verified after self-correction"
                  : verification.passed
                  ? "Citations & facts verified"
                  : "Unverified claims flagged"}
              </span>
            ) : report ? (
              <span className="text-[11px] text-[#7a7670]">
                Click inline <span className="font-mono-code text-[#c4a97d]">[1]</span> to focus source evidence
              </span>
            ) : (
              <span className="text-[11px] text-[#59554f]">Awaiting synthesis...</span>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            {status === "completed" && report && onApplyToWorkspace && (
              <>
                <label className="inline-flex items-center gap-1 rounded-[4px] border border-[#262421] bg-[#141312] px-2 py-1 font-mono-code text-[10px] text-[#9f9a91] cursor-pointer">
                  <input
                    type="checkbox"
                    checked={useWorktree}
                    onChange={(e) => setUseWorktree(e.target.checked)}
                    className="accent-[#c4a97d]"
                  />
                  <GitBranch className="h-3 w-3 text-[#c4a97d]" />
                  Worktree
                </label>
                <button
                  type="button"
                  disabled={applyingToWorkspace}
                  onClick={() => void onApplyToWorkspace(useWorktree)}
                  className="inline-flex items-center gap-1.5 rounded-[4px] bg-[#f5f3ee] px-2.5 py-1 text-[11px] font-medium text-[#0a0a0a] transition hover:bg-[#e5e1d8] disabled:opacity-40"
                >
                  {applyingToWorkspace ? (
                    <Loader2 className="h-3 w-3 animate-spin" />
                  ) : (
                    <ArrowRight className="h-3 w-3" />
                  )}
                  Apply to Workspace
                </button>
              </>
            )}
            <button
              type="button"
              disabled={!report}
              onClick={handleCopy}
              className="inline-flex items-center gap-1.5 rounded-[4px] border border-[#262421] bg-[#141312] px-2.5 py-1 text-[11px] text-[#ccc8bf] transition hover:border-[#3a3732] hover:text-[#f5f3ee] disabled:opacity-35"
            >
              {copied ? (
                <>
                  <Check className="h-3 w-3 text-[#6fae8a]" />
                  Copied
                </>
              ) : (
                <>
                  <Copy className="h-3 w-3" />
                  Copy MD
                </>
              )}
            </button>
            <button
              type="button"
              disabled={!report}
              onClick={handleDownload}
              className="inline-flex items-center gap-1.5 rounded-[4px] border border-[#262421] bg-[#141312] px-2.5 py-1 text-[11px] text-[#ccc8bf] transition hover:border-[#3a3732] hover:text-[#f5f3ee] disabled:opacity-35"
            >
              <Download className="h-3 w-3" />
              Export .md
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
                          className={`mx-0.5 inline-flex items-center rounded-[3px] px-1.5 py-0.5 font-mono-code text-[11px] font-medium transition cursor-pointer ${
                            isSelected
                              ? "bg-[#c4a97d] text-[#0a0a0a]"
                              : "border border-[#363128] bg-[#1a1712] text-[#c4a97d] hover:border-[#c4a97d]"
                          }`}
                          title={evidenceMap.get(citeId)?.title || `Evidence [${citeId}]`}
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
                <span className="ml-1 inline-block h-3.5 w-[2px] animate-pulse bg-[#c4a97d] align-middle" />
              )}
            </article>
          ) : (
            <div className="py-12 text-center text-xs text-[#59554f]">
              Report pending (status: {status})
            </div>
          )}
        </div>

        {/* Follow-up Deep Dive Composer */}
        {status === "completed" && onFollowUp && (
          <form
            onSubmit={async (e) => {
              e.preventDefault();
              if (!followUpText.trim() || followUpLoading) return;
              const q = followUpText.trim();
              setFollowUpText("");
              await onFollowUp(q);
            }}
            className="border-t border-[#1f1e1c] bg-[#0a0a0a] p-4 space-y-2.5 rounded-b-[6px]"
          >
            <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
              <span className="font-mono-code uppercase tracking-[0.1em] text-[#7a7670]">
                Follow-up Deep Dive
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
                    className="rounded-[4px] border border-[#242320] bg-[#121211] px-2 py-0.5 text-[11px] text-[#858078] transition hover:border-[#3a3732] hover:text-[#f5f3ee]"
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
                placeholder="针对报告某一部分继续定向深挖..."
                className="flex-1 rounded-[5px] border border-[#282623] bg-[#121211] px-3 py-2 text-xs text-[#f5f3ee] outline-none placeholder:text-[#59554f] focus:border-[#49443c]"
              />
              <button
                type="submit"
                disabled={followUpLoading || !followUpText.trim()}
                className="inline-flex items-center gap-1.5 rounded-[5px] bg-[#f5f3ee] px-3.5 py-2 text-xs font-medium text-[#0a0a0a] transition hover:bg-[#e5e1d8] disabled:bg-[#242320] disabled:text-[#59554f]"
              >
                {followUpLoading ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <ArrowUp className="h-3.5 w-3.5 stroke-[2.2]" />
                )}
                Deep Dive
              </button>
            </div>
          </form>
        )}
      </div>

      {/* Right Evidence Rail */}
      <div className="space-y-3">
        <div className="flex items-center justify-between">
          <span className="font-mono-code text-[10px] font-medium uppercase tracking-[0.16em] text-[#7a7670]">
            Evidence Catalog · {evidences.length}
          </span>
          {activeEvidence && (
            <button
              type="button"
              onClick={() => setActiveCiteId(null)}
              className="text-[11px] text-[#7a7670] hover:text-[#f5f3ee]"
            >
              Clear
            </button>
          )}
        </div>

        {activeEvidence && (
          <div className="rounded-[5px] border border-[#3a3328] border-l-2 border-l-[#c4a97d] bg-[#14120f] p-3.5 space-y-1.5">
            <div className="flex items-center justify-between">
              <span className="font-mono-code text-[10px] uppercase tracking-wider text-[#c4a97d]">
                Focused Source [{activeEvidence.id}]
              </span>
              {activeEvidence.url && (
                <a
                  href={activeEvidence.url}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1 text-[11px] text-[#c4a97d] hover:underline"
                >
                  Open <ExternalLink className="h-3 w-3" />
                </a>
              )}
            </div>
            <div className="text-xs font-medium text-[#f5f3ee]">{activeEvidence.title}</div>
            <p className="text-[11px] text-[#aba69d] leading-relaxed">{activeEvidence.snippet}</p>
          </div>
        )}

        <div className="space-y-2 max-h-[680px] overflow-y-auto pr-1">
          {evidences.length === 0 ? (
            <div className="rounded-[5px] border border-dashed border-[#242320] p-4 text-xs text-[#59554f]">
              Awaiting sub-agent evidence collection...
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
                  className={`rounded-[5px] border p-3.5 space-y-1.5 transition cursor-pointer ${
                    isHighlighted
                      ? "border-[#c4a97d]/70 bg-[#151310]"
                      : "border-[#1f1e1c] bg-[#0e0e0d] hover:border-[#32302c]"
                  }`}
                >
                  <div className="flex items-start justify-between gap-2">
                    <span className="rounded-[3px] border border-[#2c2a26] bg-[#161513] px-1.5 py-0.5 font-mono-code text-[10px] text-[#c4a97d]">
                      [{ev.id}]
                    </span>
                    {ev.url && (
                      <a
                        href={ev.url}
                        target="_blank"
                        rel="noreferrer"
                        onClick={(e) => e.stopPropagation()}
                        className="inline-flex items-center gap-1 text-[11px] text-[#858078] hover:text-[#c4a97d]"
                      >
                        Source <ExternalLink className="h-3 w-3" />
                      </a>
                    )}
                  </div>
                  <div className="text-xs font-medium text-[#e6e2da]">{ev.title}</div>
                  <p className="text-[11px] text-[#7a7670] leading-relaxed">{ev.snippet}</p>
                </div>
              );
            })
          )}
        </div>
      </div>
    </div>
  );
}
