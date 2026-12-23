import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "PRISM — Autonomous Engineering Workspace",
  description:
    "Minimalist haute-couture coding and research workspace for autonomous agents, live diffs, sandboxing, and human-in-the-loop control.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="zh-CN">
      <body className="min-h-screen bg-[#0a0a0a] text-[#f5f3ee] selection:bg-[#c4a97d]/30 selection:text-[#f5f3ee]">
        {children}
      </body>
    </html>
  );
}
