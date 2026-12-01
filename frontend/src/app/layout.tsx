import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "PrismAgent — Multi-Agent Deep Research Console",
  description:
    "Real-time visualization for Orchestrator-Worker Deep Research Agents, HITL approval, and Trace Observability.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="zh-CN">
      <body className="antialiased min-h-screen">{children}</body>
    </html>
  );
}
