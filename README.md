# PrismAgent — Autonomous Coding & Multi-Agent Deep Research Platform

[![M8ven Score](https://m8ven.ai/badge/mcp/yiyuanlee-prismagent-uhp948?v=b59d1f83ffe543c09d43d4355929bbaf)](https://m8ven.ai/mcp/yiyuanlee-prismagent-uhp948?s=readme)

A production-grade, framework-free **Autonomous Coding & Deep Research Agent** built with **Python (Textual TUI + FastAPI + asyncio + SQLite WAL + SSE)** and **Next.js (TypeScript + Tailwind CSS)**.

## What's New in v0.2 (`prismagent`)

- **Full-Screen Split-Pane Textual TUI (`prism` / `prismagent`)**: Live streaming chat with `<think>` reasoning display, inline tool approval dialog (`[Y] Once / [A] Session / [N] Reject`), live `Plan & Tools` sidebar, syntax-highlighted `Live Diff` tab, and real-time `Terminal & Log` output.
- **Streaming Tool-Call LLM Gateway**: Native streaming `delta.tool_calls` accumulation, `<think>` incremental splitting (MiniMax-M2.5 / DeepSeek ready), `cached_prompt_tokens` cost accounting, and `asyncio.Event` instant cancellation.
- **General Multi-Turn `AgentRuntime`**: Continuous ReAct loop with concurrency-safe tool batching (parallel reads, ordered writes/exec), mid-run user Steering, dangling tool-call repair on cancel, and SQLite Event Sourcing (`Last-Event-ID` SSE replay).
- **Workspace Tools & Non-Invasive Git Checkpoints**: `read_file` (line-numbered + stale-edit detection), atomic `edit_file`, `write_file`, `glob_files`, `grep_search` (`rg` + artifact offload), streaming `run_command` + background task manager, and Git Shadow Tree `/undo` rollback.
- **Fine-Grained Security & OS Sandbox**: Workspace Path Jail, 3-tier approval modes (`suggest` / `auto-edit` / `full-auto`), dangerous command classifier, and OS-level sandboxing (macOS `sandbox-exec` Seatbelt / Linux `bubblewrap`).
- **Context Engineering, Skills & Subagents**: Tool-Pair-safe L1 micro-compaction + L2 structured summarization, automatic `PRISM.md`/`AGENTS.md` and `.prism/skills/*/SKILL.md` progressive disclosure, `invoke_subagent` delegation, and built-in `deep_research` workflow tool.

## Quick Start (MiniMax API + Textual TUI)

### 1. Install & Configure

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

cp .env.example .env
# Edit .env and fill in your MiniMax API key:
# PRISM_LLM_PROVIDER=openai_compatible
# PRISM_API_KEY=your-minimax-api-key
# PRISM_BASE_URL=https://api.minimaxi.com/v1
# PRISM_FAST_MODEL=MiniMax-M2.5-highspeed
# PRISM_REASONING_MODEL=MiniMax-M2.5
```

### 2. Verify LLM Connectivity

```bash
prism check
```

### 3. Launch the Full-Screen Split-Pane TUI

```bash
# In any local code repository:
prism

# Or specify workspace & approval mode explicitly:
prism --workspace /path/to/your/repo --approval auto-edit --sandbox auto
```

Inside the TUI, type `/help` for slash commands (`/plan`, `/mode`, `/model`, `/diff`, `/undo`, `/compact`, `/cost`, `/mcp`, `/clear`) and use `Ctrl+X` to cancel an active turn.

### 4. Headless Automation & Web Console

```bash
# Non-interactive single-task execution (CI / scripts)
prism exec "Run pytest and fix any failing tests" --approval full-auto --json

# Start FastAPI backend (serves both /api/sessions/* and /api/research/*)
prism serve --port 8000

# Start Next.js frontend console
cd frontend && npm install && npm run dev
```

## Testing & Linting

```bash
pytest -v
ruff check src tests
```

## Model Context Protocol (MCP) Support

- **MCP Server (stdio)**: Expose PrismAgent's research tools via `python -m prismagent.mcp.server`.
- **Dynamic MCP Client**: Set `PRISM_MCP_CONFIG_PATH=mcp_servers.json` (see `mcp_servers.example.json`) to mount external MCP servers at startup; inspect tools via `/mcp` in the TUI or `GET /api/tools`.
