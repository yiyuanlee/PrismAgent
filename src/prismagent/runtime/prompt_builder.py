from __future__ import annotations

import subprocess
from pathlib import Path

from prismagent.skills.loader import discover_instructions, discover_skills


def build_static_system_prompt(workspace_root: Path) -> str:
    """
    Build a Prompt-Cache-friendly static system prompt.
    Dynamic per-turn facts (git diff, timestamps, mode switches) are injected separately
    into user turns so this prefix remains byte-identical across the entire session.
    """
    parts: list[str] = [
        "You are PRISM_AGENT, an autonomous software engineering and deep research agent.",
        (
            "OPERATING PRINCIPLES:\n"
            "1. Inspect before editing: always read_file or grep_search before modifying code.\n"
            "2. Prefer surgical edit_file replacements over overwriting entire files.\n"
            "3. Batch independent read-only calls (read_file, glob_files, grep_search) in parallel.\n"
            "4. Verify your changes by running tests or linters via run_command when appropriate.\n"
            "5. For multi-step tasks (3+ steps), maintain progress with update_plan.\n"
            "6. Delegate broad read-only codebase exploration to invoke_subagent to protect context.\n"
            "7. Keep responses concise, factual, and cite exact file paths and test outcomes."
        ),
        f"WORKSPACE ROOT: {workspace_root.resolve()}",
    ]

    instructions = discover_instructions(workspace_root)
    if instructions:
        parts.append(instructions)

    skills = discover_skills(workspace_root)
    if skills:
        skill_lines = [
            f"- {s.name} ({s.path}): {s.description}" for s in skills
        ]
        parts.append(
            "AVAILABLE SKILLS (read the SKILL.md via read_file when relevant):\n"
            + "\n".join(skill_lines)
        )

    return "\n\n".join(parts)


def get_workspace_snapshot_note(workspace_root: Path, mode: str, approval_mode: str) -> str:
    """Lightweight per-turn environment header appended outside the cached system prefix."""
    branch = "n/a"
    dirty_count = 0
    if (workspace_root / ".git").exists():
        try:
            b = subprocess.run(
                ["git", "rev-parse", "--abbrev-ref", "HEAD"],
                cwd=workspace_root,
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            if b.returncode == 0:
                branch = b.stdout.strip()
            s = subprocess.run(
                ["git", "status", "--porcelain"],
                cwd=workspace_root,
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            if s.returncode == 0:
                dirty_count = len([ln for ln in s.stdout.splitlines() if ln.strip()])
        except (OSError, subprocess.SubprocessError):
            branch = "n/a"

    return (
        f"<runtime_context mode=\"{mode}\" approval=\"{approval_mode}\" "
        f"git_branch=\"{branch}\" dirty_files=\"{dirty_count}\" />"
    )
