"""
Rules loader — reads AGENTS.md, CLAUDE.md, .cursor/rules/*.md from the project
and returns their content to be appended to the system prompt.

Cursor-style precedence: project-level rules > user-level rules.
We keep it simple: concatenate all .md files under .cursor/rules/ plus any
top-level AGENTS.md / CLAUDE.md / README-agents.md.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


_TOP_LEVEL_CANDIDATES = ("AGENTS.md", "CLAUDE.md", "README-agents.md")
# Discovery order (first-win by relative path):
#   1. `rules/`        — project-owned, committed to git
#   2. `.cursor/rules` — Cursor-style compatibility
#   3. `.forge/rules`  — legacy runtime-cache location
_RULES_DIRS = ("rules", ".cursor/rules", ".forge/rules")
# Accept both Markdown (.md) and Cursor-style Markdown-with-frontmatter (.mdc).
_RULES_SUFFIXES = (".md", ".mdc")


@dataclass
class Rule:
    name:    str
    path:    str   # absolute path
    source:  str   # "AGENTS.md" | ".cursor/rules" | ".forge/rules"
    content: str
    enabled: bool = True

    def to_dict(self) -> dict:
        return {
            "name":    self.name,
            "path":    self.path,
            "source":  self.source,
            "content": self.content,
            "enabled": self.enabled,
        }


@dataclass
class RulesSet:
    rules: list[Rule] = field(default_factory=list)

    def active_text(self) -> str:
        active = [r for r in self.rules if r.enabled and r.content.strip()]
        if not active:
            return ""
        parts = ["## Project rules and conventions\n"]
        for r in active:
            parts.append(f"### {r.name}  (from {r.source})\n{r.content.strip()}\n")
        return "\n".join(parts)


def load_rules(project_root: Path) -> RulesSet:
    rules: list[Rule] = []

    for top in _TOP_LEVEL_CANDIDATES:
        p = project_root / top
        if p.is_file():
            try:
                rules.append(Rule(
                    name=top,
                    path=str(p),
                    source=top,
                    content=p.read_text(encoding="utf-8", errors="replace"),
                ))
            except Exception:
                pass

    for rules_dir in _RULES_DIRS:
        d = project_root / rules_dir
        if not d.is_dir():
            continue
        seen_paths: set[str] = set()
        for suffix in _RULES_SUFFIXES:
            for md in sorted(d.rglob(f"*{suffix}")):
                if not md.is_file():
                    continue
                key = str(md)
                if key in seen_paths:
                    continue
                seen_paths.add(key)
                try:
                    rules.append(Rule(
                        name=md.relative_to(project_root).as_posix(),
                        path=str(md),
                        source=rules_dir,
                        content=md.read_text(encoding="utf-8", errors="replace"),
                    ))
                except Exception:
                    pass

    return RulesSet(rules=rules)
