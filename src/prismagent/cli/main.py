from __future__ import annotations

import asyncio
import json
import os
import threading
import time
import webbrowser
from pathlib import Path
from typing import Annotated

import typer
import uvicorn
from rich.console import Console

from prismagent.cli.tui import PrismAgentTUI
from prismagent.config import Settings, get_settings
from prismagent.core.store import StateStore
from prismagent.llm.client import build_llm_router
from prismagent.runtime.engine import AgentRuntime
from prismagent.schemas import ApprovalMode, SessionMode

app = typer.Typer(
    name="prismagent",
    help="PrismAgent — Autonomous Multi-Agent Coding & Deep Research CLI/TUI.",
    invoke_without_command=True,
)
console = Console()


def _build_settings(
    workspace: Path,
    approval: ApprovalMode | None = None,
    sandbox: str | None = None,
    provider: str | None = None,
) -> Settings:
    cfg = get_settings()
    updates: dict[str, object] = {"workspace_root": workspace.resolve()}
    if approval is not None:
        updates["approval_mode"] = approval
    if sandbox is not None:
        updates["sandbox_backend"] = sandbox
    if provider is not None:
        updates["llm_provider"] = provider
    return cfg.model_copy(update=updates)


@app.callback()
def main(
    ctx: typer.Context,
    workspace: Annotated[
        Path,
        typer.Option("--workspace", "-w", help="Workspace directory for the coding agent."),
    ] = Path("."),
    mode: Annotated[
        SessionMode,
        typer.Option("--mode", "-m", help="Initial mode: code, plan, or research."),
    ] = "code",
    approval: Annotated[
        ApprovalMode | None,
        typer.Option("--approval", "-a", help="Approval policy: suggest, auto-edit, or full-auto."),
    ] = None,
    sandbox: Annotated[
        str | None,
        typer.Option("--sandbox", help="Sandbox backend: auto, seatbelt, bubblewrap, or noop."),
    ] = None,
    provider: Annotated[
        str | None,
        typer.Option("--provider", help="Override LLM provider: openai_compatible or mock."),
    ] = None,
) -> None:
    """Launch the full-screen split-pane Textual TUI when no subcommand is given."""
    if ctx.invoked_subcommand is not None:
        return
    cfg = _build_settings(workspace, approval=approval, sandbox=sandbox, provider=provider)
    tui = PrismAgentTUI(
        settings=cfg,
        workspace_root=workspace.resolve(),
        initial_mode=mode,
        initial_approval=approval or cfg.approval_mode,
    )
    tui.run()


