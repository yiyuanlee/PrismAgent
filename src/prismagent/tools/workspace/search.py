from __future__ import annotations

import asyncio
import re
import shutil
import uuid
from pathlib import Path

from pydantic import BaseModel, Field

from prismagent.security.policy import assert_workspace_path
from prismagent.tools.base import BaseTool
from prismagent.tools.workspace.fs import IGNORED_DIRS


class GrepSearchArgs(BaseModel):
    pattern: str = Field(..., min_length=1, description="Regex or literal search pattern.")
    path: str = Field(default=".", description="Directory or file relative to workspace root.")
    glob: str | None = Field(default=None, description="Optional filename glob filter (e.g. '*.py').")
    max_matches: int = Field(default=80, ge=1, le=300)


class GrepSearchTool(BaseTool):
    name = "grep_search"
    description = (
        "Fast regex search across workspace source files (uses ripgrep when available). "
        "Returns file:line:content matches and offloads oversized outputs to an artifact."
    )
    risk_level = "read"
    is_concurrency_safe = True
    args_schema = GrepSearchArgs

    def __init__(
        self,
        workspace_root: Path,
        artifacts_dir: Path,
        inline_char_limit: int = 6000,
    ) -> None:
        self.workspace_root = workspace_root.resolve()
        self.artifacts_dir = artifacts_dir
        self.inline_char_limit = inline_char_limit

    async def run(
        self,
        pattern: str,
        path: str = ".",
        glob: str | None = None,
        max_matches: int = 80,
    ) -> tuple[str, str | None]:
        target = assert_workspace_path(self.workspace_root, path)
        if not target.exists():
            return f"Error: Path '{path}' does not exist.", None

        rg_bin = shutil.which("rg")
        lines: list[str] = []

        if rg_bin:
            cmd = [
                rg_bin,
                "--line-number",
                "--no-heading",
                "--color=never",
                f"--max-count={max_matches}",
            ]
            if glob:
                cmd.extend(["--glob", glob])
            for ig in IGNORED_DIRS:
                cmd.extend(["--glob", f"!{ig}/**"])
            cmd.extend([pattern, str(target)])

            proc = await asyncio.create_subprocess_exec(
                *cmd,
                cwd=str(self.workspace_root),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            out, err = await proc.communicate()
            if proc.returncode not in (0, 1):
                return f"Error running rg: {err.decode('utf-8', errors='replace')}", None
            raw_lines = out.decode("utf-8", errors="replace").splitlines()
            prefix = str(self.workspace_root) + "/"
            for ln in raw_lines[:max_matches]:
                lines.append(ln.removeprefix(prefix))
        else:
            # Pure-Python fallback when ripgrep is not installed
            try:
                regex = re.compile(pattern)
            except re.error as exc:
                return f"Error: Invalid regex '{pattern}': {exc}", None

            files = [target] if target.is_file() else sorted(target.rglob(glob or "*"))
            for fp in files:
                if not fp.is_file():
                    continue
                rel_parts = fp.relative_to(self.workspace_root).parts
                if any(p in IGNORED_DIRS for p in rel_parts):
                    continue
                try:
                    content = fp.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                rel = fp.relative_to(self.workspace_root).as_posix()
                for lineno, text in enumerate(content.splitlines(), start=1):
                    if regex.search(text):
                        lines.append(f"{rel}:{lineno}:{text.strip()}")
                        if len(lines) >= max_matches:
                            break
                if len(lines) >= max_matches:
                    break

        if not lines:
            return f"No matches for pattern '{pattern}' under '{path}'.", None

        full_text = "\n".join(lines)
        if len(full_text) > self.inline_char_limit:
            self.artifacts_dir.mkdir(parents=True, exist_ok=True)
            artifact_id = f"art_{uuid.uuid4().hex[:10]}"
            (self.artifacts_dir / f"{artifact_id}.txt").write_text(full_text, encoding="utf-8")
            excerpt = full_text[: self.inline_char_limit]
            return (
                (
                    f"[Found {len(lines)} matches; full output offloaded to "
                    f"artifact_id={artifact_id}]\n{excerpt}\n..."
                ),
                artifact_id,
            )
        return full_text, None
