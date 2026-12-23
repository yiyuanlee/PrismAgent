"""Quick connectivity check for configured real LLM provider (.env)."""

from __future__ import annotations

import asyncio

from prismagent.config import get_settings
from prismagent.llm.client import build_llm_router


async def main() -> None:
    settings = get_settings()
    router = build_llm_router(settings)
    print(f"Provider:        {settings.llm_provider}")
    print(f"Base URL:        {settings.base_url}")
    print(f"Fast Model:      {router.fast_model}")
    print(f"Reasoning Model: {router.reasoning_model}")

    for tier in ("fast", "reasoning"):
        resp = await router.complete(
            messages=[
                {"role": "system", "content": "Reply with exactly: OK"},
                {"role": "user", "content": "Health check"},
            ],
            tier=tier,
            temperature=0.0,
        )
        print(
            f"[{tier}] model={resp.model} latency={resp.latency_ms}ms "
            f"tokens={resp.usage.total_tokens} cost=${resp.usage.estimated_cost_usd} "
            f"reply={resp.content.strip()!r}"
        )


if __name__ == "__main__":
    asyncio.run(main())
