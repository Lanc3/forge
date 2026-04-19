"""
Agents loader — discovers named sub-agent personas from `.forge/agents/` or
`.cursor/agents/` and exposes them as a catalog.

Each agent is a single `*.md` file with YAML frontmatter:

    ---
    name: game-designer
    description: "..."
    tools: Read, Glob, Grep
    model: sonnet
    skills: [design-review, balance-check]
    ---
    <system prompt body>

These named agents are surfaced to the main agent so it can reason about
which persona to delegate to when spawning sub-agents via `sub_agent`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path


# Discovery order (first-win by agent name):
#   1. `agents/`         — project-owned, committed to git
#   2. `.cursor/agents`  — Cursor-style compatibility
#   3. `.forge/agents`   — legacy runtime-cache location
_AGENTS_DIRS = ("agents", ".cursor/agents", ".forge/agents")
_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)


@dataclass
class Agent:
    name:        str
    description: str
    path:        str
    source:      str
    body:        str
    meta:        dict = field(default_factory=dict)
    enabled:     bool = True

    def to_dict(self) -> dict:
        return {
            "name":        self.name,
            "description": self.description,
            "path":        self.path,
            "source":      self.source,
            "meta":        self.meta,
            "enabled":     self.enabled,
        }


@dataclass
class AgentsSet:
    agents: list[Agent] = field(default_factory=list)

    def get(self, name: str) -> Agent | None:
        for a in self.agents:
            if a.name == name:
                return a
        return None

    def enabled_list(self) -> list[Agent]:
        return [a for a in self.agents if a.enabled]

    def system_addendum(self) -> str:
        active = self.enabled_list()
        if not active:
            return ""
        lines = [
            "## Available sub-agent personas",
            "",
            "When you delegate a task via the `sub_agent` tool you may adopt "
            "one of the personas below by prepending its system prompt to the "
            "child's task. Each persona is tuned for a specific discipline.",
            "",
        ]
        for a in active:
            desc = a.description.strip().replace("\n", " ")
            if len(desc) > 240:
                desc = desc[:237] + "..."
            lines.append(f"- **{a.name}** — {desc}")
        return "\n".join(lines)


def _parse_frontmatter(text: str) -> tuple[dict, str]:
    m = _FRONTMATTER_RE.match(text)
    if not m:
        return {}, text
    fm_raw = m.group(1)
    meta: dict = {}
    for line in fm_raw.splitlines():
        if ":" not in line:
            continue
        k, _, v = line.partition(":")
        meta[k.strip().lower()] = v.strip().strip('"').strip("'")
    return meta, text[m.end():]


def _parse_agent_file(path: Path, source: str) -> Agent | None:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return None

    meta, body = _parse_frontmatter(text)
    name = meta.get("name") or path.stem
    description = meta.get("description", "")
    if not description:
        # Fallback: first non-empty, non-heading paragraph of the body.
        for para in re.split(r"\n\s*\n", body):
            p = para.strip()
            if p and not p.startswith("#"):
                description = p.replace("\n", " ")
                break

    return Agent(
        name=name,
        description=description,
        path=str(path),
        source=source,
        body=body.strip(),
        meta=meta,
    )


def discover_agents(
    project_root: Path,
    toggles: dict[str, bool] | None = None,
) -> AgentsSet:
    toggles = toggles or {}
    seen: dict[str, Agent] = {}

    for rel in _AGENTS_DIRS:
        d = project_root / rel
        if not d.is_dir():
            continue
        for md in sorted(d.glob("*.md")):
            if md.name.upper() == "README.MD":
                continue
            agent = _parse_agent_file(md, rel)
            if not agent or not agent.name:
                continue
            if agent.name in seen:
                continue
            agent.enabled = toggles.get(agent.name, True)
            seen[agent.name] = agent

    return AgentsSet(agents=list(seen.values()))
