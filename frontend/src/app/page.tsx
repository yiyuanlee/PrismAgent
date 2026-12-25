"use client";

import { useCallback, useState } from "react";
import { ResearchDashboard } from "@/components/ResearchDashboard";
import { AgentWorkspaceConsole } from "@/components/workspace/AgentWorkspaceConsole";

export default function HomePage() {
  const [surface, setSurface] = useState<"workspace" | "research">("workspace");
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
    return <ResearchDashboard onSwitchToWorkspace={handleSwitchToWorkspace} />;
  }

  return (
    <AgentWorkspaceConsole
      onSwitchToResearch={() => setSurface("research")}
      initialSessionId={pendingSessionId}
      onInitialSessionConsumed={handleConsumed}
    />
  );
}
