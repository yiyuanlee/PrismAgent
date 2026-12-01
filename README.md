# PrismAgent — Multi-Agent Deep Research Engine

A production-grade, framework-free **Multi-Agent Deep Research Platform** built with **Python (FastAPI + asyncio + SQLite + SSE)** and **Next.js (TypeScript + Tailwind CSS)**, demonstrating industrial Agentic Engineering patterns:

- **Orchestrator-Worker Multi-Agent Architecture**: `PlannerAgent` → parallel `ResearcherSubAgent`s with isolated contexts → `SynthesizerAgent` with strict `[1]`, `[2]` citation traceability.
- **Tiered Model Routing**: Supports OpenAI-compatible providers (MiniMax, DeepSeek, Qwen, OpenAI) with `fast` vs `reasoning` model routing, `<think>` tag stripping, 429/5xx exponential backoff retries, and per-step token & cost accounting.
- **Context Engineering**: Automatic Artifact Offloading for large webpage outputs (`fetch_webpage` + `read_artifact`) + LLM-backed context compaction (`ContextManager`).
- **Reliability & Guardrails**: Parallel Tool Calling (`asyncio.gather`), per-tool timeout & error self-healing, Doom-Loop detection (`DoomLoopDetector`), and Human-in-the-Loop (HITL) plan approval with SQLite checkpoint resume.
- **Real-Time Next.js Console**: Live SSE execution timeline, HITL plan editor, parallel sub-agent status cards, rendered Markdown report with clickable evidence citations, and Trace observability dashboard.
- **Observability & Eval Harness**: SQLite trace store + 20-case benchmark (`evals/dataset.json`), deterministic citation hallucination audit, 4-dimension LLM-as-a-Judge scorer, and `--compare` Before/After diff reporting.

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

| Metric | Baseline (`minimax_smoke`) | V2 (`minimax_v2`) | Delta |
| :--- | :---: | :---: | :--- |
| **Pass Rate** | 100.0% | 100.0% | 0.0% |
| **Citation Hallucination Rate** | 0.0% | 0.0% | 0.0% |
| **Avg LLM-as-a-Judge Score (/5)** | 3.72 | **4.78** | **+1.06 (improved)** |
| **Avg Tokens / Task** | 66,118 | **36,061** | **-45.5% (improved)** |
| **Estimated Cost / Task (USD)** | $0.0266 | **$0.0158** | **-40.6% (improved)** |

**Key V2 Engineering Improvements**:
1. **Budget-Aware Sub-Agent Convergence**: Capped sub-agent search rounds and added explicit stop conditions once 3–5 verifiable evidences are collected, cutting token usage by 45.5%.
2. **Strict Numeric Grounding & Concise Synthesis**: Enforced structured 900–1,400 word reports with explicit no-extrapolation constraints, lifting `citation_accuracy` and `depth_and_structure` to 5.0/5.0.
3. **Full-Report Eval Judge Window**: Expanded Judge input window from 6k to 16k chars, eliminating truncation bias on `completeness` (2.1 → 4.9).

