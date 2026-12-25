from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

INSTRUCTION_FILES = ("PRISM.md", "AGENTS.md", "CLAUDE.md")
FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)


@dataclass
class SkillSummary:
    name: str
    description: str
    path: Path


def discover_instructions(workspace_root: Path) -> str:
    """Load project-level agent instructions (PRISM.md / AGENTS.md / CLAUDE.md)."""
    sections: list[str] = []
    root = workspace_root.resolve()
    for fname in INSTRUCTION_FILES:
        p = root / fname
        if p.exists() and p.is_file():
            content = p.read_text(encoding="utf-8", errors="replace").strip()
            if content:
                sections.append(f"### Project Instructions ({fname})\n{content[:6000]}")
    return "\n\n".join(sections)


def _parse_skill_frontmatter(skill_md: Path) -> SkillSummary | None:
    text = skill_md.read_text(encoding="utf-8", errors="replace")
    m = FRONTMATTER_RE.match(text)
    name = skill_md.parent.name
    description = ""
    if m:
        for line in m.group(1).splitlines():
            if ":" not in line:
                continue
            k, v = line.split(":", 1)
            key = k.strip().lower()
            val = v.strip().strip('"').strip("'")
            if key == "name" and val:
                name = val
            elif key == "description" and val:
                description = val
    if not description:
        # Fallback to first non-empty body line
        for line in text.splitlines():
            s = line.strip().lstrip("#").strip()
            if s and not s.startswith("---"):
                description = s[:160]
                break
    return SkillSummary(name=name, description=description or "Custom skill", path=skill_md)


def discover_skills(workspace_root: Path) -> list[SkillSummary]:
    """
    Discover SKILL.md files from global (~/.prism/skills) and workspace (.prism/skills).
    Only metadata (name + description + path) is injected initially for progressive disclosure.
    """
    candidates = [
        Path.home() / ".prism" / "skills",
        workspace_root.resolve() / ".prism" / "skills",
    ]
    seen: dict[str, SkillSummary] = {}
    for base in candidates:
        if not base.exists() or not base.is_dir():
            continue
        for skill_md in sorted(base.glob("*/SKILL.md")):
            summary = _parse_skill_frontmatter(skill_md)
            if summary:
                seen[summary.name] = summary
    return list(seen.values())


def save_workspace_skill(
    workspace_root: Path,
    name: str,
    description: str,
    body: str,
) -> SkillSummary:
    """Create or update a workspace skill under <workspace_root>/.prism/skills/<slug>/SKILL.md."""
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", name.strip().lower()).strip("-") or "custom-skill"
    skill_dir = (workspace_root.resolve() / ".prism" / "skills" / slug).resolve()
    if not skill_dir.is_relative_to(workspace_root.resolve()):
        raise PermissionError("Invalid skill path.")
    skill_dir.mkdir(parents=True, exist_ok=True)
    skill_md = skill_dir / "SKILL.md"
    clean_desc = description.strip().replace("\n", " ") or f"Custom skill: {slug}"
    clean_body = body.strip()
    content = f"---\nname: {slug}\ndescription: {clean_desc}\n---\n\n{clean_body}\n"
    skill_md.write_text(content, encoding="utf-8")
    return SkillSummary(name=slug, description=clean_desc, path=skill_md)


def delete_workspace_skill(workspace_root: Path, name: str) -> bool:
    """Delete a skill stored inside <workspace_root>/.prism/skills/."""
    import shutil

    skills_root = (workspace_root.resolve() / ".prism" / "skills").resolve()
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", name.strip().lower()).strip("-")
    target = (skills_root / slug).resolve()
    if not target.is_relative_to(skills_root) or not target.exists():
        return False
    shutil.rmtree(target)
    return True
