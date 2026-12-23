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
