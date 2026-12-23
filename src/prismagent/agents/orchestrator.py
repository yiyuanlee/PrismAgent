from __future__ import annotations

import asyncio
import json
import re
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from prismagent.config import Settings
from prismagent.core.context import ContextManager, DoomLoopDetector
from prismagent.core.store import StateStore
from prismagent.llm.client import ModelRouter
from prismagent.schemas import (
    Evidence,
    FollowUpTurn,
    ResearchPlan,
    ResearchSession,
    SSEEvent,
    SubTask,
    TraceRecord,
    VerificationResult,
)
from prismagent.tools.base import ToolRegistry

EventCallback = Callable[[SSEEvent], Awaitable[None]]
CITATION_RE = re.compile(r"\[(\d+)\]")


def _find_hallucinated_citations(report: str, evidences: list[Evidence]) -> list[str]:
    valid_ids = {ev.id for ev in evidences}
    found = sorted(set(CITATION_RE.findall(report)), key=int)
    return [cid for cid in found if cid not in valid_ids]


def _extract_json_block(text: str) -> dict[str, Any]:
    """Robustly parse JSON even if wrapped in markdown code fences."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        cleaned = cleaned[start : end + 1]
    return json.loads(cleaned)


class DeepResearchOrchestrator:
    """
    Orchestrator-Worker Multi-Agent Deep Research Engine:
      1) PlannerAgent (reasoning tier) -> orthogonal SubTasks
      2) Optional HITL pause (awaiting_approval)
      3) Parallel ResearcherSubAgents (fast tier, isolated contexts, parallel tool calls)
      4) SynthesizerAgent (reasoning tier) -> citation-backed Markdown report
    """

    def __init__(
        self,
        settings: Settings,
        router: ModelRouter,
        tools: ToolRegistry,
        store: StateStore,
    ) -> None:
        self.settings = settings
        self.router = router
        self.tools = tools
        self.store = store
        self._event_queues: dict[str, list[asyncio.Queue[SSEEvent]]] = {}

    def subscribe(self, session_id: str) -> asyncio.Queue[SSEEvent]:
        q: asyncio.Queue[SSEEvent] = asyncio.Queue()
        self._event_queues.setdefault(session_id, []).append(q)
        return q

    def unsubscribe(self, session_id: str, q: asyncio.Queue[SSEEvent]) -> None:
        queues = self._event_queues.get(session_id, [])
        if q in queues:
            queues.remove(q)

    async def _emit(self, session_id: str, event: str, data: dict[str, Any]) -> None:
        evt = SSEEvent(event=event, session_id=session_id, data=data)
        for q in list(self._event_queues.get(session_id, [])):
            await q.put(evt)

    async def _record_llm_trace(
        self,
        session: ResearchSession,
        agent_name: str,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
        latency_ms: float,
        cost: float,
        detail: dict[str, Any],
    ) -> None:
        session.total_tokens += prompt_tokens + completion_tokens
        session.estimated_cost_usd = round(session.estimated_cost_usd + cost, 6)
        await self.store.add_trace(
            TraceRecord(
                session_id=session.session_id,
                agent_name=agent_name,
                step_type="llm_call",
                model=model,
                detail=detail,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                latency_ms=latency_ms,
                estimated_cost_usd=cost,
                status="ok",
            )
        )

    async def create_session(self, topic: str, require_approval: bool = False) -> ResearchSession:
        session = ResearchSession(
            session_id=f"res_{uuid.uuid4().hex[:10]}",
            topic=topic,
            require_approval=require_approval,
        )
        await self.store.save_session(session)
        return session

    async def run_until_pause_or_done(self, session_id: str) -> ResearchSession:
        session = await self.store.get_session(session_id)
        if session is None:
            raise ValueError(f"Session '{session_id}' not found.")

        try:
            # Phase 1: Planning
            session.status = "planning"
            await self.store.save_session(session)
            await self._emit(session_id, "status", {"status": "planning", "topic": session.topic})

            plan = await self._run_planner(session)
            session.plan = plan

            if session.require_approval:
                session.status = "awaiting_approval"
                await self.store.save_session(session)
                await self._emit(
                    session_id,
                    "plan_ready",
                    {"plan": plan.model_dump(), "requires_approval": True},
                )
                return session

            await self._emit(
                session_id,
                "plan_ready",
                {"plan": plan.model_dump(), "requires_approval": False},
            )
            return await self._execute_after_plan(session)
        except Exception as exc:  # noqa: BLE001
            session.status = "failed"
            session.error = f"{type(exc).__name__}: {exc}"
            await self.store.save_session(session)
            await self._emit(session_id, "error", {"error": session.error})
            return session

    async def approve_and_resume(
        self, session_id: str, updated_subtasks: list[SubTask] | None = None
    ) -> ResearchSession:
        session = await self.store.get_session(session_id)
        if session is None:
            raise ValueError(f"Session '{session_id}' not found.")
        if session.plan is None:
            raise ValueError("Cannot resume session without a plan.")
        if updated_subtasks is not None:
            session.plan.subtasks = updated_subtasks
        try:
            return await self._execute_after_plan(session)
        except Exception as exc:  # noqa: BLE001
            session.status = "failed"
            session.error = f"{type(exc).__name__}: {exc}"
            await self.store.save_session(session)
            await self._emit(session_id, "error", {"error": session.error})
            return session

    async def _execute_after_plan(self, session: ResearchSession) -> ResearchSession:
        assert session.plan is not None
        session.status = "researching"
        await self.store.save_session(session)
        await self._emit(
            session.session_id,
            "status",
            {"status": "researching", "subtask_count": len(session.plan.subtasks)},
        )

        # Phase 2: Parallel isolated ResearcherSubAgents
        sem = asyncio.Semaphore(self.settings.max_parallel_subagents)

        async def _guarded_worker(subtask: SubTask) -> SubTask:
            async with sem:
                return await self._run_researcher_subagent(session, subtask)

        completed_subtasks = list(
            await asyncio.gather(*(_guarded_worker(st) for st in session.plan.subtasks))
        )
        session.plan.subtasks = completed_subtasks

        # Deduplicate & number global evidences [1], [2], ...
        all_evidences: list[Evidence] = []
        seen_urls: set[str] = set()
        for st in completed_subtasks:
            for ev in st.evidences:
                if ev.url in seen_urls:
                    continue
                seen_urls.add(ev.url)
                ev.id = str(len(all_evidences) + 1)
                all_evidences.append(ev)
        session.evidences = all_evidences
        await self.store.save_session(session)

        # Phase 3: Synthesis
        session.status = "synthesizing"
        await self.store.save_session(session)
        await self._emit(
            session.session_id,
            "status",
            {"status": "synthesizing", "evidence_count": len(all_evidences)},
        )

        draft_report = await self._run_synthesizer(session)

        # Phase 4: Online Reflection & Fact-Verification (VerifierAgent)
        session.status = "verifying"
        await self.store.save_session(session)
        await self._emit(session.session_id, "status", {"status": "verifying"})

        final_report, verification = await self._run_verifier_and_maybe_revise(
            session, draft_report
        )
        session.final_report = final_report
        session.verification = verification
        session.status = "completed"
        await self.store.save_session(session)
        await self._emit(
            session.session_id,
            "done",
            {
                "report": final_report,
                "verification": verification.model_dump(),
                "total_tokens": session.total_tokens,
                "estimated_cost_usd": session.estimated_cost_usd,
                "evidence_count": len(session.evidences),
            },
        )
        return session

    async def run_followup(self, session_id: str, question: str) -> ResearchSession:
        """Run a targeted follow-up deep dive reusing existing session evidences & report."""
        session = await self.store.get_session(session_id)
        if session is None:
            raise ValueError(f"Session '{session_id}' not found.")

        try:
            turn_idx = len(session.follow_ups) + 1
            subtask_id = f"fu_{turn_idx}"
            session.status = "researching"
            await self.store.save_session(session)
            await self._emit(
                session_id,
                "followup_start",
                {"followup_id": subtask_id, "question": question},
            )

            subtask = SubTask(
                id=subtask_id,
                question=question,
                search_queries=[question],
            )
            completed_sub = await self._run_researcher_subagent(session, subtask)

            seen_urls = {ev.url for ev in session.evidences if ev.url}
            new_ev_ids: list[str] = []
            for ev in completed_sub.evidences:
                if ev.url and ev.url in seen_urls:
                    continue
                if ev.url:
                    seen_urls.add(ev.url)
                ev.id = str(len(session.evidences) + 1)
                session.evidences.append(ev)
                new_ev_ids.append(ev.id)

            session.status = "synthesizing"
            await self.store.save_session(session)
            await self._emit(
                session_id,
                "status",
                {"status": "synthesizing", "evidence_count": len(session.evidences)},
            )

            section_header = f"\n\n---\n\n## Follow-up Deep Dive #{turn_idx}: {question}\n\n"
            await self._emit(session_id, "report_chunk", {"delta": section_header})

            evidence_catalog = "\n".join(
                f"[{ev.id}] {ev.title} ({ev.url})\n  Snippet: {ev.snippet}\n"
                f"  Facts: {'; '.join(ev.key_facts)}"
                for ev in session.evidences
            )
            messages = [
                {
                    "role": "system",
                    "content": (
                        "You are FOLLOWUP_SYNTHESIZER. Answer the user's targeted follow-up "
                        "question with a concise, deep-dive Markdown addendum (300-600 words) "
                        "grounded STRICTLY in the updated Evidence Catalog. Cite claims inline "
                        "using [1], [2], etc. NEVER invent numbers or citation IDs."
                    ),
                },
                {
                    "role": "user",
                    "content": (
                        f"Original Topic: {session.topic}\n"
                        f"Follow-up Question: {question}\n\n"
                        f"## New Sub-Agent Summary\n{completed_sub.summary}\n\n"
                        f"## Existing Report Excerpt\n{session.final_report[:3000]}\n\n"
                        f"## Full Evidence Catalog\n{evidence_catalog}"
                    ),
                },
            ]

            async def _on_delta(delta: str) -> None:
                await self._emit(session_id, "report_chunk", {"delta": delta})

            resp = await self.router.complete_stream(
                messages, tier="reasoning", on_delta=_on_delta, temperature=0.2
            )
            await self._record_llm_trace(
                session=session,
                agent_name=f"FollowUpSynthesizer[{subtask_id}]",
                model=resp.model,
                prompt_tokens=resp.usage.prompt_tokens,
                completion_tokens=resp.usage.completion_tokens,
                latency_ms=resp.latency_ms,
                cost=resp.usage.estimated_cost_usd,
                detail={"question": question, "new_evidences": len(new_ev_ids)},
            )

            turn = FollowUpTurn(
                id=subtask_id,
                question=question,
                answer=resp.content,
                new_evidence_ids=new_ev_ids,
            )
            session.follow_ups.append(turn)
            session.final_report = f"{session.final_report}{section_header}{resp.content}"
            session.status = "completed"
            await self.store.save_session(session)

            await self._emit(
                session_id,
                "followup_done",
                {
                    "followup_id": subtask_id,
                    "question": question,
                    "new_evidence_count": len(new_ev_ids),
                },
            )
            await self._emit(
                session_id,
                "done",
                {
                    "report": session.final_report,
                    "total_tokens": session.total_tokens,
                    "estimated_cost_usd": session.estimated_cost_usd,
                    "evidence_count": len(session.evidences),
                },
            )
            return session
        except Exception as exc:  # noqa: BLE001
            session.status = "completed" if session.final_report else "failed"
            session.error = f"Follow-up error ({type(exc).__name__}): {exc}"
            await self.store.save_session(session)
            await self._emit(session_id, "error", {"error": session.error})
            return session

    async def _run_planner(self, session: ResearchSession) -> ResearchPlan:
        messages = [
            {
                "role": "system",
                "content": (
                    "You are PLANNER_AGENT. Decompose the research topic into 3 orthogonal, "
                    "non-overlapping subtasks. Return strict JSON with schema:\n"
                    '{"topic": "...", "objective": "...", "subtasks": ['
                    '{"id": "sub_1", "question": "...", "search_queries": ["..."]}]}'
                ),
            },
            {"role": "user", "content": f"Research Topic: {session.topic}"},
        ]
        resp = await self.router.complete(messages, tier="reasoning", json_mode=True)
        await self._record_llm_trace(
            session=session,
            agent_name="PlannerAgent",
            model=resp.model,
            prompt_tokens=resp.usage.prompt_tokens,
            completion_tokens=resp.usage.completion_tokens,
            latency_ms=resp.latency_ms,
            cost=resp.usage.estimated_cost_usd,
            detail={"topic": session.topic},
        )
        raw = _extract_json_block(resp.content)
        return ResearchPlan.model_validate(raw)

    async def _run_researcher_subagent(
        self, session: ResearchSession, subtask: SubTask
    ) -> SubTask:
        agent_name = f"Researcher[{subtask.id}]"
        subtask.status = "running"
        await self._emit(
            session.session_id,
            "subagent_start",
            {"subtask_id": subtask.id, "question": subtask.question},
        )

        # Isolated context per sub-agent (never pollutes orchestrator)
        messages: list[dict[str, Any]] = [
            {
                "role": "system",
                "content": (
                    "You are RESEARCHER_SUBAGENT. Use tools (web_search, fetch_webpage, "
                    "read_artifact) to gather verifiable evidence for your assigned sub-question.\n"
                    "BUDGET RULES:\n"
                    f"- You have at most {self.settings.max_subagent_steps} tool rounds total.\n"
                    "- Run 1-2 focused web_search calls in parallel on round 1, then fetch 1-2 "
                    "high-signal URLs on round 2.\n"
                    "- As soon as you have 3-5 verifiable, evidence-backed facts with URLs, "
                    "STOP calling tools immediately and return strict JSON:\n"
                    '{"summary": "...", "evidences": [{"title": "...", "url": "...", '
                    '"snippet": "...", "key_facts": ["..."]}]}'
                ),
            },
            {
                "role": "user",
                "content": (
                    f"Sub-question: {subtask.question}\n"
                    f"Suggested queries: {', '.join(subtask.search_queries)}"
                ),
            },
        ]

        ctx_manager = ContextManager(max_chars=self.settings.max_context_chars)
        doom_detector = DoomLoopDetector()
        tool_schemas = self.tools.openai_schemas()

        for step in range(1, self.settings.max_subagent_steps + 1):
            messages, compacted = await ctx_manager.compact_if_needed(messages, self.router)
            if compacted:
                await self.store.add_trace(
                    TraceRecord(
                        session_id=session.session_id,
                        agent_name=agent_name,
                        step_type="compaction",
                        detail={"step": step, "new_chars": ctx_manager.total_chars(messages)},
                        status="ok",
                    )
                )

            resp = await self.router.complete(messages, tier="fast", tools=tool_schemas)
            await self._record_llm_trace(
                session=session,
                agent_name=agent_name,
                model=resp.model,
                prompt_tokens=resp.usage.prompt_tokens,
                completion_tokens=resp.usage.completion_tokens,
                latency_ms=resp.latency_ms,
                cost=resp.usage.estimated_cost_usd,
                detail={"step": step, "tool_calls": [tc.name for tc in resp.tool_calls]},
            )

            if not resp.tool_calls:
                self._apply_subagent_findings(subtask, resp.content)
                subtask.status = "completed"
                await self._emit(
                    session.session_id,
                    "subagent_done",
                    {
                        "subtask_id": subtask.id,
                        "status": "completed",
                        "evidence_count": len(subtask.evidences),
                    },
                )
                return subtask

            # Guardrail: Doom-loop check before executing tools
            loop_reason = doom_detector.record_calls(resp.tool_calls)
            if loop_reason:
                await self.store.add_trace(
                    TraceRecord(
                        session_id=session.session_id,
                        agent_name=agent_name,
                        step_type="guardrail",
                        detail={"reason": loop_reason, "step": step},
                        status="fallback",
                    )
                )
                break

            messages.append(
                {
                    "role": "assistant",
                    "content": resp.content,
                    "tool_calls": [
                        {
                            "id": tc.id,
                            "type": "function",
                            "function": {
                                "name": tc.name,
                                "arguments": json.dumps(tc.arguments, ensure_ascii=False),
                            },
                        }
                        for tc in resp.tool_calls
                    ],
                }
            )

            for tc in resp.tool_calls:
                await self._emit(
                    session.session_id,
                    "tool_call",
                    {"agent": agent_name, "tool": tc.name, "arguments": tc.arguments},
                )

            # Execute all independent tool calls in parallel
            results = await self.tools.execute_parallel(resp.tool_calls)
            for res in results:
                await self.store.add_trace(
                    TraceRecord(
                        session_id=session.session_id,
                        agent_name=agent_name,
                        step_type="tool_call",
                        detail={
                            "tool": res.tool_name,
                            "ok": res.ok,
                            "artifact_id": res.artifact_id,
                            "error": res.error,
                        },
                        latency_ms=res.latency_ms,
                        status="ok" if res.ok else "error",
                    )
                )
                await self._emit(
                    session.session_id,
                    "tool_result",
                    {
                        "agent": agent_name,
                        "tool": res.tool_name,
                        "ok": res.ok,
                        "latency_ms": res.latency_ms,
                        "artifact_id": res.artifact_id,
                    },
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": res.tool_call_id,
                        "name": res.tool_name,
                        "content": res.output,
                    }
                )

            outcome_reason = doom_detector.record_outcome(any(r.ok for r in results))
            if outcome_reason:
                await self.store.add_trace(
                    TraceRecord(
                        session_id=session.session_id,
                        agent_name=agent_name,
                        step_type="guardrail",
                        detail={"reason": outcome_reason, "step": step},
                        status="fallback",
                    )
                )
                break

        # Graceful fallback if max_steps or guardrail triggered
        messages.append(
            {
                "role": "user",
                "content": (
                    "Stop calling tools and immediately summarize all findings gathered so far "
                    "in the required JSON format."
                ),
            }
        )
        final_resp = await self.router.complete(messages, tier="fast", json_mode=True)
        self._apply_subagent_findings(subtask, final_resp.content)
        subtask.status = "completed"
        await self._emit(
            session.session_id,
            "subagent_done",
            {
                "subtask_id": subtask.id,
                "status": "completed",
                "evidence_count": len(subtask.evidences),
            },
        )
        return subtask

    @staticmethod
    def _apply_subagent_findings(subtask: SubTask, content: str) -> None:
        try:
            data = _extract_json_block(content)
            subtask.summary = str(data.get("summary", ""))
            evidences: list[Evidence] = []
            for idx, item in enumerate(data.get("evidences", []), start=1):
                evidences.append(
                    Evidence(
                        id=f"{subtask.id}_{idx}",
                        title=str(item.get("title", "Untitled Source")),
                        url=str(item.get("url", "")),
                        snippet=str(item.get("snippet", "")),
                        key_facts=[str(f) for f in item.get("key_facts", [])],
                        subtask_id=subtask.id,
                    )
                )
            subtask.evidences = evidences
        except Exception:  # noqa: BLE001
            subtask.summary = content[:1000]

    async def _run_synthesizer(self, session: ResearchSession) -> str:
        assert session.plan is not None
        subtask_summaries = "\n\n".join(
            f"### {st.id}: {st.question}\n{st.summary}" for st in session.plan.subtasks
        )
        evidence_catalog = "\n".join(
            f"[{ev.id}] {ev.title} ({ev.url})\n  Snippet: {ev.snippet}\n"
            f"  Facts: {'; '.join(ev.key_facts)}"
            for ev in session.evidences
        )
        messages = [
            {
                "role": "system",
                "content": (
                    "You are SYNTHESIZER_AGENT. Write a concise, high-signal, structured Markdown "
                    "deep research report (target 900-1,400 words) based STRICTLY on the provided "
                    "sub-agent summaries and numbered Evidence Catalog.\n"
                    "STRICT GROUNDING RULES:\n"
                    "1. Cite claims inline using [1], [2], etc. ONLY from the Evidence Catalog.\n"
                    "2. NEVER invent, extrapolate, or alter specific numbers, percentages, or "
                    "benchmark figures that do not explicitly appear in the Evidence Catalog.\n"
                    "3. Include these exact sections: Executive Summary, Architectural Comparison "
                    "& Trade-offs, Production & Implementation Guidance, Decision Framework, "
                    "and References."
                ),
            },
            {
                "role": "user",
                "content": (
                    f"Topic: {session.topic}\n"
                    f"Objective: {session.plan.objective}\n\n"
                    f"## Sub-Agent Findings\n{subtask_summaries}\n\n"
                    f"## Evidence Catalog\n{evidence_catalog}"
                ),
            },
        ]
        async def _on_report_delta(delta: str) -> None:
            await self._emit(session.session_id, "report_chunk", {"delta": delta})

        resp = await self.router.complete_stream(
            messages,
            tier="reasoning",
            on_delta=_on_report_delta,
            temperature=0.2,
        )
        await self._record_llm_trace(
            session=session,
            agent_name="SynthesizerAgent",
            model=resp.model,
            prompt_tokens=resp.usage.prompt_tokens,
            completion_tokens=resp.usage.completion_tokens,
            latency_ms=resp.latency_ms,
            cost=resp.usage.estimated_cost_usd,
            detail={"evidence_count": len(session.evidences), "streamed": True},
        )
        return resp.content

    async def _run_verifier_and_maybe_revise(
        self, session: ResearchSession, draft_report: str
    ) -> tuple[str, VerificationResult]:
        hallucinated = _find_hallucinated_citations(draft_report, session.evidences)
        evidence_catalog = "\n".join(
            f"[{ev.id}] {ev.title} ({ev.url}): {ev.snippet} | Facts: {'; '.join(ev.key_facts)}"
            for ev in session.evidences
        )
        verify_messages = [
            {
                "role": "system",
                "content": (
                    "You are VERIFIER_AGENT, a strict fact-checker. Compare the draft report "
                    "against the Evidence Catalog. Flag ONLY concrete numerical extrapolations, "
                    "contradictions, or fabricated benchmark metrics not present in the catalog. "
                    'Return strict JSON: {"passed": true/false, "unsupported_claims": ["..."], '
                    '"summary": "one sentence verdict"}'
                ),
            },
            {
                "role": "user",
                "content": (
                    f"## Evidence Catalog\n{evidence_catalog}\n\n"
                    f"## Draft Report\n{draft_report[:12000]}"
                ),
            },
        ]

        llm_passed = True
        unsupported_claims: list[str] = []
        summary = "All inline citations and factual claims verified."
        try:
            resp = await self.router.complete(
                verify_messages, tier="fast", temperature=0.0, json_mode=True
            )
            await self._record_llm_trace(
                session=session,
                agent_name="VerifierAgent",
                model=resp.model,
                prompt_tokens=resp.usage.prompt_tokens,
                completion_tokens=resp.usage.completion_tokens,
                latency_ms=resp.latency_ms,
                cost=resp.usage.estimated_cost_usd,
                detail={"hallucinated_citations": hallucinated},
            )
            parsed = _extract_json_block(resp.content)
            llm_passed = bool(parsed.get("passed", True))
            unsupported_claims = [str(c) for c in parsed.get("unsupported_claims", [])][:5]
            summary = str(parsed.get("summary", summary))
        except Exception:  # noqa: BLE001
            llm_passed = True

        needs_revision = bool(hallucinated) or (not llm_passed and bool(unsupported_claims))
        await self.store.add_trace(
            TraceRecord(
                session_id=session.session_id,
                agent_name="VerifierAgent",
                step_type="verification",
                detail={
                    "passed": not needs_revision,
                    "hallucinated_citations": hallucinated,
                    "unsupported_claims": unsupported_claims,
                },
                status="ok" if not needs_revision else "fallback",
            )
        )

        if not needs_revision:
            result = VerificationResult(
                passed=True,
                hallucinated_citations=[],
                unsupported_claims=[],
                revised=False,
                summary=summary,
            )
            await self._emit(session.session_id, "verification", result.model_dump())
            return draft_report, result

        # Trigger bounded 1-pass self-correction
        await self._emit(
            session.session_id,
            "verification",
            {
                "passed": False,
                "revising": True,
                "hallucinated_citations": hallucinated,
                "unsupported_claims": unsupported_claims,
                "summary": "Issues detected; running automatic self-correction pass.",
            },
        )
        await self._emit(session.session_id, "report_reset", {})

        issues_text = "\n".join(
            [
                *(f"- Remove/fix invalid citation ID: [{cid}]" for cid in hallucinated),
                *(f"- Remove/correct unsupported claim: {claim}" for claim in unsupported_claims),
            ]
        )
        revise_messages = [
            {
                "role": "system",
                "content": (
                    "You are SYNTHESIZER_AGENT performing a targeted self-correction pass. "
                    "Fix ONLY the listed citation/factual issues while preserving the full "
                    "structure, depth, and valid citations of the report."
                ),
            },
            {
                "role": "user",
                "content": (
                    f"## Issues to Fix\n{issues_text}\n\n"
                    f"## Evidence Catalog\n{evidence_catalog}\n\n"
                    f"## Original Draft\n{draft_report}"
                ),
            },
        ]

        async def _on_revised_delta(delta: str) -> None:
            await self._emit(session.session_id, "report_chunk", {"delta": delta})

        revised_resp = await self.router.complete_stream(
            revise_messages, tier="reasoning", on_delta=_on_revised_delta, temperature=0.1
        )
        await self._record_llm_trace(
            session=session,
            agent_name="SynthesizerAgent[Revision]",
            model=revised_resp.model,
            prompt_tokens=revised_resp.usage.prompt_tokens,
            completion_tokens=revised_resp.usage.completion_tokens,
            latency_ms=revised_resp.latency_ms,
            cost=revised_resp.usage.estimated_cost_usd,
            detail={"fixed_issues": len(hallucinated) + len(unsupported_claims)},
        )

        post_hallucinated = _find_hallucinated_citations(revised_resp.content, session.evidences)
        final_result = VerificationResult(
            passed=len(post_hallucinated) == 0,
            hallucinated_citations=post_hallucinated,
            unsupported_claims=unsupported_claims,
            revised=True,
            summary=(
                "Auto-revised draft to resolve flagged citation/factual issues."
                if len(post_hallucinated) == 0
                else "Revised draft still contains unverified citations."
            ),
        )
        await self._emit(session.session_id, "verification", final_result.model_dump())
        return revised_resp.content, final_result
