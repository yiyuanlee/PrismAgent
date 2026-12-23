from __future__ import annotations

import asyncio
from pathlib import Path

from textual.widgets import Input, RichLog, Static

from prismagent.cli.tui import PrismAgentTUI
from prismagent.config import Settings


async def test_textual_split_pane_tui_boot_and_mock_turn(tmp_path: Path) -> None:
    (tmp_path / "hello.py").write_text("print('hello prism')\n")
    settings = Settings(
        llm_provider="mock",
        workspace_root=tmp_path,
        db_path=tmp_path / "tui.db",
        artifacts_dir=tmp_path / "artifacts",
    )
    tui = PrismAgentTUI(settings=settings, workspace_root=tmp_path)

    async with tui.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        # Verify core split-pane widgets exist
        assert tui.query_one("#chat-log", RichLog) is not None
        assert tui.query_one("#plan-log", RichLog) is not None
        assert tui.query_one("#diff-log", RichLog) is not None
        assert tui.query_one("#terminal-log", RichLog) is not None
        assert tui.query_one("#status-bar", Static) is not None
        assert tui.session_id.startswith("ag_")

        # Run a slash command (/plan toggles to plan mode)
        inp = tui.query_one("#prompt-input", Input)
        inp.value = "/plan"
        await pilot.press("enter")
        await pilot.pause()
        sess = await tui.store.get_agent_session(tui.session_id)
        assert sess is not None and sess.mode == "plan"

        # Toggle back to code mode and submit a coding prompt
        inp.value = "/plan"
        await pilot.press("enter")
        await pilot.pause()

        inp.value = "Inspect this repository"
        await pilot.press("enter")

        # Wait briefly for mock turn to complete
        for _ in range(30):
            await pilot.pause(0.05)
            s = await tui.store.get_agent_session(tui.session_id)
            if s and s.status == "idle" and s.total_tokens > 0:
                break
            await asyncio.sleep(0.02)

        final_s = await tui.store.get_agent_session(tui.session_id)
        assert final_s is not None
        assert final_s.status == "idle"
        assert final_s.total_tokens > 0
        assert len(final_s.plan_steps) >= 1
