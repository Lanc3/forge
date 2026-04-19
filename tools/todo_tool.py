"""
TodoWriteTool — agent-facing TODO list that streams live into the UI.

The list is stored on the Session. Whenever the agent calls this tool we
replace the whole list (agent owns the state). The UI subscribes to a
dedicated event type (`todos`) so the list re-renders without being buried
in chat history.
"""

from __future__ import annotations

import uuid
from typing import Callable

from tools.tool_registry import BaseTool, ToolCall, ToolInfo, ToolResult


VALID_STATUSES = {"pending", "in_progress", "completed", "cancelled"}


class TodoWriteTool:
    def info(self) -> ToolInfo:
        return ToolInfo(
            name="todo_write",
            description=(
                "Manage a structured task list for the current session. Use for "
                "multi-step tasks (3+ steps) so the user can see progress in the "
                "Todos panel. Pass the FULL list every time — this replaces state. "
                "Statuses: pending, in_progress (only one at a time), completed, "
                "cancelled. Each item needs a unique id and a short content string."
            ),
            parameters={
                "todos": {
                    "type": "array",
                    "description": (
                        "The complete new todo list. Each item: "
                        "{id, content, status}."
                    ),
                    "items": {
                        "type": "object",
                        "properties": {
                            "id":      {"type": "string"},
                            "content": {"type": "string"},
                            "status":  {"type": "string",
                                        "enum": list(VALID_STATUSES)},
                        },
                        "required": ["id", "content", "status"],
                    },
                },
                "merge": {
                    "type": "boolean",
                    "description": (
                        "If true, merge todos by id instead of replacing. "
                        "Only updates matching ids. Default false."
                    ),
                },
            },
            required=["todos"],
        )

    def __init__(self, session_id: str, on_change: Callable[[list[dict]], None]) -> None:
        self.session_id = session_id
        self._on_change = on_change

    def run(self, call: ToolCall) -> ToolResult:
        inp   = call.parsed_input()
        items = inp.get("todos", [])
        merge = bool(inp.get("merge", False))

        if not isinstance(items, list):
            return ToolResult(content="'todos' must be an array.", is_error=True)

        cleaned: list[dict] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            tid     = str(item.get("id") or uuid.uuid4())
            content = str(item.get("content", "")).strip()
            status  = str(item.get("status", "pending")).strip().lower()
            if status not in VALID_STATUSES:
                status = "pending"
            if not content:
                continue
            cleaned.append({"id": tid, "content": content, "status": status})

        try:
            self._on_change({"items": cleaned, "merge": merge})
        except Exception as e:
            return ToolResult(content=f"Todo update failed: {e}", is_error=True)

        summary = ", ".join(f"{t['status']}:{t['content'][:40]}" for t in cleaned) or "(empty)"
        return ToolResult(
            content=f"Todos updated ({len(cleaned)} items): {summary}",
            metadata={"count": len(cleaned)},
        )
