"use client";

import { useState } from "react";
import { CheckCircle2, Plus, Trash2 } from "lucide-react";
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
    <div className="rounded-xl border border-amber-500/40 bg-amber-950/20 p-5 space-y-4">
      <div className="flex items-start justify-between gap-4">
        <div>
          <span className="inline-flex items-center gap-1.5 rounded-full bg-amber-500/20 px-2.5 py-0.5 text-xs font-medium text-amber-300">
            Human-in-the-Loop 审批暂停
          </span>
          <h3 className="mt-2 text-base font-semibold text-slate-100">
            确认或调整子研究任务（Plan Review）
          </h3>
          <p className="text-sm text-slate-400 mt-0.5">{plan.objective}</p>
        </div>
      </div>

      <div className="space-y-2.5">
        {subtasks.map((st, idx) => (
          <div
            key={st.id}
            className="flex items-center gap-2 rounded-lg border border-slate-800 bg-slate-900/80 p-2.5"
          >
            <span className="text-xs font-mono text-slate-400 w-12 shrink-0">{st.id}</span>
            <input
              type="text"
              value={st.question}
              onChange={(e) => updateQuestion(idx, e.target.value)}
              placeholder="输入子研究问题..."
              className="flex-1 bg-transparent text-sm text-slate-100 outline-none placeholder:text-slate-600"
            />
            <button
              type="button"
              onClick={() => removeSubtask(idx)}
              disabled={subtasks.length <= 1}
              className="rounded p-1.5 text-slate-500 hover:bg-slate-800 hover:text-rose-400 disabled:opacity-30"
              title="移除子任务"
            >
              <Trash2 className="h-4 w-4" />
            </button>
          </div>
        ))}
      </div>

      <div className="flex items-center justify-between pt-1">
        <button
          type="button"
          onClick={addSubtask}
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-300 hover:bg-slate-800"
        >
          <Plus className="h-3.5 w-3.5" />
          新增子问题
        </button>

        <button
          type="button"
          disabled={submitting || validSubtasks.length === 0}
          onClick={() => onApprove(validSubtasks)}
          className="inline-flex items-center gap-2 rounded-lg bg-emerald-600 px-4 py-2 text-sm font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
        >
          <CheckCircle2 className="h-4 w-4" />
          {submitting ? "正在恢复执行..." : `批准并并行启动 ${validSubtasks.length} 个 Sub-Agent`}
        </button>
      </div>
    </div>
  );
}
