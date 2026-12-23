from __future__ import annotations

import asyncio
import os
import platform
import shutil
from abc import ABC, abstractmethod
from pathlib import Path


class SandboxRunner(ABC):
    """Abstract OS/container sandbox executor for shell commands."""

    name: str = "noop"

    @abstractmethod
    async def spawn(
        self,
        command: str,
        cwd: Path,
        workspace_root: Path,
        allow_network: bool = False,
        env: dict[str, str] | None = None,
    ) -> asyncio.subprocess.Process:
        raise NotImplementedError


class NoopSandbox(SandboxRunner):
    """Unsandboxed local subprocess runner (fallback when OS sandbox is unavailable)."""

    name = "noop"

    async def spawn(
        self,
        command: str,
        cwd: Path,
        workspace_root: Path,
        allow_network: bool = False,
        env: dict[str, str] | None = None,
    ) -> asyncio.subprocess.Process:
        shell = os.environ.get("SHELL", "/bin/sh")
        return await asyncio.create_subprocess_exec(
            shell,
            "-c",
            command,
            cwd=str(cwd),
            env=env or os.environ.copy(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )


class SeatbeltSandbox(SandboxRunner):
    """macOS native sandbox-exec (Seatbelt) restricting writes to workspace_root & /tmp."""

    name = "seatbelt"

    @staticmethod
    def build_profile(workspace_root: Path, allow_network: bool = False) -> str:
        ws = str(workspace_root.resolve()).replace('"', '\\"')
        home = str(Path.home().resolve()).replace('"', '\\"')
        lines = [
            "(version 1)",
            "(allow default)",
            "(deny file-write*)",
            f'(allow file-write* (subpath "{ws}"))',
            '(allow file-write* (subpath "/tmp"))',
            '(allow file-write* (subpath "/private/tmp"))',
            '(allow file-write* (subpath "/private/var/folders"))',
            '(allow file-write* (literal "/dev/null"))',
            '(allow file-write* (literal "/dev/tty"))',
            f'(deny file-read* (subpath "{home}/.ssh"))',
            f'(deny file-read* (subpath "{home}/.aws"))',
            f'(deny file-read* (subpath "{home}/.gnupg"))',
        ]
        if not allow_network:
            lines.append("(deny network*)")
        return "\n".join(lines)

    async def spawn(
        self,
        command: str,
        cwd: Path,
        workspace_root: Path,
        allow_network: bool = False,
        env: dict[str, str] | None = None,
    ) -> asyncio.subprocess.Process:
        profile = self.build_profile(workspace_root, allow_network=allow_network)
        return await asyncio.create_subprocess_exec(
            "/usr/bin/sandbox-exec",
            "-p",
            profile,
            "/bin/sh",
            "-c",
            command,
            cwd=str(cwd),
            env=env or os.environ.copy(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )


class BubblewrapSandbox(SandboxRunner):
    """Linux bubblewrap (bwrap) sandbox mounting workspace writable and host read-only."""

    name = "bubblewrap"

    async def spawn(
        self,
        command: str,
        cwd: Path,
        workspace_root: Path,
        allow_network: bool = False,
        env: dict[str, str] | None = None,
    ) -> asyncio.subprocess.Process:
        ws = str(workspace_root.resolve())
        args = [
            "bwrap",
            "--ro-bind",
            "/",
            "/",
            "--bind",
            ws,
            ws,
            "--tmpfs",
            "/tmp",
            "--dev",
            "/dev",
            "--proc",
            "/proc",
            "--chdir",
            str(cwd.resolve()),
        ]
        if not allow_network:
            args.append("--unshare-net")
        args.extend(["/bin/sh", "-c", command])
        return await asyncio.create_subprocess_exec(
            *args,
            env=env or os.environ.copy(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )


def build_sandbox_runner(backend: str = "auto") -> SandboxRunner:
    if backend == "noop":
        return NoopSandbox()
    if backend == "seatbelt":
        if Path("/usr/bin/sandbox-exec").exists():
            return SeatbeltSandbox()
        return NoopSandbox()
    if backend == "bubblewrap":
        if shutil.which("bwrap"):
            return BubblewrapSandbox()
        return NoopSandbox()

    # Auto-detect best available OS sandbox
    sys_name = platform.system()
    if sys_name == "Darwin" and Path("/usr/bin/sandbox-exec").exists():
        return SeatbeltSandbox()
    if sys_name == "Linux" and shutil.which("bwrap"):
        return BubblewrapSandbox()
    return NoopSandbox()
