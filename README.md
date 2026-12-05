# PrismAgent — Multi-Agent Deep Research Engine

[![M8ven Score](https://m8ven.ai/badge/mcp/yiyuanlee-prismagent-uhp948?v=b59d1f83ffe543c09d43d4355929bbaf)](https://m8ven.ai/mcp/yiyuanlee-prismagent-uhp948?s=readme)

A production-grade, framework-free **Multi-Agent Deep Research Platform** built with **Python (FastAPI + asyncio + SQLite + SSE)** and **Next.js (TypeScript + Tailwind CSS)**, demonstrating industrial Agentic Engineering patterns:

- **Orchestrator-Worker Multi-Agent Architecture**: `PlannerAgent` → parallel `ResearcherSubAgent`s with isolated contexts → `SynthesizerAgent` with strict `[1]`, `[2]` citation traceability.
- **Tiered Model Routing**: Supports OpenAI-compatible providers (MiniMax, DeepSeek, Qwen, OpenAI) with `fast` vs `reasoning` model routing, `<think>` tag stripping, 429/5xx exponential backoff retries, and per-step token & cost accounting.
- **Context Engineering**: Automatic Artifact Offloading for large webpage outputs (`fetch_webpage` + `read_artifact`) + LLM-backed context compaction (`ContextManager`).
- **Reliability & Guardrails**: Parallel Tool Calling (`asyncio.gather`), per-tool timeout & error self-healing, Doom-Loop detection (`DoomLoopDetector`), and Human-in-the-Loop (HITL) plan approval with SQLite checkpoint resume.
- **Real-Time Next.js Console**: Live SSE execution timeline, HITL plan editor, parallel sub-agent status cards, rendered Markdown report with clickable evidence citations, and Trace observability dashboard.
- **Observability & Eval Harness**: SQLite trace store + 20-case benchmark (`evals/dataset.json`), deterministic citation hallucination audit, 4-dimension LLM-as-a-Judge scorer, and `--compare` Before/After diff reporting.

## Use Cases

- **Technical Architecture & RFC Research**: Rapidly compare competing engineering solutions (e.g., *Docker vs Firecracker vs E2B*, *MCP vs Function Calling*) across architecture, benchmarks, and production trade-offs with clickable official doc citations.
- **Competitive Intelligence & Market Briefs**: Use Human-in-the-Loop (HITL) plan review to lock analysis dimensions (features, pricing, recent releases), then dispatch parallel sub-agents to synthesize verifiable, citation-backed reports.
- **Enterprise Knowledge + Web Fusion (via MCP Client)**: Dynamically mount internal MCP servers (Confluence, GitHub, SQL databases, issue trackers) alongside web search to produce internal root-cause investigations or cross-system briefs.
- **Literature & Benchmark Reviews**: Decompose research topics into methods, public benchmarks, and limitations while enforcing strict numeric fidelity and 0% citation hallucination auditing.
- **Research Plugin for AI Coding IDEs (via MCP Server)**: Mount `uv run python -m yuanagent.mcp.server` in Cursor or Claude Desktop to offload large documentation pages to artifacts without bloating IDE context windows.

## Architecture

```mermaid
flowchart LR
    U["User Topic"] --> P["PlannerAgent (Reasoning Tier)"]
    P --> H{"HITL Approval?"}
    H -->|Approved / Auto| W1["Researcher Sub-Agent 1 (Isolated)"]
    H -->|Approved / Auto| W2["Researcher Sub-Agent 2 (Isolated)"]
    H -->|Approved / Auto| W3["Researcher Sub-Agent 3 (Isolated)"]
    W1 & W2 & W3 --> T["Parallel Tools (web_search / fetch_webpage / Artifact Offload)"]
    T --> S["SynthesizerAgent (Reasoning Tier)"]
    S --> R["Citation-Grounded Report + SQLite Traces + SSE UI"]
```

## Quick Start

### 1. Start Python Backend (FastAPI + SSE)

```bash
cp .env.example .env
# Edit .env to use mock mode (default) or your MiniMax / DeepSeek / Qwen / OpenAI API key
uv sync
uv run uvicorn yuanagent.api.server:app --reload
```

### 2. Start Next.js Frontend Console

```bash
cd frontend
npm install
npm run dev
```

Open `http://localhost:3000` in your browser.

## Testing & Automated Evaluation

```bash
# Run unit & API integration tests
uv run pytest -v

# Check configured LLM provider connectivity
uv run python scripts/check_llm.py

# Run 20-case benchmark (or --limit N) with LLM-as-a-Judge & citation audit
uv run python evals/run_eval.py --limit 5 --tag baseline

# Compare baseline vs optimized experiment reports
uv run python evals/run_eval.py --compare data/eval_reports/baseline.json data/eval_reports/v2.json
```

## Real-World Eval Results (MiniMax-M2.5 / M2.5-highspeed)

Iterative optimization driven by Trace analysis + 4-dimension LLM-as-a-Judge + deterministic citation hallucination auditing:

| Run | Cases | Pass Rate | Citation Hallucination | Avg Judge (/5) | P50 / P95 Latency | Avg Tokens / Task | Avg Cost / Task (USD) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Baseline** (`minimax_smoke`) | 1 | 100.0% | 0.0% | 3.72 | 126.8s / 126.8s | 66,118 | $0.0266 |
| **V2 (n=5)** (`minimax_v2_n5`) | 5 | **100.0% (5/5)** | **0.0% (42/42)** | **4.65** | 92.8s / 108.0s | **34,642** (-47.6%) | **$0.0144** (-45.9%) |
| **V2 (n=10)** (`minimax_v2_n10`) | 10 | **100.0% (10/10)** | **0.0% (77/77)** | **4.65** | **64.0s / 90.3s** | **29,126** (-55.9%) | **$0.0129** (-51.5%) |

**Key V2 Engineering Improvements**:
1. **Budget-Aware Sub-Agent Convergence**: Capped sub-agent search rounds and added explicit stop conditions once 3–5 verifiable evidences are collected, cutting token usage by 55.9% on the 10-case benchmark.
2. **Strict Numeric Grounding & Concise Synthesis**: Enforced structured 900–1,400 word reports with explicit no-extrapolation constraints, lifting Avg Judge score from `3.72` to `4.65 / 5.0` with `0.0%` citation hallucination across 77 citations.
3. **Client-Side Bulkhead Rate Limiter**: Added `asyncio.Semaphore` concurrency throttling and `Retry-After` exponential backoff in `OpenAICompatibleClient` to eliminate `429 Too Many Requests` failures under parallel multi-agent load.
4. **Full-Report Eval Judge Window**: Expanded Judge input window from 6k to 16k chars, eliminating truncation bias on `completeness`.

## Model Context Protocol (MCP) Support

- **MCP Server (stdio)**: Expose PrismAgent's research tools (`web_search`, `fetch_webpage`, `read_artifact`) to any MCP host via `uv run python -m yuanagent.mcp.server`.
- **Dynamic MCP Client**: Set `YUAN_MCP_CONFIG_PATH=mcp_servers.json` (see `mcp_servers.example.json`) to dynamically discover and mount external MCP server tools into `ToolRegistry` at startup; inspect mounted tools via `GET /api/tools`.

