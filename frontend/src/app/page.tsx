"use client";

import { useCallback, useState } from "react";
import { ResearchDashboard } from "@/components/ResearchDashboard";
import { AgentWorkspaceConsole } from "@/components/workspace/AgentWorkspaceConsole";
import { ArenaDashboard } from "@/components/workspace/ArenaDashboard";

export default function HomePage() {
  const [surface, setSurface] = useState<"workspace" | "research" | "arena">("workspace");
  const [pendingSessionId, setPendingSessionId] = useState<string | null>(null);

  const handleSwitchToWorkspace = useCallback((sessionId?: string) => {
    if (sessionId) {
      setPendingSessionId(sessionId);
    }
    setSurface("workspace");
  }, []);

  const handleConsumed = useCallback(() => {
    setPendingSessionId(null);
  }, []);

  if (surface === "research") {
    return (
      <ResearchDashboard
        onSwitchToWorkspace={handleSwitchToWorkspace}
        onSwitchToArena={() => setSurface("arena")}
      />
    );
  }

  if (surface === "arena") {
    return (
      <ArenaDashboard
        onSwitchToWorkspace={handleSwitchToWorkspace}
        onSwitchToResearch={() => setSurface("research")}
      />
    );
  }

  return (
    <AgentWorkspaceConsole
      onSwitchToResearch={() => setSurface("research")}
      onSwitchToArena={() => setSurface("arena")}
      initialSessionId={pendingSessionId}
      onInitialSessionConsumed={handleConsumed}
    />
  );
}
