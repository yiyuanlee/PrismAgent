"use client";

import { useState } from "react";
import { Check, ShieldAlert, X } from "lucide-react";
import type { ApprovalDecision, PendingApproval } from "@/lib/types";

interface ApprovalBannerProps {
  approval: PendingApproval;
  submitting: boolean;
  onResolve: (callId: string, decision: ApprovalDecision, reason?: string) => void;
}

export function ApprovalBanner({ approval, submitting, onResolve }: ApprovalBannerProps) {
  const [rejectReason, setRejectReason] = useState("");
  const [showRejectInput, setShowRejectInput] = useState(false);

  return (
    <div className="rounded-[6px] border border-[#332e26] border-l-2 border-l-[#c4a97d] bg-[#131210] p-4 space-y-3">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <ShieldAlert className="h-3.5 w-3.5 text-[#c4a97d] shrink-0" />
          <span className="text-xs font-semibold tracking-wide text-[#f5f3ee]">
            Approval Required
          </span>
          <span className="font-mono-code text-xs text-[#c4a97d]">{approval.tool_name}</span>
          <span className="rounded-[3px] border border-[#2c2a26] bg-[#1a1917] px-1.5 py-0.5 font-mono-code text-[10px] uppercase tracking-wider text-[#9f9a91]">
            {approval.risk_level}
          </span>
        </div>
        <span className="font-mono-code text-[10px] text-[#59554f]">{approval.call_id}</span>
      </div>

      <div className="text-xs text-[#ccc8bf]">{approval.reason}</div>

      <pre className="max-h-28 overflow-auto rounded-[4px] border border-[#22211f] bg-[#0a0a0a] p-2.5 font-mono-code text-[11px] text-[#ccc8bf]">
        {JSON.stringify(approval.arguments, null, 2)}
      </pre>

      {approval.preview_diff && (
        <pre className="max-h-36 overflow-auto rounded-[4px] border border-[#22211f] bg-[#0a0a0a] p-2.5 font-mono-code text-[11px] text-[#8dc7a3]">
          {approval.preview_diff}
        </pre>
      )}

      {showRejectInput && (
        <div className="flex gap-2">
          <input
            type="text"
            value={rejectReason}
            onChange={(e) => setRejectReason(e.target.value)}
            placeholder="Optional reason for rejection (guides the agent)..."
            className="flex-1 rounded-[5px] border border-[#2b2926] bg-[#0c0c0b] px-3 py-1.5 text-xs text-[#f5f3ee] outline-none placeholder:text-[#59554f] focus:border-[#a61c28]"
          />
          <button
            type="button"
            disabled={submitting}
            onClick={() => onResolve(approval.call_id, "reject", rejectReason)}
            className="rounded-[5px] bg-[#a61c28] px-3 py-1.5 text-xs font-medium text-[#f5f3ee] hover:bg-[#be2432] disabled:opacity-50"
          >
            Confirm Reject
          </button>
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2 pt-0.5">
        <button
          type="button"
          disabled={submitting}
          onClick={() => onResolve(approval.call_id, "approve")}
          className="inline-flex items-center gap-1.5 rounded-[5px] bg-[#f5f3ee] px-3.5 py-1.5 text-xs font-medium text-[#0a0a0a] transition hover:bg-[#e5e1d8] disabled:opacity-50"
        >
          <Check className="h-3.5 w-3.5" />
          Approve Once
        </button>
        <button
          type="button"
          disabled={submitting}
          onClick={() => onResolve(approval.call_id, "approve_session")}
          className="inline-flex items-center gap-1.5 rounded-[5px] border border-[#36332d] bg-[#1a1917] px-3 py-1.5 text-xs font-medium text-[#e6e2da] transition hover:border-[#c4a97d]/60 hover:text-[#f5f3ee] disabled:opacity-50"
        >
          Always in Thread
        </button>
        {approval.suggested_rule && (
          <button
            type="button"
            disabled={submitting}
            onClick={() =>
              onResolve(approval.call_id, "approve_rule", approval.suggested_rule || "")
            }
            className="inline-flex items-center gap-1.5 rounded-[5px] border border-[#c4a97d]/50 bg-[#1a1712] px-3 py-1.5 font-mono-code text-[11px] text-[#c4a97d] transition hover:border-[#c4a97d] hover:text-[#f5f3ee] disabled:opacity-50"
            title="Persist workspace allow rule for matching commands"
          >
            Always Allow &ldquo;{approval.suggested_rule}&rdquo;
          </button>
        )}
        <button
          type="button"
          disabled={submitting}
          onClick={() => setShowRejectInput((v) => !v)}
          className="inline-flex items-center gap-1.5 rounded-[5px] border border-[#a61c28]/50 bg-[#a61c28]/10 px-3 py-1.5 text-xs font-medium text-[#d45b66] transition hover:bg-[#a61c28]/20 disabled:opacity-50"
        >
          <X className="h-3.5 w-3.5" />
          Decline
        </button>
      </div>
    </div>
  );
}
