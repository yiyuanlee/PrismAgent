from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from prismagent.security.policy import assert_workspace_path
from prismagent.security.sandbox import SandboxRunner
from prismagent.tools.base import BaseTool, OutputCallback


@dataclass
class BackgroundTask:
    task_id: str
    command: str
    process: asyncio.subprocess.Process
    output_lines: list[str] = field(default_factory=list)
    reader_task: asyncio.Task[None] | None = None

    @property
    def running(self) -> bool:
        return self.process.returncode is None


class TaskManager:
    """Tracks background shell commands launched by RunCommandTool."""

    def __init__(self) -> None:
        self._tasks: dict[str, BackgroundTask] = {}

    def register(self, task: BackgroundTask) -> None:
        self._tasks[task.task_id] = task

    def list_tasks(self) -> list[dict[str, str | int | bool | None]]:
        return [
            {
                "task_id": t.task_id,
                "command": t.command,
                "running": t.running,
                "returncode": t.process.returncode,
                "lines": len(t.output_lines),
            }
            for t in self._tasks.values()
        ]

    def get(self, task_id: str) -> BackgroundTask | None:
        return self._tasks.get(task_id)

    async def kill(self, task_id: str) -> str:
        t = self._tasks.get(task_id)
        if t is None:
            return f"Error: Task '{task_id}' not found."
        if t.running:
            t.process.terminate()
            try:
                await asyncio.wait_for(t.process.wait(), timeout=3.0)
            except TimeoutError:
                t.process.kill()
                await t.process.wait()
        if t.reader_task and not t.reader_task.done():
            t.reader_task.cancel()
        return f"Task '{task_id}' terminated (exit={t.process.returncode})."

    async def close_all(self) -> None:
        for tid in list(self._tasks):
            await self.kill(tid)


class RunCommandArgs(BaseModel):
    command: str = Field(..., min_length=1, description="Shell command to execute inside workspace.")
    cwd: str = Field(default=".", description="Working directory relative to workspace root.")
    timeout_sec: float = Field(default=60.0, ge=1.0, le=300.0)
    background: bool = Field(
        default=False, description="Run in background (e.g. dev server) and return task_id."
    )


