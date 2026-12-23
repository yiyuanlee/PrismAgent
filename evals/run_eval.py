from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# Ensure evals/ siblings (judge.py) can be imported when run as a script
sys.path.insert(0, str(Path(__file__).parent))

from judge import audit_citations, evaluate_report_with_judge

from prismagent.agents.orchestrator import DeepResearchOrchestrator
from prismagent.config import Settings, get_settings
from prismagent.core.store import StateStore
from prismagent.llm.client import ModelRouter, build_llm_router
from prismagent.tools.research_tools import build_default_tool_registry


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, int(pct * (len(ordered) - 1)))
    return round(ordered[idx], 1)


def summarize_results(
    results: list[dict[str, Any]],
    provider: str,
    fast_model: str,
    reasoning_model: str,
    tag: str,
) -> dict[str, Any]:
    total = len(results)
    passed_count = sum(1 for r in results if r["passed"])
    hallucinated_cases = sum(1 for r in results if r["has_hallucinated_citations"])
    latencies = [float(r["latency_ms"]) for r in results]
    judge_scores = [float(r["judge_overall"]) for r in results if r["judge_overall"] is not None]

    return {
        "tag": tag,
        "timestamp": datetime.now(UTC).isoformat(),
        "provider": provider,
        "fast_model": fast_model,
        "reasoning_model": reasoning_model,
        "total_cases": total,
        "passed_cases": passed_count,
        "pass_rate_pct": round(passed_count / max(1, total) * 100, 1),
        "citation_hallucination_rate_pct": round(hallucinated_cases / max(1, total) * 100, 1),
        "avg_judge_score": round(sum(judge_scores) / len(judge_scores), 2)
        if judge_scores
        else None,
        "p50_latency_ms": percentile(latencies, 0.50),
        "p95_latency_ms": percentile(latencies, 0.95),
        "avg_tokens": round(sum(r["tokens"] for r in results) / max(1, total), 1),
        "total_cost_usd": round(sum(r["cost_usd"] for r in results), 6),
        "cases": results,
    }


