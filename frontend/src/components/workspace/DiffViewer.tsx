"use client";

import { RefreshCw, RotateCcw } from "lucide-react";

interface DiffViewerProps {
  diffText: string;
  checkpointId?: string | null;
  loading?: boolean;
  onRefresh?: () => void;
  onUndo?: () => void;
  undoing?: boolean;
}

export function DiffViewer({
  diffText,
  checkpointId,
  loading,
  onRefresh,
  onUndo,
  undoing,
}: DiffViewerProps) {
  const lines = diffText ? diffText.split("\n") : [];
  let added = 0;
  let removed = 0;
  for (const ln of lines) {
    if (ln.startsWith("+") && !ln.startsWith("+++")) added += 1;
    else if (ln.startsWith("-") && !ln.startsWith("---")) removed += 1;
  }

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between border-b border-[#1f1e1c] px-3.5 py-2 text-xs">
        <div className="flex items-center gap-2.5 min-w-0 font-mono-code text-[11px]">
          <span className="text-[#7a7670] truncate">
            {checkpointId ? checkpointId : "No checkpoint"}
          </span>
          {(added > 0 || removed > 0) && (
            <span className="shrink-0">
              <span className="text-[#7ec89b]">+{added}</span>{" "}
              <span className="text-[#d45b66]">-{removed}</span>
            </span>
          )}
        </div>
        <div className="flex items-center gap-1.5 shrink-0">
          {onRefresh && (
            <button
              type="button"
              onClick={onRefresh}
              disabled={loading}
              className="inline-flex items-center gap-1 rounded-[4px] border border-[#262421] bg-[#141312] px-2 py-1 text-[11px] text-[#aba69d] transition hover:text-[#f5f3ee] disabled:opacity-50"
            >
              <RefreshCw className={`h-3 w-3 ${loading ? "animate-spin" : ""}`} />
              Refresh
            </button>
          )}
          {onUndo && checkpointId && (
            <button
              type="button"
              onClick={onUndo}
              disabled={undoing}
              className="inline-flex items-center gap-1 rounded-[4px] border border-[#a61c28]/45 bg-[#a61c28]/10 px-2 py-1 text-[11px] text-[#d45b66] transition hover:bg-[#a61c28]/20 disabled:opacity-50"
            >
              <RotateCcw className="h-3 w-3" />
              {undoing ? "Reverting..." : "Revert"}
            </button>
          )}
        </div>
      </div>

      <div className="flex-1 overflow-auto p-2.5 font-mono-code text-[11px] leading-5">
        {!diffText.trim() ? (
          <div className="flex h-44 flex-col items-center justify-center text-center text-xs text-[#59554f]">
            <div>Working tree matches checkpoint.</div>
          </div>
        ) : (
          <div className="rounded-[5px] border border-[#1f1e1c] bg-[#090908] overflow-x-auto">
            {lines.map((line, idx) => {
              let cls = "text-[#aba69d] px-3";
              if (
                line.startsWith("diff --git") ||
                line.startsWith("+++") ||
                line.startsWith("---")
              ) {
                cls = "bg-[#151412] text-[#f5f3ee] font-semibold px-3 py-0.5";
              } else if (line.startsWith("@@")) {
                cls = "bg-[#191713] text-[#c4a97d] px-3 py-0.5";
              } else if (line.startsWith("+")) {
                cls = "bg-[#0e1c14] text-[#8dc7a3] px-3";
              } else if (line.startsWith("-")) {
                cls = "bg-[#210f12] text-[#df7c85] px-3";
              }
              return (
                <div key={idx} className={`whitespace-pre ${cls}`}>
                  {line || " "}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
