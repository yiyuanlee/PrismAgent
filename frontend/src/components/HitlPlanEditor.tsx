"use client";

import { useState } from "react";
import { Check, Plus, Trash2 } from "lucide-react";
import type { ResearchPlan, SubTask } from "@/lib/types";

interface HitlPlanEditorProps {
  plan: ResearchPlan;
  submitting: boolean;
  onApprove: (subtasks: SubTask[]) => Promise<void>;
}

export function HitlPlanEditor({ plan, submitting, onApprove }: HitlPlanEditorProps) {
  const [subtasks, setSubtasks] = useState<SubTask[]>(plan.subtasks);

  const updateQuestion = (idx: number, question: string) => {
    setSubtasks((prev) =>
      prev.map((item, i) => (i === idx ? { ...item, question } : item))
    );
  };

  const removeSubtask = (idx: number) => {
    setSubtasks((prev) => prev.filter((_, i) => i !== idx));
  };

  const addSubtask = () => {
    const nextIdx = subtasks.length + 1;
    setSubtasks((prev) => [
      ...prev,
      {
        id: `sub_${Date.now().toString().slice(-4)}_${nextIdx}`,
        question: "",
        search_queries: [],
        status: "pending",
        summary: "",
        evidences: [],
      },
    ]);
  };

  const validSubtasks = subtasks.filter((s) => s.question.trim().length > 0);

  return (
    <div className="rounded-[6px] border border-[#332e26] border-l-2 border-l-[#c4a97d] bg-[#131210] p-5 space-y-4">
      <div className="space-y-1">
        <div className="font-mono-code text-[10px] uppercase tracking-[0.18em] text-[#c4a97d]">
          Human-in-the-Loop · Plan Review
        </div>
        <h3 className="font-editorial text-lg font-normal text-[#f5f3ee]">
          Confirm or refine research subtasks
        </h3>
        <p className="text-xs text-[#858078] leading-relaxed">{plan.objective}</p>
      </div>

      <div className="space-y-2">
        {subtasks.map((st, idx) => (
          <div
            key={st.id}
            className="flex items-center gap-2.5 rounded-[5px] border border-[#242320] bg-[#0b0b0a] px-3 py-2"
          >
            <span className="w-12 shrink-0 font-mono-code text-[11px] text-[#7a7670]">{st.id}</span>
            <input
              type="text"
              value={st.question}
              onChange={(e) => updateQuestion(idx, e.target.value)}
              placeholder="输入子研究问题..."
              className="flex-1 bg-transparent text-xs text-[#f5f3ee] outline-none placeholder:text-[#59554f]"
            />
            <button
              type="button"
              onClick={() => removeSubtask(idx)}
              disabled={subtasks.length <= 1}
              className="rounded p-1 text-[#59554f] transition hover:bg-[#1a1917] hover:text-[#d45b66] disabled:opacity-30"
              title="Remove subtask"
            >
              <Trash2 className="h-3.5 w-3.5" />
            </button>
          </div>
        ))}
      </div>

      <div className="flex items-center justify-between pt-1">
        <button
          type="button"
          onClick={addSubtask}
          className="inline-flex items-center gap-1.5 rounded-[5px] border border-[#2c2a26] bg-[#171614] px-3 py-1.5 text-xs font-medium text-[#ccc8bf] transition hover:border-[#c4a97d]/50 hover:text-[#f5f3ee]"
        >
          <Plus className="h-3.5 w-3.5" />
          Add Subtask
        </button>

        <button
          type="button"
          disabled={submitting || validSubtasks.length === 0}
          onClick={() => onApprove(validSubtasks)}
          className="inline-flex items-center gap-1.5 rounded-[5px] bg-[#f5f3ee] px-4 py-1.5 text-xs font-medium text-[#0a0a0a] transition hover:bg-[#e5e1d8] disabled:opacity-40"
        >
          <Check className="h-3.5 w-3.5" />
          {submitting
            ? "Resuming..."
            : `Approve & Dispatch ${validSubtasks.length} Sub-Agents`}
        </button>
      </div>
    </div>
  );
}