class RunCommandTool(BaseTool):
    name = "run_command"
    description = (
        "Execute a shell command inside the workspace (protected by OS sandbox when enabled). "
        "Streams stdout/stderr live, offloads large outputs to artifacts, and supports background tasks."
    )
    risk_level = "exec"
    is_concurrency_safe = False
    args_schema = RunCommandArgs

    def __init__(
        self,
        workspace_root: Path,
        artifacts_dir: Path,
        sandbox: SandboxRunner,
        task_manager: TaskManager,
        allow_network: bool = False,
        inline_char_limit: int = 8000,
    ) -> None:
        self.workspace_root = workspace_root.resolve()
        self.artifacts_dir = artifacts_dir
        self.sandbox = sandbox
        self.task_manager = task_manager
        self.allow_network = allow_network
        self.inline_char_limit = inline_char_limit

    async def run(
        self,
        command: str,
        cwd: str = ".",
        timeout_sec: float = 60.0,
        background: bool = False,
    ) -> tuple[str, str | None]:
        return await self.run_streaming(
            on_output=None,
            command=command,
            cwd=cwd,
            timeout_sec=timeout_sec,
            background=background,
        )

    async def run_streaming(
        self,
        on_output: OutputCallback | None,
        command: str,
        cwd: str = ".",
        timeout_sec: float = 60.0,
        background: bool = False,
    ) -> tuple[str, str | None]:
        resolved_cwd = assert_workspace_path(self.workspace_root, cwd)
        if not resolved_cwd.exists() or not resolved_cwd.is_dir():
            return f"Error: Working directory '{cwd}' does not exist.", None

        proc = await self.sandbox.spawn(
            command=command,
            cwd=resolved_cwd,
            workspace_root=self.workspace_root,
            allow_network=self.allow_network,
        )

        if background:
            task_id = f"bg_{uuid.uuid4().hex[:8]}"
            bg = BackgroundTask(task_id=task_id, command=command, process=proc)

            async def _drain_bg() -> None:
                async def _read(stream: asyncio.StreamReader | None, label: str) -> None:
                    if stream is None:
                        return
                    while True:
                        line = await stream.readline()
                        if not line:
                            break
                        text = line.decode("utf-8", errors="replace")
                        bg.output_lines.append(f"[{label}] {text}")
                        if len(bg.output_lines) > 500:
                            del bg.output_lines[:100]

                await asyncio.gather(_read(proc.stdout, "out"), _read(proc.stderr, "err"))
                await proc.wait()

            bg.reader_task = asyncio.create_task(_drain_bg())
            self.task_manager.register(bg)
            return (
                f"Started background task '{task_id}' (sandbox={self.sandbox.name}): {command}",
                None,
            )

        chunks: list[str] = []

        async def _pump(stream: asyncio.StreamReader | None, label: str) -> None:
            if stream is None:
                return
            while True:
                line = await stream.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="replace")
                chunks.append(text)
                if on_output is not None:
                    await on_output(label, text)

        try:
            await asyncio.wait_for(
                asyncio.gather(_pump(proc.stdout, "stdout"), _pump(proc.stderr, "stderr")),
                timeout=timeout_sec,
            )
            returncode = await proc.wait()
        except TimeoutError:
            proc.kill()
            await proc.wait()
            partial = "".join(chunks)[-3000:]
            return (
                (
                    f"Command timed out after {timeout_sec}s (sandbox={self.sandbox.name}).\n"
                    f"Partial output:\n{partial}"
                ),
                None,
            )

        full_output = "".join(chunks)
        header = f"[exit_code={returncode} sandbox={self.sandbox.name}]"
        if len(full_output) > self.inline_char_limit:
            self.artifacts_dir.mkdir(parents=True, exist_ok=True)
            artifact_id = f"art_{uuid.uuid4().hex[:10]}"
            (self.artifacts_dir / f"{artifact_id}.txt").write_text(full_output, encoding="utf-8")
            head = full_output[:2000]
            tail = full_output[-4000:]
            return (
                (
                    f"{header}\n"
                    f"[Output ({len(full_output)} chars) offloaded to artifact_id={artifact_id}]\n"
                    f"--- HEAD ---\n{head}\n--- TAIL ---\n{tail}"
                ),
                artifact_id,
            )
        return f"{header}\n{full_output}" if full_output else f"{header}\n(no output)", None


class ManageTaskArgs(BaseModel):
    action: Literal["list", "status", "kill"]
    task_id: str | None = None


class ManageTaskTool(BaseTool):
    name = "manage_task"
    description = "Inspect or terminate background shell tasks started with run_command(background=true)."
    risk_level = "exec"
    is_concurrency_safe = False
    args_schema = ManageTaskArgs

    def __init__(self, task_manager: TaskManager) -> None:
        self.task_manager = task_manager

    async def run(self, action: str, task_id: str | None = None) -> tuple[str, str | None]:
        if action == "list":
            tasks = self.task_manager.list_tasks()
            if not tasks:
                return "No background tasks.", None
            lines = [
                f"- {t['task_id']} | running={t['running']} | exit={t['returncode']} | {t['command']}"
                for t in tasks
            ]
            return "\n".join(lines), None

        if not task_id:
            return f"Error: task_id is required for action '{action}'.", None
        if action == "status":
            t = self.task_manager.get(task_id)
            if t is None:
                return f"Error: Task '{task_id}' not found.", None
            tail = "".join(t.output_lines[-40:])
            return (
                (
                    f"Task {t.task_id}: running={t.running}, exit={t.process.returncode}\n"
                    f"Recent output:\n{tail or '(none)'}"
                ),
                None,
            )
        if action == "kill":
            return await self.task_manager.kill(task_id), None
        return f"Error: Unknown action '{action}'.", None
