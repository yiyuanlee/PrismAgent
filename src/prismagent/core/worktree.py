from __future__ import annotations

import asyncio
import os
import re
from dataclasses import dataclass
from pathlib import Path


@dataclass
class WorktreeInfo:
    session_id: str
    branch: str
    path: Path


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


def _safe_slug(session_id: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]", "_", session_id)[:40]


class WorktreeManager:
    """
    Manages isolated Git worktrees (.prism/worktrees/<session_id>) so multiple
    AgentRuntime threads can edit, test, and iterate in parallel without conflicts.
    """

    def __init__(self, repo_root: Path) -> None:
        self.repo_root = repo_root.resolve()
        self.worktrees_base = self.repo_root / ".prism" / "worktrees"

    def is_git_repo(self) -> bool:
        return (self.repo_root / ".git").exists()

    async def create(self, session_id: str) -> WorktreeInfo:
        if not self.is_git_repo():
            raise RuntimeError("Isolated worktrees require a Git repository.")

        # Verify repository has at least one commit (HEAD exists)
        code_head, _, err_head = await _run_git(["rev-parse", "--verify", "HEAD"], self.repo_root)
        if code_head != 0:
            raise RuntimeError(f"Repository has no HEAD commit yet: {err_head.strip()}")

        slug = _safe_slug(session_id)
        branch = f"prism/{slug}"
        wt_path = (self.worktrees_base / slug).resolve()
        wt_path.parent.mkdir(parents=True, exist_ok=True)

        # Clean up stale worktree if path exists
        if wt_path.exists():
            await _run_git(["worktree", "remove", "--force", str(wt_path)], self.repo_root)

        code, _, err = await _run_git(
            ["worktree", "add", "-b", branch, str(wt_path), "HEAD"],
            cwd=self.repo_root,
        )
        if code != 0:
            # Fallback if branch already exists
            code2, _, err2 = await _run_git(
                ["worktree", "add", str(wt_path), branch],
                cwd=self.repo_root,
            )
            if code2 != 0:
                raise RuntimeError(f"git worktree add failed: {err.strip()} | {err2.strip()}")

        return WorktreeInfo(session_id=session_id, branch=branch, path=wt_path)

    async def merge_to_main(
        self,
        worktree_path: Path,
        branch: str,
        commit_message: str | None = None,
    ) -> dict[str, str]:
        """
        Commit any uncommitted changes inside the isolated worktree, then merge
        its branch cleanly into the parent repository's current HEAD branch.
        """
        wt = worktree_path.resolve()
        if not wt.exists():
            raise FileNotFoundError(f"Worktree path '{wt}' does not exist.")

        # 1. Auto-commit any dirty changes inside the worktree so nothing is lost
        _, status_out, _ = await _run_git(["status", "--porcelain"], cwd=wt)
        if status_out.strip():
            await _run_git(["add", "-A"], cwd=wt)
            msg = (commit_message or f"prism: worktree changes from {branch}").strip()
            code_ci, _, err_ci = await _run_git(["commit", "-m", msg], cwd=wt)
            if code_ci != 0:
                raise RuntimeError(f"Failed to commit worktree changes: {err_ci.strip()}")

        # 2. Check if worktree branch actually has commits ahead of parent HEAD
        _, ahead_out, _ = await _run_git(
            ["rev-list", "--count", f"HEAD..{branch}"], cwd=self.repo_root
        )
        if ahead_out.strip() == "0":
            return {
                "merged": "false",
                "branch": branch,
                "message": f"Branch '{branch}' has no new changes to merge.",
            }

        # 3. Merge into parent repo
        code_m, out_m, err_m = await _run_git(
            ["merge", "--no-edit", branch], cwd=self.repo_root
        )
        if code_m != 0:
            await _run_git(["merge", "--abort"], cwd=self.repo_root)
            raise RuntimeError(
                f"Merge conflict while merging '{branch}' (aborted cleanly): {(err_m or out_m).strip()}"
            )

        _, sha_out, _ = await _run_git(["rev-parse", "--short", "HEAD"], cwd=self.repo_root)
        return {
            "merged": "true",
            "branch": branch,
            "commit_sha": sha_out.strip(),
            "message": f"Merged worktree branch '{branch}' into main ({sha_out.strip()}).",
        }

    async def remove(self, worktree_path: Path, branch: str | None = None) -> str:
        wt = worktree_path.resolve()
        if wt.exists():
            code, _, err = await _run_git(
                ["worktree", "remove", "--force", str(wt)], cwd=self.repo_root
            )
            if code != 0:
                raise RuntimeError(f"git worktree remove failed: {err.strip()}")
        await _run_git(["worktree", "prune"], cwd=self.repo_root)
        if branch:
            await _run_git(["branch", "-D", branch], cwd=self.repo_root)
        return f"Removed isolated worktree ({branch or wt.name})."
