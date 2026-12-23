from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from pydantic import BaseModel, Field

from prismagent.schemas import PlanStep
from prismagent.tools.base import BaseTool

PlanCallback = Callable[[list[PlanStep]], Awaitable[None]]


class UpdatePlanArgs(BaseModel):
    steps: list[PlanStep] = Field(
        ...,
        min_length=1,
        max_length=12,
        description="Full ordered checklist of steps for the current task.",
    )


class UpdatePlanTool(BaseTool):
    name = "update_plan"
    description = (
        "Publish or update the live step-by-step plan shown to the user in the TUI/Web sidebar. "
        "Send the full ordered list whenever starting or completing a step."
    )
    risk_level = "read"
    is_concurrency_safe = False
    args_schema = UpdatePlanArgs

    def __init__(self, on_update: PlanCallback | None = None) -> None:
        self._on_update = on_update
        self.latest_steps: list[PlanStep] = []

    def set_callback(self, on_update: PlanCallback | None) -> None:
        self._on_update = on_update

    async def run(self, steps: list[dict[str, Any]]) -> tuple[str, str | None]:
        parsed = [PlanStep.model_validate(s) for s in steps]
        self.latest_steps = parsed
        if self._on_update is not None:
            await self._on_update(parsed)
        summary = ", ".join(f"{s.title} [{s.status}]" for s in parsed)
        return f"Plan updated ({len(parsed)} steps): {summary}", None
