"use client";

import { useState } from "react";
import { ArrowLeft } from "lucide-react";
import { ResearchDashboard } from "@/components/ResearchDashboard";
import { AgentWorkspaceConsole } from "@/components/workspace/AgentWorkspaceConsole";

export default function HomePage() {
  const [surface, setSurface] = useState<"workspace" | "research">("workspace");

  if (surface === "research") {
    return (
      <div className="relative">
        <div className="fixed bottom-4 left-4 z-50">
          <button
            type="button"
            onClick={() => setSurface("workspace")}
            className="inline-flex items-center gap-1.5 rounded-[5px] border border-[#2c2a26] bg-[#121211]/95 px-3 py-1.5 text-xs font-medium text-[#f5f3ee] shadow-lg backdrop-blur transition hover:border-[#c4a97d]/60"
          >
            <ArrowLeft className="h-3.5 w-3.5 text-[#c4a97d]" />
            Back to Workspace
          </button>
        </div>
        <ResearchDashboard />
      </div>
    );
  }

  return <AgentWorkspaceConsole onSwitchToResearch={() => setSurface("research")} />;
}
