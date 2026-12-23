from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, ClassVar

from rich.markup import escape
from rich.syntax import Syntax
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import (
    Button,
    Footer,
    Header,
    Input,
    RichLog,
    Static,
    TabbedContent,
    TabPane,
)

from prismagent.config import Settings
from prismagent.core.store import StateStore
from prismagent.llm.client import build_llm_router
from prismagent.mcp.client import MCPManager
from prismagent.runtime.engine import AgentRuntime
from prismagent.schemas import AgentEvent, ApprovalDecision, ApprovalMode, SessionMode


class PrismAgentTUI(App[None]):
    """Full-screen split-pane Textual TUI for PrismAgent (Codex / Antigravity style)."""

    TITLE = "PrismAgent"
    SUB_TITLE = "Autonomous Coding & Research Agent"

    CSS = """
    Screen {
        layout: vertical;
        background: #0d1117;
        color: #e6edf3;
    }

    #main-split {
        height: 1fr;
    }

    #left-pane {
        width: 62%;
        height: 100%;
        border-right: solid #30363d;
        padding: 0 1;
    }

    #right-pane {
        width: 38%;
        height: 100%;
        padding: 0 1;
    }

    #chat-log {
        height: 1fr;
        border: round #30363d;
        background: #0d1117;
        padding: 0 1;
    }

    #approval-box {
        display: none;
        height: auto;
        max-height: 14;
        border: heavy #d29922;
        background: #1c1917;
        padding: 1;
        margin-top: 1;
    }

    #approval-box.visible {
        display: block;
    }

    #approval-title {
        color: #f0b429;
        text-style: bold;
    }

    #approval-detail {
        color: #e6edf3;
        margin: 0 0 1 0;
    }

    #approval-actions {
        height: 3;
    }

    #approval-actions Button {
        margin-right: 1;
    }

    #prompt-input {
        margin-top: 1;
        border: round #58a6ff;
        background: #161b22;
    }

    #status-bar {
        height: 1;
        background: #161b22;
        color: #8b949e;
        padding: 0 1;
        content-align: left middle;
    }

    #plan-log, #diff-log, #terminal-log {
        height: 1fr;
        background: #0d1117;
        padding: 0 1;
    }
    """

    BINDINGS: ClassVar[list[Binding]] = [
        Binding("ctrl+x", "cancel_turn", "Cancel Turn", show=True),
        Binding("ctrl+d", "refresh_diff", "Refresh Diff", show=True),
        Binding("ctrl+l", "clear_chat", "Clear Log", show=True),
        Binding("ctrl+q", "quit", "Quit", show=True),
    ]

    def __init__(
        self,
        settings: Settings,
        workspace_root: Path | None = None,
        initial_mode: SessionMode = "code",
        initial_approval: ApprovalMode | None = None,
    ) -> None:
        super().__init__()
        self.settings = settings
        self.workspace_root = (workspace_root or settings.workspace_root).resolve()
        self.initial_mode = initial_mode
        self.initial_approval = initial_approval or settings.approval_mode

        self.store = StateStore(settings.db_path)
        self.router = build_llm_router(settings)
        self.mcp_manager = MCPManager()
        self.runtime = AgentRuntime(
            settings=settings,
            router=self.router,
            store=self.store,
            workspace_root=self.workspace_root,
        )

        self.session_id: str = ""
        self.active_tier: str = "reasoning"
        self._pending_call_id: str | None = None
        self._event_task: asyncio.Task[None] | None = None
        self._event_queue: asyncio.Queue[AgentEvent] | None = None
        self._streaming_text_buf: list[str] = []
        self._streaming_think_buf: list[str] = []

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with Horizontal(id="main-split"):
            with Vertical(id="left-pane"):
                yield RichLog(id="chat-log", wrap=True, highlight=True, markup=True)
                with Vertical(id="approval-box"):
                    yield Static("Tool Approval Required", id="approval-title")
                    yield Static("", id="approval-detail")
                    with Horizontal(id="approval-actions"):
                        yield Button("Approve Once (Y)", id="btn-approve", variant="success")
                        yield Button("Always in Session (A)", id="btn-approve-session", variant="primary")
                        yield Button("Reject (N)", id="btn-reject", variant="error")
                yield Input(
                    placeholder="Ask PrismAgent to inspect, edit, or run tests... (/help for commands)",
                    id="prompt-input",
                )
            with Vertical(id="right-pane"), TabbedContent(id="side-tabs"):
                with TabPane("Plan & Tools", id="tab-plan"):
                    yield RichLog(id="plan-log", wrap=True, markup=True)
                with TabPane("Live Diff", id="tab-diff"):
                    yield RichLog(id="diff-log", wrap=True, markup=False)
                with TabPane("Terminal & Log", id="tab-term"):
                    yield RichLog(id="terminal-log", wrap=True, markup=True)
        yield Static("Initializing PrismAgent...", id="status-bar")
        yield Footer()

    async def on_mount(self) -> None:
        await self.store.init()
        if self.settings.mcp_config_path:
            try:
                await self.mcp_manager.load_from_file(
                    self.settings.mcp_config_path, self.runtime.tools
                )
            except Exception as exc:  # noqa: BLE001
                self._log_chat(f"[yellow]MCP startup warning: {escape(str(exc))}[/yellow]")

        await self._start_new_session()
        self.query_one("#prompt-input", Input).focus()

    async def on_unmount(self) -> None:
        if self._event_task and not self._event_task.done():
            self._event_task.cancel()
        if self._event_queue and self.session_id:
            self.runtime.unsubscribe(self.session_id, self._event_queue)
        await self.runtime.shutdown()
        await self.mcp_manager.close()

    async def _start_new_session(self) -> None:
        if self._event_task and not self._event_task.done():
            self._event_task.cancel()
        if self._event_queue and self.session_id:
            self.runtime.unsubscribe(self.session_id, self._event_queue)

        sess = await self.runtime.create_session(
            mode=self.initial_mode,
            approval_mode=self.initial_approval,
        )
        self.session_id = sess.session_id
        self._event_queue = self.runtime.subscribe(self.session_id)
        self._event_task = asyncio.create_task(self._consume_events())

        self.sub_title = f"{self.workspace_root.name} ({self.session_id})"
        self._render_welcome()
        self._render_plan_sidebar([])
        await self._update_status_bar()

    def _render_welcome(self) -> None:
        chat = self.query_one("#chat-log", RichLog)
        chat.clear()
        chat.write(
            "[bold cyan]PrismAgent v0.2[/bold cyan] — Autonomous Coding & Research Workspace\n"
            f"[dim]Workspace:[/dim] {escape(str(self.workspace_root))}\n"
            f"[dim]Provider:[/dim]  {escape(self.settings.llm_provider)} "
            f"([bold]{escape(self.router.resolve_model('reasoning'))}[/bold])  "
            f"[dim]Sandbox:[/dim] [green]{escape(self.runtime.sandbox.name)}[/green]\n"
            "[dim]Type a coding task or /help for slash commands.[/dim]\n"
        )

    def _log_chat(self, markup: str) -> None:
        self.query_one("#chat-log", RichLog).write(markup)

    def _log_term(self, markup: str) -> None:
        self.query_one("#terminal-log", RichLog).write(markup)

    def _render_plan_sidebar(self, steps: list[dict[str, Any]]) -> None:
        panel = self.query_one("#plan-log", RichLog)
        panel.clear()
        panel.write("[bold cyan]Active Plan[/bold cyan]")
        if not steps:
            panel.write("[dim]No active plan steps yet.[/dim]\n")
        else:
            icons = {
                "pending": "[dim]○[/dim]",
                "in_progress": "[bold yellow]◉[/bold yellow]",
                "done": "[bold green]✓[/bold green]",
                "skipped": "[dim]–[/dim]",
                "failed": "[bold red]✗[/bold red]",
            }
            for idx, st in enumerate(steps, start=1):
                icon = icons.get(str(st.get("status", "pending")), "○")
                title = escape(str(st.get("title", "")))
                panel.write(f" {icon} {idx}. {title}")
            panel.write("")

        panel.write("[bold cyan]Mounted Tools[/bold cyan]")
        for meta in self.runtime.tools.list_metadata():
            risk = meta["risk_level"]
            color = {"read": "green", "write": "yellow", "exec": "red", "network": "cyan"}.get(
                risk, "white"
            )
            panel.write(
                f" • [bold]{escape(meta['name'])}[/bold] [{color}]({risk})[/{color}] "
                f"[dim]{escape(meta['source'])}[/dim]"
            )

    async def _refresh_diff_view(self) -> None:
        diff_log = self.query_one("#diff-log", RichLog)
        diff_log.clear()
        if not self.session_id:
            return
        try:
            ckpt_id, diff_text = await self.runtime.get_diff(self.session_id)
        except Exception as exc:  # noqa: BLE001
            diff_log.write(Text(f"Diff error: {exc}", style="red"))
            return

        if not diff_text.strip():
            diff_log.write(
                Text(
                    f"No workspace changes since checkpoint ({ckpt_id or 'none'}).",
                    style="dim",
                )
            )
            return
        diff_log.write(Syntax(diff_text, "diff", theme="monokai", word_wrap=True))

    async def _update_status_bar(self) -> None:
        sess = await self.store.get_agent_session(self.session_id)
        if sess is None:
            return
        model_name = self.router.resolve_model(
            "fast" if self.active_tier == "fast" else "reasoning"
        )
        bar = self.query_one("#status-bar", Static)
        bar.update(
            f" Status: {sess.status.upper()} | Mode: {sess.mode} | "
            f"Approval: {sess.approval_mode} | Sandbox: {self.runtime.sandbox.name} | "
            f"Model: {model_name} | Tokens: {sess.total_tokens:,} "
            f"(cache: {sess.cached_tokens:,}) | Cost: ${sess.estimated_cost_usd:.4f}"
        )

    # =====================================================================
    # Event Consumer Loop
    # =====================================================================

    async def _consume_events(self) -> None:
        assert self._event_queue is not None
        while True:
            evt = await self._event_queue.get()
            await self._handle_agent_event(evt)

    def _flush_stream_buffers(self) -> None:
        if self._streaming_think_buf:
            thought = "".join(self._streaming_think_buf).strip()
            self._streaming_think_buf.clear()
            if thought:
                preview = thought if len(thought) <= 500 else thought[:500] + "..."
                self._log_chat(f"[dim italic]💭 {escape(preview)}[/dim italic]")
        if self._streaming_text_buf:
            text = "".join(self._streaming_text_buf).strip()
            self._streaming_text_buf.clear()
            if text:
                self._log_chat(f"[bold green]PrismAgent:[/bold green]\n{escape(text)}\n")

    async def _handle_agent_event(self, evt: AgentEvent) -> None:
        et = evt.event
        data = evt.data

        if et == "turn_start":
            self._streaming_text_buf.clear()
            self._streaming_think_buf.clear()
            self._log_term(
                f"[cyan]▶ Turn started[/cyan] [dim]checkpoint={data.get('checkpoint_id')}[/dim]"
            )
            await self._update_status_bar()

        elif et == "reasoning_delta":
            self._streaming_think_buf.append(str(data.get("delta", "")))

        elif et == "text_delta":
            self._streaming_text_buf.append(str(data.get("delta", "")))

        elif et == "tool_call":
            self._flush_stream_buffers()
            tool = escape(str(data.get("tool", "")))
            risk = escape(str(data.get("risk_level", "read")))
            args_str = json.dumps(data.get("arguments", {}), ensure_ascii=False)
            if len(args_str) > 160:
                args_str = args_str[:160] + "..."
            self._log_chat(f"[bold magenta]⚙ {tool}[/bold magenta] [dim]({risk}) {escape(args_str)}[/dim]")
            self._log_term(f"[magenta]→ {tool}[/magenta] {escape(args_str)}")

        elif et == "tool_output_delta":
            chunk = str(data.get("chunk", "")).rstrip("\n")
            if chunk:
                stream = data.get("stream", "stdout")
                style = "red" if stream == "stderr" else "white"
                self._log_term(f"[{style}]{escape(chunk)}[/{style}]")

        elif et == "tool_result":
            tool = escape(str(data.get("tool", "")))
            ok = bool(data.get("ok", False))
            ms = data.get("latency_ms", 0)
            badge = "[green]✓[/green]" if ok else "[red]✗[/red]"
            self._log_chat(f"  {badge} [dim]{tool} finished in {ms}ms[/dim]")
            if data.get("diff"):
                await self._refresh_diff_view()

        elif et == "approval_required":
            self._flush_stream_buffers()
            self._show_approval_prompt(data)
            await self._update_status_bar()

        elif et == "approval_resolved":
            self._hide_approval_prompt()
            decision = escape(str(data.get("decision", "")))
            self._log_chat(f"[yellow]Approval resolved: {decision}[/yellow]")
            await self._update_status_bar()

        elif et == "plan_updated":
            self._render_plan_sidebar(list(data.get("steps") or []))

        elif et == "subagent_event":
            role = escape(str(data.get("role", "Subagent")))
            status = escape(str(data.get("status", "")))
            self._log_chat(f"[cyan]↳ Subagent [{role}]: {status}[/cyan]")

        elif et == "context_compacted":
            lvl = data.get("level", "L1")
            b_tok = data.get("before_tokens", 0)
            a_tok = data.get("after_tokens", 0)
            self._log_chat(f"[dim]🗜 Context compacted ({lvl}: {b_tok} → {a_tok} tokens)[/dim]")

        elif et == "turn_done":
            self._flush_stream_buffers()
            await self._refresh_diff_view()
            await self._update_status_bar()

        elif et == "turn_cancelled":
            self._flush_stream_buffers()
            self._hide_approval_prompt()
            self._log_chat("[yellow]⏹ Turn cancelled.[/yellow]")
            await self._update_status_bar()

        elif et == "error":
            self._flush_stream_buffers()
            self._hide_approval_prompt()
            self._log_chat(f"[bold red]Error:[/bold red] {escape(str(data.get('error', '')))}")
            await self._update_status_bar()

    # =====================================================================
    # Approval UI Controls
    # =====================================================================

    def _show_approval_prompt(self, data: dict[str, Any]) -> None:
        self._pending_call_id = str(data.get("call_id", ""))
        tool = str(data.get("tool_name", ""))
        reason = str(data.get("reason", ""))
        args_str = json.dumps(data.get("arguments", {}), ensure_ascii=False)
        detail = f"Tool: {tool}\nReason: {reason}\nArgs: {args_str[:260]}"
        if data.get("preview_diff"):
            detail += "\nDiff preview available in Live Diff tab."
            diff_log = self.query_one("#diff-log", RichLog)
            diff_log.clear()
            diff_log.write(Syntax(str(data["preview_diff"]), "diff", theme="monokai"))

        self.query_one("#approval-detail", Static).update(detail)
        self.query_one("#approval-box", Vertical).add_class("visible")

    def _hide_approval_prompt(self) -> None:
        self._pending_call_id = None
        self.query_one("#approval-box", Vertical).remove_class("visible")

    async def _submit_approval(self, decision: ApprovalDecision) -> None:
        if not self._pending_call_id:
            return
        call_id = self._pending_call_id
        self._hide_approval_prompt()
        await self.runtime.resolve_approval(self.session_id, call_id, decision)

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        btn_id = event.button.id
        if btn_id == "btn-approve":
            await self._submit_approval("approve")
        elif btn_id == "btn-approve-session":
            await self._submit_approval("approve_session")
        elif btn_id == "btn-reject":
            await self._submit_approval("reject")

    # =====================================================================
    # User Input & Slash Commands
    # =====================================================================

    async def on_input_submitted(self, event: Input.Submitted) -> None:
        raw = event.value.strip()
        event.input.value = ""
        if not raw:
            return

        # Quick single-letter keyboard approval when approval prompt is visible
        if self._pending_call_id and raw.lower() in {"y", "a", "n"}:
            mapping: dict[str, ApprovalDecision] = {
                "y": "approve",
                "a": "approve_session",
                "n": "reject",
            }
            await self._submit_approval(mapping[raw.lower()])
            return

        if raw.startswith("/"):
            await self._handle_slash_command(raw)
            return

        self._log_chat(f"[bold blue]You:[/bold blue] {escape(raw)}")
        if self.runtime.is_running(self.session_id):
            self.runtime.steer(self.session_id, raw)
            self._log_chat("[dim]↳ Queued as live steering input for the active turn.[/dim]")
            return

        self.runtime.start_turn_background(self.session_id, raw)

    async def _handle_slash_command(self, cmdline: str) -> None:
        parts = cmdline.split()
        cmd = parts[0].lower()
        arg = parts[1].lower() if len(parts) > 1 else ""

        if cmd == "/help":
            self._log_chat(
                "[bold cyan]Slash Commands:[/bold cyan]\n"
                "  /plan                  Toggle read-only Plan mode vs Code mode\n"
                "  /mode <suggest|auto-edit|full-auto>  Switch approval policy\n"
                "  /model <fast|reasoning>              Switch LLM routing tier\n"
                "  /diff                  Refresh workspace diff tab\n"
                "  /undo                  Restore workspace to active checkpoint\n"
                "  /compact               Force L2 context compaction\n"
                "  /cost                  Show token, cache, and cost summary\n"
                "  /mcp                   List mounted tools & MCP servers\n"
                "  /clear                 Start a fresh session\n"
            )
            return

        if cmd == "/plan":
            sess = await self.store.get_agent_session(self.session_id)
            if sess:
                next_mode: SessionMode = "code" if sess.mode == "plan" else "plan"
                await self.runtime.update_session_settings(self.session_id, mode=next_mode)
                self._log_chat(f"[cyan]Switched mode to: {next_mode}[/cyan]")
                await self._update_status_bar()
            return

        if cmd == "/mode":
            if arg not in {"suggest", "auto-edit", "full-auto"}:
                self._log_chat("[yellow]Usage: /mode <suggest|auto-edit|full-auto>[/yellow]")
                return
            await self.runtime.update_session_settings(
                self.session_id, approval_mode=arg  # type: ignore[arg-type]
            )
            self._log_chat(f"[cyan]Approval policy set to: {arg}[/cyan]")
            await self._update_status_bar()
            return

        if cmd == "/model":
            if arg not in {"fast", "reasoning"}:
                self._log_chat("[yellow]Usage: /model <fast|reasoning>[/yellow]")
                return
            self.active_tier = arg
            self._log_chat(
                f"[cyan]Model tier set to {arg} ({self.router.resolve_model(arg)})[/cyan]"  # type: ignore[arg-type]
            )
            await self._update_status_bar()
            return

        if cmd == "/diff":
            await self._refresh_diff_view()
            self.query_one("#side-tabs", TabbedContent).active = "tab-diff"
            return

        if cmd == "/undo":
            try:
                msg = await self.runtime.undo(self.session_id)
                self._log_chat(f"[green]↩ {escape(msg)}[/green]")
                await self._refresh_diff_view()
            except Exception as exc:  # noqa: BLE001
                self._log_chat(f"[red]Undo failed: {escape(str(exc))}[/red]")
            return

        if cmd == "/compact":
            meta = await self.runtime.compact_session(self.session_id)
            self._log_chat(f"[cyan]Compaction result:[/cyan] {escape(json.dumps(meta))}")
            return

        if cmd == "/cost":
            sess = await self.store.get_agent_session(self.session_id)
            if sess:
                self._log_chat(
                    f"[cyan]Session Usage:[/cyan] total={sess.total_tokens:,} tokens | "
                    f"cached={sess.cached_tokens:,} | est_cost=${sess.estimated_cost_usd:.5f}"
                )
            return

        if cmd == "/mcp":
            names = [f"{m['name']} ({m['source']})" for m in self.runtime.tools.list_metadata()]
            self._log_chat("[cyan]Mounted tools:[/cyan] " + ", ".join(names))
            return

        if cmd == "/clear":
            await self._start_new_session()
            return

        self._log_chat(f"[yellow]Unknown command '{escape(cmd)}'. Type /help.[/yellow]")

    # =====================================================================
    # Keybinding Actions
    # =====================================================================

    async def action_cancel_turn(self) -> None:
        if self.runtime.cancel(self.session_id):
            self._log_chat("[yellow]Cancelling active turn...[/yellow]")

    async def action_refresh_diff(self) -> None:
        await self._refresh_diff_view()

    def action_clear_chat(self) -> None:
        self.query_one("#chat-log", RichLog).clear()