def render_markdown_report(summary: dict[str, Any]) -> str:
    lines = [
        f"# YuanAgent Eval Report — `{summary['tag']}`",
        "",
        f"- **Provider**: `{summary['provider']}` (`fast={summary['fast_model']}`, `reasoning={summary['reasoning_model']}`)",
        f"- **Pass Rate**: **{summary['passed_cases']}/{summary['total_cases']} ({summary['pass_rate_pct']}%)**",
        f"- **Citation Hallucination Rate**: **{summary['citation_hallucination_rate_pct']}%**",
        f"- **Avg LLM-as-a-Judge Score**: **{summary['avg_judge_score'] if summary['avg_judge_score'] is not None else 'N/A'} / 5.0**",
        f"- **Latency (P50 / P95)**: **{summary['p50_latency_ms']} ms / {summary['p95_latency_ms']} ms**",
        f"- **Avg Tokens / Task**: **{summary['avg_tokens']}**",
        f"- **Total Estimated Cost**: **${summary['total_cost_usd']}**",
        "",
        "| Case | Category | Pass | Subtasks | Evidences | Valid Cites | Halluc. Cites | Judge (/5) | Tokens | Latency (ms) |",
        "| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for r in summary["cases"]:
        mark = "PASS" if r["passed"] else "FAIL"
        judge_str = f"{r['judge_overall']:.2f}" if r["judge_overall"] is not None else "-"
        lines.append(
            f"| {r['id']} | {r['category']} | {mark} | {r['subtasks']} | {r['evidences']} | "
            f"{len(r['valid_citations'])} | {len(r['hallucinated_citations'])} | "
            f"{judge_str} | {r['tokens']} | {r['latency_ms']} |"
        )
    return "\n".join(lines)


def compare_reports(base_path: Path, candidate_path: Path) -> str:
    base = json.loads(base_path.read_text(encoding="utf-8"))
    cand = json.loads(candidate_path.read_text(encoding="utf-8"))

    def fmt_delta(a: float | None, b: float | None, unit: str = "", lower_better: bool = False) -> str:
        if a is None or b is None:
            return "N/A"
        diff = round(b - a, 4)
        sign = "+" if diff > 0 else ""
        indicator = ""
        if diff != 0:
            improved = (diff < 0) if lower_better else (diff > 0)
            indicator = " (improved)" if improved else " (regressed)"
        return f"{sign}{diff}{unit}{indicator}"

    rows = [
        ("Pass Rate (%)", base["pass_rate_pct"], cand["pass_rate_pct"], "%", False),
        (
            "Citation Hallucination (%)",
            base["citation_hallucination_rate_pct"],
            cand["citation_hallucination_rate_pct"],
            "%",
            True,
        ),
        ("Avg Judge Score (/5)", base["avg_judge_score"], cand["avg_judge_score"], "", False),
        ("P95 Latency (ms)", base["p95_latency_ms"], cand["p95_latency_ms"], " ms", True),
        ("Avg Tokens / Task", base["avg_tokens"], cand["avg_tokens"], "", True),
        ("Total Cost (USD)", base["total_cost_usd"], cand["total_cost_usd"], "", True),
    ]

    lines = [
        f"# Eval Comparison: `{base['tag']}` vs `{cand['tag']}`",
        "",
        f"| Metric | `{base['tag']}` | `{cand['tag']}` | Delta |",
        "| :--- | :---: | :---: | :--- |",
    ]
    for label, a, b, unit, lower_better in rows:
        lines.append(f"| {label} | {a} | {b} | {fmt_delta(a, b, unit, lower_better)} |")
    return "\n".join(lines)


async def run_one_case(
    case: dict[str, Any],
    orchestrator: DeepResearchOrchestrator,
    router: ModelRouter,
    use_judge: bool,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    session = await orchestrator.create_session(topic=case["topic"], require_approval=False)
    final = await orchestrator.run_until_pause_or_done(session.session_id)
    latency_ms = round((time.perf_counter() - t0) * 1000, 1)

    citation_audit = audit_citations(final.final_report, final.evidences)
    subtask_count = len(final.plan.subtasks) if final.plan else 0

    judge_score = None
    if use_judge and final.status == "completed" and final.final_report:
        try:
            judge_score = await evaluate_report_with_judge(
                router=router,
                topic=case["topic"],
                report=final.final_report,
                evidences=final.evidences,
            )
        except Exception as exc:  # noqa: BLE001
            print(f"[warn] Judge failed for {case['id']}: {exc}", flush=True)

    passed = (
        final.status == "completed"
        and subtask_count >= case["min_subtasks"]
        and (len(citation_audit.valid_citations) > 0 if case["require_citations"] else True)
        and not citation_audit.has_hallucinated_citations
        and len(final.final_report) > 100
        and (judge_score.overall >= 3.5 if judge_score is not None else True)
    )

    judge_str = f"{judge_score.overall:.2f}" if judge_score else "N/A"
    print(
        f"[eval] {case['id']} | {'PASS' if passed else 'FAIL'} | "
        f"evidences={len(final.evidences)} | judge={judge_str} | "
        f"tokens={final.total_tokens} | {latency_ms}ms",
        flush=True,
    )

    return {
        "id": case["id"],
        "category": case.get("category", "general"),
        "difficulty": case.get("difficulty", "medium"),
        "passed": passed,
        "status": final.status,
        "subtasks": subtask_count,
        "evidences": len(final.evidences),
        "valid_citations": citation_audit.valid_citations,
        "hallucinated_citations": citation_audit.hallucinated_citations,
        "has_hallucinated_citations": citation_audit.has_hallucinated_citations,
        "evidence_utilization_rate": citation_audit.evidence_utilization_rate,
        "judge_overall": judge_score.overall if judge_score else None,
        "judge_detail": judge_score.model_dump() if judge_score else None,
        "tokens": final.total_tokens,
        "cost_usd": final.estimated_cost_usd,
        "latency_ms": latency_ms,
    }


async def run_benchmark(args: argparse.Namespace) -> None:
    dataset_path = Path(__file__).parent / "dataset.json"
    cases: list[dict[str, Any]] = json.loads(dataset_path.read_text(encoding="utf-8"))

    if args.category:
        cases = [c for c in cases if c.get("category") == args.category]
    if args.limit and args.limit > 0:
        cases = cases[: args.limit]

    base_settings = get_settings()
    settings = Settings(
        llm_provider=base_settings.llm_provider,
        api_key=base_settings.api_key,
        base_url=base_settings.base_url,
        fast_model=base_settings.fast_model,
        reasoning_model=base_settings.reasoning_model,
        tavily_api_key=base_settings.tavily_api_key,
        db_path=Path("data/eval.db"),
        artifacts_dir=Path("data/eval_artifacts"),
    )
    store = StateStore(settings.db_path)
    await store.init()
    router = build_llm_router(settings)
    tools = build_default_tool_registry(settings)
    orchestrator = DeepResearchOrchestrator(settings, router, tools, store)

    sem = asyncio.Semaphore(max(1, args.concurrency))

    async def _guarded(case: dict[str, Any]) -> dict[str, Any]:
        async with sem:
            return await run_one_case(case, orchestrator, router, use_judge=not args.skip_judge)

    results = list(await asyncio.gather(*(_guarded(c) for c in cases)))
    summary = summarize_results(
        results=results,
        provider=settings.llm_provider,
        fast_model=router.fast_model,
        reasoning_model=router.reasoning_model,
        tag=args.tag,
    )

    report_md = render_markdown_report(summary)
    print("\n" + report_md + "\n")

    out_dir = Path("data/eval_reports")
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    json_path = out_dir / f"{args.tag}_{ts}.json"
    md_path = out_dir / f"{args.tag}_{ts}.md"
    json_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(report_md, encoding="utf-8")
    print(f"Saved JSON report: {json_path}")
    print(f"Saved Markdown report: {md_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="YuanAgent Automated Evaluation Harness")
    parser.add_argument("--limit", type=int, default=0, help="Run only first N cases (0 = all).")
    parser.add_argument("--category", type=str, default="", help="Filter dataset by category.")
    parser.add_argument("--concurrency", type=int, default=2, help="Max concurrent eval cases.")
    parser.add_argument("--tag", type=str, default="baseline", help="Experiment tag name.")
    parser.add_argument("--skip-judge", action="store_true", help="Skip LLM-as-a-Judge scoring.")
    parser.add_argument(
        "--compare",
        nargs=2,
        metavar=("BASE_JSON", "CANDIDATE_JSON"),
        help="Compare two saved JSON eval reports.",
    )
    args = parser.parse_args()

    if args.compare:
        diff_md = compare_reports(Path(args.compare[0]), Path(args.compare[1]))
        print("\n" + diff_md + "\n")
        return

    asyncio.run(run_benchmark(args))


if __name__ == "__main__":
    main()
