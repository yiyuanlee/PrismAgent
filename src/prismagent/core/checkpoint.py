from __future__ import annotations

import asyncio
import os
import shutil
import tempfile
import uuid
from pathlib import Path

from prismagent.schemas import CheckpointRecord


async def _run_git(
    args: list[str], cwd: Path, env: dict[str, str] | None = None
) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        "git",
        *args,
        cwd=str(cwd),
        env=env or os.environ.copy(),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out, err = await proc.communicate()
    return (
        proc.returncode or 0,
        out.decode("utf-8", errors="replace"),
        err.decode("utf-8", errors="replace"),
    )


class CheckpointManager:
    """
    Non-invasive workspace snapshot & /undo manager.
    - Inside a Git repo: uses a temporary GIT_INDEX_FILE + `git write-tree` to snapshot
      the entire working directory without modifying user's git index or commit history.
    - Outside a Git repo: copies workspace files (excluding heavy build/cache dirs) to backup dir.
    """

    IGNORE_DIRS: frozenset[str] = frozenset(
        {".git", "node_modules", ".venv", "__pycache__", ".pytest_cache", "dist", ".prism"}
    )

    def __init__(self, backup_base_dir: Path) -> None:
        self.backup_base_dir = backup_base_dir

    @staticmethod
    def is_git_repo(workspace_root: Path) -> bool:
        return (workspace_root / ".git").exists()

    async def create(
        self, session_id: str, workspace_root: Path, label: str = ""
    ) -> CheckpointRecord:
        root = workspace_root.resolve()
        ckpt_id = f"ckpt_{uuid.uuid4().hex[:10]}"

        if self.is_git_repo(root):
            with tempfile.NamedTemporaryFile(delete=False) as tmp_idx:
                tmp_idx_path = Path(tmp_idx.name)
            # Remove empty file so git initializes a fresh index cleanly
            tmp_idx_path.unlink(missing_ok=True)
            env = {**os.environ, "GIT_INDEX_FILE": str(tmp_idx_path)}
            try:
                # Best-effort read-tree HEAD (works even on brand new repos with no commits)
                await _run_git(["read-tree", "HEAD"], cwd=root, env=env)
                code_add, _, err_add = await _run_git(["add", "-A"], cwd=root, env=env)
                if code_add != 0:
                    raise RuntimeError(f"git add failed: {err_add}")
                code_wt, out_wt, err_wt = await _run_git(["write-tree"], cwd=root, env=env)
                if code_wt != 0:
                    raise RuntimeError(f"git write-tree failed: {err_wt}")
                tree_sha = out_wt.strip()
                return CheckpointRecord(
                    checkpoint_id=ckpt_id,
                    session_id=session_id,
                    workspace_root=str(root),
                    backend="git_tree",
                    ref_value=tree_sha,
                    label=label[:100],
                )
            finally:
                tmp_idx_path.unlink(missing_ok=True)

        # Fallback for non-Git workspaces: copy small source tree into backup folder
        backup_root = self.backup_base_dir.resolve()
        dest = (backup_root / ckpt_id).resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)

        def _ignore(src: str, names: list[str]) -> set[str]:
            src_path = Path(src).resolve()
            ignored: set[str] = set()
            for n in names:
                if n in self.IGNORE_DIRS:
                    ignored.add(n)
                    continue
                child = (src_path / n).resolve()
                if child in {backup_root, dest} or dest.is_relative_to(child):
                    ignored.add(n)
            return ignored

        shutil.copytree(root, dest, ignore=_ignore, dirs_exist_ok=True)
        return CheckpointRecord(
            checkpoint_id=ckpt_id,
            session_id=session_id,
            workspace_root=str(root),
            backend="file_backup",
            ref_value=str(dest),
            label=label[:100],
        )

    async def diff_since(self, checkpoint: CheckpointRecord) -> str:
        root = Path(checkpoint.workspace_root).resolve()
        if not root.exists():
            return ""
        if checkpoint.backend == "git_tree":
            with tempfile.NamedTemporaryFile(delete=False) as tmp_idx:
                tmp_idx_path = Path(tmp_idx.name)
            tmp_idx_path.unlink(missing_ok=True)
            env = {**os.environ, "GIT_INDEX_FILE": str(tmp_idx_path)}
            try:
                await _run_git(["add", "-A"], cwd=root, env=env)
                _, current_tree, _ = await _run_git(["write-tree"], cwd=root, env=env)
                _, diff_out, _ = await _run_git(
                    ["diff", checkpoint.ref_value, current_tree.strip()], cwd=root
                )
                return diff_out
            finally:
                tmp_idx_path.unlink(missing_ok=True)
        return "(Diff preview requires a Git repository.)"

    @staticmethod
    def split_unified_diff(diff_text: str) -> list[dict[str, object]]:
        """Split a unified git diff into structured per-file entries with +/- line counts."""
        if not diff_text.strip() or diff_text.startswith("(Diff preview"):
            return []
        chunks: list[list[str]] = []
        current: list[str] = []
        for line in diff_text.splitlines():
            if line.startswith("diff --git "):
                if current:
                    chunks.append(current)
                current = [line]
            elif current:
                current.append(line)
        if current:
            chunks.append(current)

        files: list[dict[str, object]] = []
        for block in chunks:
            header = block[0]
            # Parse b/<path> from "diff --git a/foo b/foo"
            parts = header.split(" b/", 1)
            rel_path = parts[1].strip() if len(parts) == 2 else header
            status = "modified"
            added = 0
            removed = 0
            for ln in block[1:]:
                if ln.startswith("new file mode"):
                    status = "added"
                elif ln.startswith("deleted file mode"):
                    status = "deleted"
                elif ln.startswith("+") and not ln.startswith("+++"):
                    added += 1
                elif ln.startswith("-") and not ln.startswith("---"):
                    removed += 1
            files.append(
                {
                    "path": rel_path,
                    "status": status,
                    "added": added,
                    "removed": removed,
                    "diff": "\n".join(block),
                }
            )
        return files

    async def restore_file(self, checkpoint: CheckpointRecord, rel_path: str) -> str:
        """Surgically revert a single workspace file back to its checkpoint state."""
        root = Path(checkpoint.workspace_root).resolve()
        target = (root / rel_path).resolve()
        if not target.is_relative_to(root):
            raise PermissionError(f"Path escape blocked: '{rel_path}'")
        norm_rel = target.relative_to(root).as_posix()

        if checkpoint.backend == "git_tree":
            # Check if file existed in checkpoint tree
            code_ls, out_ls, _ = await _run_git(
                ["ls-tree", checkpoint.ref_value, "--", norm_rel], cwd=root
            )
            if code_ls != 0 or not out_ls.strip():
                # File was added after checkpoint -> delete it
                if target.exists():
                    target.unlink()
                return f"Removed newly added file '{norm_rel}'."

            # Extract exact blob contents from checkpoint tree without touching user index
            code_show, blob_content, err_show = await _run_git(
                ["show", f"{checkpoint.ref_value}:{norm_rel}"], cwd=root
            )
            if code_show != 0:
                raise RuntimeError(f"Failed to restore '{norm_rel}': {err_show}")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(blob_content, encoding="utf-8")
            return f"Reverted '{norm_rel}' to checkpoint {checkpoint.checkpoint_id}."

        backup_file = Path(checkpoint.ref_value) / norm_rel
        if backup_file.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(backup_file, target)
            return f"Reverted '{norm_rel}' from backup checkpoint."
        if target.exists():
            target.unlink()
        return f"Removed newly added file '{norm_rel}'."

    async def commit_changes(
        self,
        workspace_root: Path,
        message: str,
        paths: list[str] | None = None,
    ) -> dict[str, str]:
        """Stage specified paths (or all changes) and create a Git commit."""
        root = workspace_root.resolve()
        if not self.is_git_repo(root):
            raise RuntimeError("Workspace is not a Git repository.")
        clean_msg = message.strip()
        if not clean_msg:
            raise ValueError("Commit message cannot be empty.")

        if paths:
            safe_paths: list[str] = []
            for p in paths:
                resolved = (root / p).resolve()
                if not resolved.is_relative_to(root):
                    raise PermissionError(f"Path escape blocked: '{p}'")
                safe_paths.append(resolved.relative_to(root).as_posix())
            code_add, _, err_add = await _run_git(["add", "--", *safe_paths], cwd=root)
        else:
            code_add, _, err_add = await _run_git(["add", "-A"], cwd=root)
        if code_add != 0:
            raise RuntimeError(f"git add failed: {err_add}")

        code_ci, out_ci, err_ci = await _run_git(["commit", "-m", clean_msg], cwd=root)
        if code_ci != 0:
            detail = (err_ci or out_ci).strip()
            raise RuntimeError(f"git commit failed: {detail}")

        _, sha_out, _ = await _run_git(["rev-parse", "--short", "HEAD"], cwd=root)
        return {"commit_sha": sha_out.strip(), "message": clean_msg, "output": out_ci.strip()}

    async def restore(self, checkpoint: CheckpointRecord) -> str:
        root = Path(checkpoint.workspace_root).resolve()
        if checkpoint.backend == "git_tree":
            with tempfile.NamedTemporaryFile(delete=False) as tmp_idx:
                tmp_idx_path = Path(tmp_idx.name)
            tmp_idx_path.unlink(missing_ok=True)
            env = {**os.environ, "GIT_INDEX_FILE": str(tmp_idx_path)}
            try:
                # Discover files created AFTER checkpoint so we can remove them
                await _run_git(["add", "-A"], cwd=root, env=env)
                _, current_tree, _ = await _run_git(["write-tree"], cwd=root, env=env)
                _, name_status, _ = await _run_git(
                    ["diff", "--name-status", checkpoint.ref_value, current_tree.strip()],
                    cwd=root,
                )
                added_files: list[str] = []
                for line in name_status.splitlines():
                    parts = line.split("\t", 1)
                    if len(parts) == 2 and parts[0].startswith("A"):
                        added_files.append(parts[1])

                # Restore exact file contents from snapshot tree without touching user's real index
                code_rt, _, err_rt = await _run_git(
                    ["read-tree", checkpoint.ref_value], cwd=root, env=env
                )
                if code_rt != 0:
                    raise RuntimeError(f"git read-tree failed: {err_rt}")
                code_co, _, err_co = await _run_git(
                    ["checkout-index", "-a", "-f"], cwd=root, env=env
                )
                if code_co != 0:
                    raise RuntimeError(f"git checkout-index failed: {err_co}")

                for rel in added_files:
                    target = (root / rel).resolve()
                    if target.is_relative_to(root) and target.exists():
                        target.unlink()

                return f"Restored workspace to checkpoint {checkpoint.checkpoint_id} ({checkpoint.ref_value[:8]})."
            finally:
                tmp_idx_path.unlink(missing_ok=True)

        backup_dir = Path(checkpoint.ref_value)
        if not backup_dir.exists():
            raise FileNotFoundError(f"Checkpoint backup '{backup_dir}' not found.")
        shutil.copytree(backup_dir, root, dirs_exist_ok=True)
        return f"Restored workspace files from backup checkpoint {checkpoint.checkpoint_id}."
