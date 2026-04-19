"""
ToolRegistry — central tool registration and dispatch.

Pattern: opencode's BaseTool interface ported to Python.
Every tool implements: info() → ToolInfo, run(call) → ToolResult
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol, runtime_checkable


# ---------------------------------------------------------------------------
# Core types
# ---------------------------------------------------------------------------

@dataclass
class ToolInfo:
    name:        str
    description: str
    parameters:  dict[str, Any]
    required:    list[str] = field(default_factory=list)

    def to_llm_dict(self) -> dict:
        return {
            "name":        self.name,
            "description": self.description,
            "parameters": {
                "type":       "object",
                "properties": self.parameters,
                "required":   self.required,
            },
        }


@dataclass
class ToolCall:
    id:    str
    name:  str
    input: dict[str, Any] | str

    def parsed_input(self) -> dict[str, Any]:
        if isinstance(self.input, str):
            try:
                return json.loads(self.input)
            except json.JSONDecodeError:
                return {"raw": self.input}
        return self.input


@dataclass
class ToolResult:
    content:  str
    is_error: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class BaseTool(Protocol):
    def info(self) -> ToolInfo: ...
    def run(self, call: ToolCall) -> ToolResult: ...


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, BaseTool] = {}
        # Optional project root -- when set, ``run()`` can redirect a
        # "tool not found" for a name that matches a known skill into a
        # proper ``skill_load`` call. This is a resilience hatch for Q4
        # models that see ``/brainstorm`` in chat and hallucinate a
        # matching tool instead of calling ``skill_load`` as instructed.
        self._project_root = None  # type: Any

    def register(self, tool: BaseTool) -> None:
        self._tools[tool.info().name] = tool

    def unregister(self, name: str) -> None:
        self._tools.pop(name, None)

    def get(self, name: str) -> BaseTool | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return list(self._tools.keys())

    def all_infos(self) -> list[dict]:
        return [t.info().to_llm_dict() for t in self._tools.values()]

    def infos_filtered(self, allowed: list[str] | None) -> list[dict]:
        if not allowed:
            return self.all_infos()
        return [
            t.info().to_llm_dict()
            for name, t in self._tools.items()
            if name in allowed
        ]

    def run(self, call: ToolCall) -> ToolResult:
        tool = self._tools.get(call.name)
        if tool is None:
            # Fallback: maybe the model hallucinated a tool named after a
            # skill (e.g. user typed ``/brainstorm``, model emitted
            # ``{name: "brainstorm"}``). Redirect transparently to
            # ``skill_load`` if the name matches a discoverable skill.
            redirected = self._maybe_redirect_skill_call(call)
            if redirected is not None:
                return redirected
            return ToolResult(
                content=(
                    f"Tool not found: {call.name}. "
                    f"Available tools: {list(self._tools.keys())}"
                ),
                is_error=True,
            )
        try:
            return tool.run(call)
        except Exception as e:
            return ToolResult(
                content=f"Tool '{call.name}' raised an exception: {e}",
                is_error=True,
            )

    # ------------------------------------------------------------------
    # Skill-name redirect helper
    # ------------------------------------------------------------------

    # Common decorations a model might paste around a skill name when
    # echoing a user slash-command: ``/brainstorm``, ``skill:brainstorm``,
    # ``run_brainstorm``, ``brainstorm_skill``. Strip these before lookup.
    _SKILL_PREFIXES = ("/", "skill:", "skill_", "run_", "load_", "use_")
    _SKILL_SUFFIXES = ("_skill",)

    @staticmethod
    def _candidate_skill_names(raw: str) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        def _add(n: str) -> None:
            n = n.strip()
            if n and n not in seen:
                seen.add(n)
                out.append(n)
        _add(raw)
        lower = raw.strip().lower()
        _add(lower)
        stripped = lower
        # Peel any number of known prefixes/suffixes.
        changed = True
        while changed:
            changed = False
            for p in ToolRegistry._SKILL_PREFIXES:
                if stripped.startswith(p) and len(stripped) > len(p):
                    stripped = stripped[len(p):]
                    changed = True
            for s in ToolRegistry._SKILL_SUFFIXES:
                if stripped.endswith(s) and len(stripped) > len(s):
                    stripped = stripped[: -len(s)]
                    changed = True
        _add(stripped)
        # Also try swapping ``_`` and ``-`` which models routinely confuse.
        _add(stripped.replace("_", "-"))
        _add(stripped.replace("-", "_"))
        return out

    def _maybe_redirect_skill_call(self, call: ToolCall) -> ToolResult | None:
        """If ``call.name`` matches a known skill, rewrite into a
        ``skill_load`` invocation and return its result. Returns ``None``
        when no redirect is possible (caller then emits the usual
        "tool not found" error)."""
        skill_tool = self._tools.get("skill_load")
        if skill_tool is None or self._project_root is None:
            return None
        try:
            from api.settings_store import load_settings
            from agent.skills import discover_skills
            from pathlib import Path as _Path
        except Exception:
            return None
        try:
            settings = load_settings(self._project_root)
            skills = discover_skills(
                project_root=_Path(self._project_root),
                extra_roots=[_Path(p) for p in settings.extra_skill_roots],
                user_toggles=settings.skill_toggles,
            )
        except Exception:
            return None
        skill = None
        for cand in self._candidate_skill_names(call.name):
            skill = skills.get(cand)
            if skill is not None:
                break
        if skill is None:
            return None

        redirected_call = ToolCall(
            id=call.id,
            name="skill_load",
            input={"name": skill.name},
        )
        try:
            result = skill_tool.run(redirected_call)
        except Exception as e:
            return ToolResult(
                content=(
                    f"Redirected '{call.name}' to skill_load(name='{skill.name}') "
                    f"but that raised: {e}"
                ),
                is_error=True,
            )
        # Prepend a short note so the model learns the correct shape for
        # next time without derailing the skill body it actually asked for.
        note = (
            f"[note] You called a tool named '{call.name}'. That isn't a "
            f"registered tool, but it matches the skill '{skill.name}', so "
            f"I redirected the call to `skill_load(name=\"{skill.name}\")`. "
            f"Next time, call `skill_load` directly with the skill name.\n\n"
        )
        merged = ToolResult(
            content=note + (result.content or ""),
            is_error=result.is_error,
            metadata={**result.metadata, "redirected_from": call.name},
        )
        return merged

    @classmethod
    def with_default_tools(
        cls,
        project_root,
        llm_bridge=None,
        session_id: str = "",
        on_bash_line: Callable | None = None,
        on_todos_change: Callable | None = None,
        on_sub_agent_event: Callable | None = None,
        on_ask_question: Callable | None = None,
    ) -> "ToolRegistry":
        """
        Build a registry with all standard coding tools pre-registered.
        Extra hooks:
          - on_bash_line: callback fired per stdout/stderr line from bash
          - on_todos_change: callback fired when todo_write is invoked
          - on_sub_agent_event: callback (event_type_str, data) forwarding
            whitelisted child AgentLoop events into the parent's stream
          - on_ask_question: callback (questions_list) -> answers_dict
            that the ask_question tool uses to drive the interactive UI
        """
        from tools.bash_tool import BashTool
        from tools.view_tool import ViewTool
        from tools.edit_tool import EditTool
        from tools.write_tool import WriteTool
        from tools.glob_grep_tool import GlobTool, GrepTool
        from tools.skill_tool import SkillLoadTool
        from tools.todo_tool import TodoWriteTool
        from tools.ask_question_tool import AskQuestionTool
        from memory.memory_tools import MemoryWriteTool, MemoryReadTool

        r = cls()
        r._project_root = project_root
        r.register(BashTool(project_root, on_line=on_bash_line))
        r.register(ViewTool(project_root))
        r.register(EditTool(project_root))
        r.register(WriteTool(project_root))
        r.register(GlobTool(project_root))
        r.register(GrepTool(project_root))
        r.register(MemoryWriteTool(project_root))
        r.register(MemoryReadTool(project_root))
        r.register(SkillLoadTool(project_root))
        r.register(AskQuestionTool(on_ask_question=on_ask_question))

        if on_todos_change is not None:
            r.register(TodoWriteTool(session_id=session_id, on_change=on_todos_change))

        if llm_bridge is not None and session_id:
            from tools.sub_agent_tool import SubAgentTool
            r.register(SubAgentTool(
                project_root, llm_bridge, session_id,
                on_child_event=on_sub_agent_event,
            ))

        return r
