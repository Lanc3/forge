"""
Skills — reusable task-specific playbooks discovered from SKILL.md files.

Each skill is a directory containing a SKILL.md. The first paragraph (or
a YAML frontmatter `description:` key) is the short description shown to
the agent in every system prompt. When the agent decides it needs the full
playbook it calls the `skill_load` tool with the skill's name; we then
return the complete SKILL.md contents plus a listing of sibling files.

Discovery roots (searched in order, duplicates by name deduped):
  1. <project>/skills/                       (project-owned, committed to git)
  2. <project>/.forge/skills/                (legacy path; runtime cache — may be wiped)
  3. <project>/.cursor/skills/               (Cursor-style fallback)
  4. <home>/.cursor/skills-cursor/
  5. <home>/.codex/skills/codex-primary-runtime/
  6. Whatever the user adds via the API (forge_settings.json)
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable


HOME = Path.home()
_DEFAULT_ROOTS = (
    HOME / ".cursor" / "skills-cursor",
    HOME / ".codex"  / "skills" / "codex-primary-runtime",
)

_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)


@dataclass
class Skill:
    name:        str
    description: str
    path:        str    # absolute path to SKILL.md
    root_dir:    str    # directory that contains SKILL.md
    source:      str    # which root discovered it
    enabled:     bool = True

    def to_dict(self) -> dict:
        return {
            "name":        self.name,
            "description": self.description,
            "path":        self.path,
            "root_dir":    self.root_dir,
            "source":      self.source,
            "enabled":     self.enabled,
        }


@dataclass
class SkillsSet:
    skills: list[Skill] = field(default_factory=list)

    def get(self, name: str) -> Skill | None:
        for s in self.skills:
            if s.name == name:
                return s
        return None

    def enabled(self) -> list[Skill]:
        return [s for s in self.skills if s.enabled]

    def system_addendum(self) -> str:
        active = self.enabled()
        if not active:
            return ""
        lines = [
            "## Available skills",
            "",
            "When users ask you to perform tasks, check if any of the available "
            "skills below can help complete the task more effectively. Skills "
            "provide specialized capabilities and domain knowledge. To use a "
            "skill, call the `skill_load` tool with the skill name to read the "
            "full SKILL.md. Only use skills listed below.",
            "",
        ]
        for s in active:
            desc = s.description.strip().replace("\n", " ")
            if len(desc) > 280:
                desc = desc[:277] + "..."
            lines.append(f"- **{s.name}** — {desc}")
        return "\n".join(lines)


def _first_meaningful_paragraph(text: str) -> str:
    # Skip markdown heading lines
    paras: list[str] = []
    current: list[str] = []
    for line in text.splitlines():
        if line.strip().startswith("#"):
            if current:
                paras.append(" ".join(current).strip())
                current = []
            continue
        if line.strip() == "":
            if current:
                paras.append(" ".join(current).strip())
                current = []
        else:
            current.append(line.strip())
    if current:
        paras.append(" ".join(current).strip())
    for p in paras:
        if p:
            return p
    return ""


def _parse_skill_md(path: Path) -> tuple[str, str]:
    """Returns (name, description) from the SKILL.md file."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return path.parent.name, ""

    description = ""
    m = _FRONTMATTER_RE.match(text)
    if m:
        fm = m.group(1)
        for line in fm.splitlines():
            if ":" in line:
                k, _, v = line.partition(":")
                if k.strip().lower() == "description":
                    description = v.strip().strip('"').strip("'")
                    break
        text = text[m.end():]

    if not description:
        description = _first_meaningful_paragraph(text)

    return path.parent.name, description


def discover_skills(
    extra_roots: Iterable[Path] = (),
    project_root: Path | None = None,
    user_toggles: dict[str, bool] | None = None,
) -> SkillsSet:
    roots: list[Path] = []
    if project_root:
        # Root-level `skills/` is the canonical project location — it's
        # committed alongside the rest of the repo and survives any runtime
        # cleanup of `.forge/` (which is treated as a generated cache).
        roots.append(project_root / "skills")
        roots.append(project_root / ".forge"  / "skills")
        roots.append(project_root / ".cursor" / "skills")
    roots.extend(_DEFAULT_ROOTS)
    for r in extra_roots:
        roots.append(Path(r))

    user_toggles = user_toggles or {}
    seen: dict[str, Skill] = {}

    for root in roots:
        if not root.is_dir():
            continue
        # Look for */SKILL.md one level deep and two levels deep
        for md in root.glob("*/SKILL.md"):
            _register(md, str(root), seen, user_toggles)
        for md in root.glob("*/*/SKILL.md"):
            _register(md, str(root), seen, user_toggles)

    return SkillsSet(skills=list(seen.values()))


def _register(
    md: Path,
    source: str,
    seen: dict[str, Skill],
    toggles: dict[str, bool],
) -> None:
    name, desc = _parse_skill_md(md)
    if not name or name in seen:
        return
    seen[name] = Skill(
        name=name,
        description=desc,
        path=str(md),
        root_dir=str(md.parent),
        source=source,
        enabled=toggles.get(name, True),
    )


def load_skill_body(skill: Skill) -> str:
    """Return the full skill content — SKILL.md plus an index of sibling files."""
    try:
        skill_md = Path(skill.path).read_text(encoding="utf-8", errors="replace")
    except Exception as e:
        return f"[skill read failed: {e}]"

    sibling_lines: list[str] = []
    root = Path(skill.root_dir)
    for p in sorted(root.rglob("*")):
        if p.is_file() and p.name != "SKILL.md":
            try:
                rel = p.relative_to(root).as_posix()
                sibling_lines.append(f"- {rel}")
            except ValueError:
                continue
    siblings = "\n".join(sibling_lines) if sibling_lines else "(no sibling files)"
    return (
        f"# Skill: {skill.name}\n"
        f"Root: {skill.root_dir}\n\n"
        f"{skill_md}\n\n"
        f"## Files bundled with this skill\n{siblings}\n"
    )
