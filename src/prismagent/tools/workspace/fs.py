from __future__ import annotations

import difflib
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from prismagent.security.policy import assert_workspace_path
from prismagent.tools.base import BaseTool

IGNORED_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "dist",
    "build",
    ".next",
    ".prism",
}


class WorkspaceFileState:
    """Shared per-session file mtime tracker for optimistic locking & read-before-edit checks."""

    def __init__(self) -> None:
        self.read_mtimes: dict[Path, float] = {}

    def record_read(self, resolved_path: Path) -> None:
        if resolved_path.exists():
            self.read_mtimes[resolved_path] = resolved_path.stat().st_mtime

    def check_stale(self, resolved_path: Path) -> str | None:
        if not resolved_path.exists():
            return None
        if resolved_path not in self.read_mtimes:
            return (
                f"File '{resolved_path.name}' has not been read in this session. "
                "Call read_file first before editing it."
            )
        current_mtime = resolved_path.stat().st_mtime
        if abs(current_mtime - self.read_mtimes[resolved_path]) > 1e-3:
            return (
                f"File '{resolved_path.name}' was modified externally since last read. "
                "Call read_file again to inspect latest contents before editing."
            )
        return None


def _make_unified_diff(rel_path: str, old_text: str, new_text: str) -> str:
    diff_lines = difflib.unified_diff(
        old_text.splitlines(keepends=True),
        new_text.splitlines(keepends=True),
        fromfile=f"a/{rel_path}",
        tofile=f"b/{rel_path}",
        n=3,
    )
    return "".join(diff_lines)


def _is_binary(raw: bytes) -> bool:
    return b"\x00" in raw[:4096]


class ReadFileArgs(BaseModel):
    path: str = Field(..., description="Path to file relative to workspace root.")
    start_line: int = Field(default=1, ge=1, description="1-indexed first line to read.")
    end_line: int | None = Field(
        default=None, ge=1, description="1-indexed last line (inclusive). Max 400 lines per read."
    )


class ReadFileTool(BaseTool):
    name = "read_file"
    description = (
        "Read a text file inside the workspace with 1-indexed line numbers. "
        "Returns up to 400 lines per call; use start_line/end_line to page through large files."
    )
    risk_level = "read"
    is_concurrency_safe = True
    args_schema = ReadFileArgs

    def __init__(self, workspace_root: Path, file_state: WorkspaceFileState) -> None:
        self.workspace_root = workspace_root.resolve()
        self.file_state = file_state

    async def run(
        self, path: str, start_line: int = 1, end_line: int | None = None
    ) -> tuple[str, str | None]:
        resolved = assert_workspace_path(self.workspace_root, path)
        if not resolved.exists():
            return f"Error: File '{path}' does not exist.", None
        if resolved.is_dir():
            return f"Error: '{path}' is a directory. Use glob_files to list contents.", None

        raw = resolved.read_bytes()
        if _is_binary(raw):
            return f"Error: '{path}' appears to be a binary file ({len(raw)} bytes).", None

        text = raw.decode("utf-8", errors="replace")
        lines = text.splitlines()
        total = len(lines)
        start_idx = max(0, start_line - 1)
        max_end = min(total, start_idx + 400)
        end_idx = min(max_end, end_line) if end_line is not None else max_end

        self.file_state.record_read(resolved)

        rel = resolved.relative_to(self.workspace_root).as_posix()
        numbered = [
            f"L{idx:04d}: {lines[idx - 1]}" for idx in range(start_idx + 1, end_idx + 1)
        ]
        header = f"[file={rel} lines={start_idx + 1}-{end_idx} of {total}]"
        body = "\n".join(numbered)
        if len(body) > 32_000:
            body = body[:32_000] + "\n... [truncated at 32KB; narrow line range]"
        return f"{header}\n{body}", None


class WriteFileArgs(BaseModel):
    path: str = Field(..., description="File path relative to workspace root.")
    content: str = Field(..., description="Complete file contents to write.")
    overwrite: bool = Field(
        default=False, description="Must be true to overwrite an already-existing file."
    )


class WriteFileTool(BaseTool):
    name = "write_file"
    description = (
        "Create a new file (or overwrite an existing file when overwrite=true) inside the workspace. "
        "Prefer edit_file for surgical edits to existing files."
    )
    risk_level = "write"
    is_concurrency_safe = False
    args_schema = WriteFileArgs

    def __init__(self, workspace_root: Path, file_state: WorkspaceFileState) -> None:
        self.workspace_root = workspace_root.resolve()
        self.file_state = file_state
        self._last_diff: str | None = None

    def preview_diff(self, arguments: dict[str, Any]) -> str | None:
        try:
            path = str(arguments.get("path", ""))
            content = str(arguments.get("content", ""))
            resolved = assert_workspace_path(self.workspace_root, path)
            old_text = resolved.read_text(encoding="utf-8", errors="replace") if resolved.exists() else ""
            rel = resolved.relative_to(self.workspace_root).as_posix()
            return _make_unified_diff(rel, old_text, content)
        except Exception:  # noqa: BLE001
            return None

    def last_diff(self) -> str | None:
        return self._last_diff

    async def run(
        self, path: str, content: str, overwrite: bool = False
    ) -> tuple[str, str | None]:
        self._last_diff = None
        resolved = assert_workspace_path(self.workspace_root, path)
        if resolved.exists() and not overwrite:
            return (
                f"Error: File '{path}' already exists. Pass overwrite=true or use edit_file.",
                None,
            )
        old_text = (
            resolved.read_text(encoding="utf-8", errors="replace") if resolved.exists() else ""
        )
        resolved.parent.mkdir(parents=True, exist_ok=True)
        resolved.write_text(content, encoding="utf-8")
        self.file_state.record_read(resolved)

        rel = resolved.relative_to(self.workspace_root).as_posix()
        diff = _make_unified_diff(rel, old_text, content)
        self._last_diff = diff
        line_count = len(content.splitlines())
        return f"Wrote {rel} ({line_count} lines).\n{diff[:2000]}", None


