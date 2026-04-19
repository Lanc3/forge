"""
SkillLoadTool — returns the full body of a named skill (SKILL.md + file index).

The skill's name + 1-line description is auto-injected into the system prompt
by PromptAssembler; the agent calls this tool only when it needs the details.
"""

from __future__ import annotations

from pathlib import Path

from api.settings_store import load_settings
from tools.tool_registry import BaseTool, ToolCall, ToolInfo, ToolResult
from agent.skills import discover_skills, load_skill_body


class SkillLoadTool:
    def info(self) -> ToolInfo:
        return ToolInfo(
            name="skill_load",
            description=(
                "Read the full body of a named skill (SKILL.md plus a listing "
                "of bundled files). Call this when you've decided to follow a "
                "skill from the 'Available skills' list in your system prompt."
            ),
            parameters={
                "name": {
                    "type": "string",
                    "description": "Exact skill name as shown in the skills list.",
                },
            },
            required=["name"],
        )

    def __init__(self, project_root: Path) -> None:
        self.project_root = Path(project_root)

    def run(self, call: ToolCall) -> ToolResult:
        name = call.parsed_input().get("name", "").strip()
        if not name:
            return ToolResult(content="No skill name provided.", is_error=True)

        # Match PromptAssembler and /api/skills: same roots + toggles every time
        # so listed skills are always loadable (extra_skill_roots is common for
        # shared packs living outside the repo).
        settings = load_settings(self.project_root)
        skills = discover_skills(
            project_root=self.project_root,
            extra_roots=[Path(p) for p in settings.extra_skill_roots],
            user_toggles=settings.skill_toggles,
        )
        skill = skills.get(name)
        if skill is None:
            available = ", ".join(s.name for s in skills.skills) or "(none)"
            return ToolResult(
                content=f"Skill '{name}' not found. Available: {available}",
                is_error=True,
            )
        body = load_skill_body(skill)
        return ToolResult(
            content=body,
            metadata={"skill": name, "path": skill.path},
        )
