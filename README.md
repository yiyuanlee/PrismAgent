# PrismAgent

**Autonomous Coding × Deep Research × Best-of-N Worktree Arena**

[![Version](https://img.shields.io/badge/version-0.8.0-c4a97d?style=flat-square)](https://github.com/yiyuanlee/PrismAgent)
[![Python](https://img.shields.io/badge/python-3.11%2B-141312?style=flat-square)](https://www.python.org/)
[![Next.js](https://img.shields.io/badge/Next.js-15-0a0a0a?style=flat-square)](https://nextjs.org/)
[![M8ven Score](https://m8ven.ai/badge/mcp/yiyuanlee-prismagent-uhp948?v=b59d1f83ffe543c09d43d4355929bbaf)](https://m8ven.ai/mcp/yiyuanlee-prismagent-uhp948?s=readme)

PrismAgent is a framework-free, local-first **Autonomous Coding & Deep Research Platform** built with **Python (`FastAPI` + `asyncio` + `SQLite WAL` + `SSE` + `Textual TUI`)** and an embedded **Next.js Workspace Console** styled with a restrained matte-obsidian and champagne-gold editorial interface.

Unlike single-purpose chat wrappers, PrismAgent unifies **code execution, grounded multi-agent web research, parallel Git worktree competitions, persistent skills, and OS-level sandboxing** in a single command: `prism web`.

---

## Core Capabilities (v0.8)

| Pillar | What PrismAgent Ships |
| :--- | :--- |
| **Workspace Console (`prism web`)** | Single-command embedded web workbench with `@file` autocomplete, multimodal image paste (`⌘V`), clickable `file:line` citations, syntax-highlighted `Code` preview with Shift-click `@ Cite Lstart-end`, and `⌘K` Command Palette. |
| **Best-of-N Worktree Arena** | Dispatch one coding task to 2 parallel isolated Git worktrees simultaneously, run your verification command (e.g. `pytest -q`) across both branches, compare side-by-side diffs & token costs, and one-click **Merge Winner** (auto-cleaning losing worktrees). |
| **Interactive Shell & Plan Loop** | Built-in workspace shell (`Term` tab) with stateful `cd`, command history, and one-click **Send to Agent** error hand-off; interactive editable **Plan** checklist with progress bar and `Approve & Execute`. |
| **Deep Research → Code Bridge** | Multi-agent web research pipeline with HITL plan editing, online citation hallucination verifier, and one-click **Apply to Workspace** (handing grounded research briefs directly into a coding thread or isolated worktree). |
| **Time-Travel & Thread Control** | Non-invasive Git Shadow Tree checkpoints (`History` timeline with targeted restore), per-file Diff discard, AI Conventional Commit generator, `gh pr create` integration, plus message-level **Edit & Resend** and **Fork Thread**. |
| **Security, Sandbox & Rules** | Workspace Path Jail, macOS Seatbelt (`sandbox-exec`) / Linux `bubblewrap`, 3-tier approval modes (`suggest` / `auto-edit` / `full-auto`), plus persistent SQLite **Allow / Deny Command Rules** (where `Deny` overrides `full-auto`). |
| **Context, Telemetry & Self-Learning** | Tool-pair-safe L1/L2 context compaction, real-time **Context Window & Prompt Cache Telemetry**, live `PRISM.md` / `.prism/skills` / stdio **MCP hot-mount** manager, `/learn` skill distillation, and `verify_web_page` self-check tool. |
| **Split-Pane Textual TUI (`prism`)** | Full-screen terminal workbench with streaming `<think>` display, inline approval bar, live diff tab, and headless `prism exec` CI automation. |

---

## Architecture

```mermaid
flowchart LR
    UI["Web Console (prism web)<br/>Workspace · Research · Arena"] -->|REST + SSE Replay| API["FastAPI Server<br/>SQLite WAL Event Store"]
    TUI["Textual Split-Pane TUI<br/>(prism / prism exec)"] --> RT["AgentRuntime<br/>Multi-Turn ReAct + Steering"]
    API --> RT
    API --> DR["DeepResearchOrchestrator<br/>Planner · Subagents · Verifier"]
    DR -->|Apply to Workspace| RT
    RT --> LLM["Streaming ModelRouter<br/>MiniMax / DeepSeek / OpenAI"]
    RT --> SEC["PolicyEngine + Persistent Rules<br/>Seatbelt / Bubblewrap Sandbox"]
    RT --> GIT["CheckpointManager &<br/>WorktreeManager (Best-of-N)"]
    RT --> EXT["PRISM.md · Skills · Live MCP<br/>Workspace & verify_web_page Tools"]
```

---

## Quick Start

### 1. Install

```bash
git clone https://github.com/yiyuanlee/PrismAgent.git
cd PrismAgent
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

# Optional: enable headless Chromium console & screenshot verification in verify_web_page
# pip install -e ".[browser]" && playwright install chromium
```

### 2. Build the Embedded Web Console (First Time)

```bash
cd frontend
npm install
PRISM_STATIC_EXPORT=1 npm run build
rm -rf ../src/prismagent/web_dist && cp -R out ../src/prismagent/web_dist
cd ..
```

### 3. Launch with One Command

```bash
prism web
```

Opens `http://127.0.0.1:8000` automatically.
- **No `.env` yet?** The built-in **First-Time Setup Wizard** pops up automatically — pick a preset (**MiniMax Token Plan**, **DeepSeek**, **OpenAI**, or **Offline Mock**), paste your API key, click **Test** to discover live models, and save directly to `.env`.
- Or copy `.env.example` to `.env` manually:

```bash
cp .env.example .env
# PRISM_LLM_PROVIDER=openai_compatible
# PRISM_API_KEY=your-api-key
# PRISM_BASE_URL=https://api.minimaxi.com/v1
# PRISM_REASONING_MODEL=MiniMax-M4
# PRISM_FAST_MODEL=MiniMax-M3.1-Flash
```

---

## CLI Workflows

```bash
# 1. Verify live LLM connectivity & active models
prism check

# 2. Launch embedded Web Console (Workspace + Deep Research + Best-of-N Arena)
prism web --port 8000

# 3. Launch full-screen split-pane Textual TUI in any local repository
prism --workspace /path/to/repo --approval auto-edit --sandbox auto

# 4. Headless single-task CI / script execution
prism exec "Run pytest and fix any failing tests" --approval full-auto --json

# 5. Expose PrismAgent's research tools as a stdio MCP server
python -m prismagent.mcp.server
```

Inside the Web Console, press **`⌘K` / `Ctrl+K`** anytime to open the Command Palette, or use slash commands (`/diff`, `/undo`, `/compact`, `/learn`) directly in the composer.

---

## Development & Verification

```bash
# Run full backend & runtime test suite (33 tests)
pytest -v

# Python lint
ruff check src tests

# Frontend typecheck & dev server (hot reload against `prism serve --port 8000`)
cd frontend && npm run typecheck && npm run dev
```

---

## Model Context Protocol (MCP)

- **Live Hot-Mount (No Restart)**: Open **Extensions → MCP Servers** inside `prism web` to attach any stdio MCP server at runtime (`POST /api/extensions/mcp`).
- **Startup Config**: Set `PRISM_MCP_CONFIG_PATH=mcp_servers.json` (see `mcp_servers.example.json`) to mount servers automatically on boot.