@app.command("exec")
def exec_task(
    prompt: Annotated[
        str, typer.Argument(help="Task instruction to execute non-interactively.")
    ],
    workspace: Annotated[Path, typer.Option("--workspace", "-w")] = Path("."),
    approval: Annotated[ApprovalMode, typer.Option("--approval", "-a")] = "full-auto",
    sandbox: Annotated[str, typer.Option("--sandbox")] = "auto",
    provider: Annotated[str | None, typer.Option("--provider")] = None,
    json_output: Annotated[
        bool, typer.Option("--json", help="Emit structured JSON summary.")
    ] = False,
) -> None:
    """Run a single autonomous task headlessly (ideal for CI and shell automation)."""
    cfg = _build_settings(workspace, approval=approval, sandbox=sandbox, provider=provider)

    async def _run() -> int:
        store = StateStore(cfg.db_path)
        await store.init()
        router = build_llm_router(cfg)
        runtime = AgentRuntime(
            settings=cfg,
            router=router,
            store=store,
            workspace_root=workspace.resolve(),
        )
        session = await runtime.create_session(
            title=prompt[:60], mode="code", approval_mode=approval
        )
        queue = runtime.subscribe(session.session_id)

        async def _printer() -> None:
            while True:
                evt = await queue.get()
                if json_output:
                    continue
                if evt.event == "text_delta":
                    console.print(evt.data.get("delta", ""), end="")
                elif evt.event == "tool_call":
                    console.print(
                        f"\n[magenta]⚙ {evt.data.get('tool')}[/magenta] "
                        f"[dim]{json.dumps(evt.data.get('arguments', {}), ensure_ascii=False)[:120]}[/dim]"
                    )
                elif evt.event == "approval_required":
                    # Headless mode rejects unapproved high-risk commands unless auto-allowed
                    await runtime.resolve_approval(
                        session.session_id,
                        str(evt.data.get("call_id", "")),
                        "reject",
                        reason="Headless exec mode requires pre-approved or sandboxed full-auto policy.",
                    )
                elif evt.event in {"turn_done", "turn_cancelled", "error"}:
                    if evt.event == "turn_done":
                        console.print("")
                    break

        printer_task = asyncio.create_task(_printer())
        try:
            final_sess = await runtime.run_turn(session.session_id, prompt)
        finally:
            await asyncio.sleep(0.05)
            printer_task.cancel()
            runtime.unsubscribe(session.session_id, queue)
            await runtime.shutdown()

        if json_output:
            last_assistant = next(
                (
                    m.get("content", "")
                    for m in reversed(final_sess.messages)
                    if m.get("role") == "assistant" and m.get("content")
                ),
                "",
            )
            print(
                json.dumps(
                    {
                        "session_id": final_sess.session_id,
                        "status": final_sess.status,
                        "error": final_sess.error,
                        "answer": last_assistant,
                        "total_tokens": final_sess.total_tokens,
                        "estimated_cost_usd": final_sess.estimated_cost_usd,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        return 0 if final_sess.status == "idle" and not final_sess.error else 1

    raise typer.Exit(code=asyncio.run(_run()))


@app.command("serve")
def serve_api(
    host: str = typer.Option("127.0.0.1", "--host"),
    port: int = typer.Option(8000, "--port", "-p"),
    reload: bool = typer.Option(False, "--reload"),
) -> None:
    """Start the FastAPI backend server for the Next.js Web Console."""
    uvicorn.run("prismagent.api.server:app", host=host, port=port, reload=reload)


@app.command("web")
def launch_web(
    workspace: Annotated[Path, typer.Option("--workspace", "-w")] = Path("."),
    host: Annotated[str, typer.Option("--host")] = "127.0.0.1",
    port: Annotated[int, typer.Option("--port", "-p")] = 8000,
    no_browser: Annotated[
        bool, typer.Option("--no-browser", help="Do not automatically open the browser.")
    ] = False,
) -> None:
    """Launch PrismAgent Web Console + API in a single command (no Node.js needed)."""
    os.environ["PRISM_WORKSPACE_ROOT"] = str(workspace.resolve())
    web_dist = Path(__file__).resolve().parents[1] / "web_dist"
    url = f"http://{host}:{port}"
    if not (web_dist / "index.html").exists():
        console.print(
            "[yellow]Embedded web bundle not found at src/prismagent/web_dist.[/yellow]\n"
            "Build it once via:\n"
            "  cd frontend && PRISM_STATIC_EXPORT=1 npm run build && "
            "rm -rf ../src/prismagent/web_dist && cp -R out ../src/prismagent/web_dist\n"
            f"Starting API server anyway on {url}."
        )
    else:
        console.print(
            f"[bold]PRISM Web Console[/bold] serving [cyan]{workspace.resolve()}[/cyan] at [green]{url}[/green]"
        )
        if not no_browser:
            def _open_later() -> None:
                time.sleep(1.1)
                webbrowser.open(url)

            threading.Thread(target=_open_later, daemon=True).start()

    uvicorn.run("prismagent.api.server:app", host=host, port=port, reload=False)


@app.command("check")
def check_llm() -> None:
    """Verify configured LLM provider (e.g. MiniMax) connectivity and streaming tool call readiness."""
    cfg = get_settings()
    console.print(
        f"[cyan]Provider:[/cyan] {cfg.llm_provider} | "
        f"[cyan]Base URL:[/cyan] {cfg.base_url} | "
        f"[cyan]Fast:[/cyan] {cfg.fast_model} | "
        f"[cyan]Reasoning:[/cyan] {cfg.reasoning_model}"
    )
    if cfg.llm_provider == "mock" or not cfg.api_key:
        console.print(
            "[yellow]Running in mock mode (set PRISM_LLM_PROVIDER=openai_compatible and PRISM_API_KEY in .env for MiniMax).[/yellow]"
        )

    async def _ping() -> None:
        router = build_llm_router(cfg)
        resp = await router.complete_stream(
            messages=[{"role": "user", "content": "Reply with exactly: PRISM_OK"}],
            tier="fast",
        )
        console.print(
            f"[green]✓ Connected![/green] model={resp.model} latency={resp.latency_ms}ms "
            f"tokens={resp.usage.total_tokens} reply={resp.content!r}"
        )

    asyncio.run(_ping())


if __name__ == "__main__":
    app()