class EditSpec(BaseModel):
    target: str = Field(..., min_length=1, description="Exact existing text to replace (must match uniquely).")
    replacement: str = Field(..., description="Replacement text (empty string to delete).")


class EditFileArgs(BaseModel):
    path: str = Field(..., description="File path relative to workspace root.")
    edits: list[EditSpec] = Field(
        ..., min_length=1, description="Atomic list of exact search-and-replace edits."
    )


class EditFileTool(BaseTool):
    name = "edit_file"
    description = (
        "Atomically apply one or more exact search-and-replace edits to an existing workspace file. "
        "Each target must uniquely match existing text. Fails without partial writes if any target misses or is ambiguous."
    )
    risk_level = "write"
    is_concurrency_safe = False
    args_schema = EditFileArgs

    def __init__(self, workspace_root: Path, file_state: WorkspaceFileState) -> None:
        self.workspace_root = workspace_root.resolve()
        self.file_state = file_state
        self._last_diff: str | None = None

    @staticmethod
    def _compute_patched(old_text: str, edits: list[dict[str, str]]) -> tuple[str | None, list[str]]:
        errors: list[str] = []
        spans: list[tuple[int, int, str]] = []

        for idx, item in enumerate(edits, start=1):
            target = item["target"]
            replacement = item["replacement"]
            count = old_text.count(target)
            if count == 0:
                errors.append(
                    f"Edit #{idx}: target snippet not found in file. "
                    "Verify exact whitespace/indentation via read_file."
                )
            elif count > 1:
                errors.append(
                    f"Edit #{idx}: target matched {count} times (ambiguous). "
                    "Include 2-3 surrounding lines to make the match unique."
                )
            else:
                start = old_text.index(target)
                spans.append((start, start + len(target), replacement))

        if errors:
            return None, errors

        # Check overlaps before mutating
        spans.sort(key=lambda s: s[0])
        for i in range(len(spans) - 1):
            if spans[i][1] > spans[i + 1][0]:
                return None, ["Edits overlap with each other; combine neighboring edits into one."]

        # Apply from end to start so offsets stay exact
        new_text = old_text
        for start, end, replacement in reversed(spans):
            new_text = new_text[:start] + replacement + new_text[end:]
        return new_text, []

    def preview_diff(self, arguments: dict[str, Any]) -> str | None:
        try:
            path = str(arguments.get("path", ""))
            edits = arguments.get("edits") or []
            resolved = assert_workspace_path(self.workspace_root, path)
            if not resolved.exists():
                return None
            old_text = resolved.read_text(encoding="utf-8", errors="replace")
            new_text, errs = self._compute_patched(old_text, edits)
            if errs or new_text is None:
                return None
            rel = resolved.relative_to(self.workspace_root).as_posix()
            return _make_unified_diff(rel, old_text, new_text)
        except Exception:  # noqa: BLE001
            return None

    def last_diff(self) -> str | None:
        return self._last_diff

    async def run(self, path: str, edits: list[dict[str, Any]]) -> tuple[str, str | None]:
        self._last_diff = None
        resolved = assert_workspace_path(self.workspace_root, path)
        if not resolved.exists():
            return f"Error: File '{path}' does not exist. Use write_file to create it.", None

        stale_msg = self.file_state.check_stale(resolved)
        if stale_msg:
            return f"Error: {stale_msg}", None

        old_text = resolved.read_text(encoding="utf-8", errors="replace")
        new_text, errs = self._compute_patched(old_text, edits)
        if errs or new_text is None:
            return "Error applying edits (no changes written):\n- " + "\n- ".join(errs), None

        resolved.write_text(new_text, encoding="utf-8")
        self.file_state.record_read(resolved)

        rel = resolved.relative_to(self.workspace_root).as_posix()
        diff = _make_unified_diff(rel, old_text, new_text)
        self._last_diff = diff
        return f"Applied {len(edits)} edit(s) to {rel}.\n{diff[:3000]}", None


class GlobFilesArgs(BaseModel):
    pattern: str = Field(default="**/*", description="Glob pattern relative to search root.")
    path: str = Field(default=".", description="Subdirectory relative to workspace root.")
    max_results: int = Field(default=100, ge=1, le=500)


class GlobFilesTool(BaseTool):
    name = "glob_files"
    description = (
        "List files matching a glob pattern inside the workspace, automatically ignoring "
        ".git, node_modules, .venv, __pycache__, and build outputs."
    )
    risk_level = "read"
    is_concurrency_safe = True
    args_schema = GlobFilesArgs

    def __init__(self, workspace_root: Path) -> None:
        self.workspace_root = workspace_root.resolve()

    async def run(
        self, pattern: str = "**/*", path: str = ".", max_results: int = 100
    ) -> tuple[str, str | None]:
        search_root = assert_workspace_path(self.workspace_root, path)
        if not search_root.exists():
            return f"Error: Directory '{path}' does not exist.", None

        matches: list[str] = []
        for item in sorted(search_root.glob(pattern)):
            rel_parts = item.relative_to(self.workspace_root).parts
            if any(part in IGNORED_DIRS for part in rel_parts):
                continue
            if item.is_file():
                matches.append(item.relative_to(self.workspace_root).as_posix())
                if len(matches) >= max_results:
                    break

        if not matches:
            return f"No files matched '{pattern}' under '{path}'.", None
        suffix = f"\n... (capped at {max_results} files)" if len(matches) >= max_results else ""
        return "\n".join(matches) + suffix, None
