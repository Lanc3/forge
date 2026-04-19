"""
MemoryTools — agent-facing tools for reading/writing MemPalace facts.

The agent is instructed (via tool descriptions) to use memory_write when
it learns a durable codebase fact, and memory_read when it wants to look
one up. All stored facts are also auto-injected into the system prompt
by PromptAssembler on every turn, so memory_read is mostly a safety net.
"""

from __future__ import annotations

from pathlib import Path

from tools.tool_registry import BaseTool, ToolCall, ToolInfo, ToolResult
from memory.memory_store import get_memory_store


CATEGORY_EXAMPLES = (
    "file_location, convention, glossary, entrypoint, api_surface, "
    "data_model, test_runner, build_command, general"
)


class MemoryWriteTool:
    def info(self) -> ToolInfo:
        return ToolInfo(
            name="memory_write",
            description=(
                "Store a durable fact about the codebase that should be remembered across sessions. "
                "Use this when you learn something structural that would help future work — "
                "file locations, conventions, glossary terms, the test command, and similar. "
                "Do NOT store ephemeral conversation state, user preferences, or your own plans. "
                f"Suggested categories: {CATEGORY_EXAMPLES}. "
                "Writing the same key again overwrites the previous value. "
                "Keep values under 400 characters and high-signal."
            ),
            parameters={
                "key": {
                    "type": "string",
                    "description": "Natural identifier for the fact, e.g. 'AuthService' or 'test_command'.",
                },
                "value": {
                    "type": "string",
                    "description": "The fact itself, as a short description.",
                },
                "category": {
                    "type": "string",
                    "description": f"One of: {CATEGORY_EXAMPLES}. Defaults to 'general'.",
                },
            },
            required=["key", "value"],
        )

    def __init__(self, project_root: Path) -> None:
        self.project_root = Path(project_root)

    def run(self, call: ToolCall) -> ToolResult:
        inp      = call.parsed_input()
        key      = inp.get("key", "").strip()
        value    = inp.get("value", "").strip()
        category = inp.get("category", "general").strip() or "general"

        if not key or not value:
            return ToolResult(
                content="Both 'key' and 'value' are required.",
                is_error=True,
            )

        try:
            store = get_memory_store(self.project_root)
            fact  = store.upsert(key=key, value=value, category=category)
        except Exception as e:
            return ToolResult(content=f"Memory write failed: {e}", is_error=True)

        return ToolResult(
            content=f"Stored fact: {fact.key} [{fact.category}]",
            metadata={"key": fact.key, "category": fact.category},
        )


class MemoryReadTool:
    def info(self) -> ToolInfo:
        return ToolInfo(
            name="memory_read",
            description=(
                "Look up a stored codebase fact by key, or search facts by substring. "
                "All stored facts are also auto-injected into your system prompt at the start of "
                "each turn, so you rarely need this tool — use it only if you suspect a relevant "
                "fact exists but wasn't shown to you."
            ),
            parameters={
                "key": {
                    "type": "string",
                    "description": "Exact key to look up. If omitted, uses 'search' substring mode.",
                },
                "search": {
                    "type": "string",
                    "description": "Substring to search for in keys and values. Used when 'key' is not provided.",
                },
            },
            required=[],
        )

    def __init__(self, project_root: Path) -> None:
        self.project_root = Path(project_root)

    def run(self, call: ToolCall) -> ToolResult:
        inp    = call.parsed_input()
        key    = inp.get("key", "").strip()
        search = inp.get("search", "").strip()

        store = get_memory_store(self.project_root)

        if key:
            fact = store.get(key)
            if fact is None:
                return ToolResult(content=f"No fact stored under key '{key}'.")
            return ToolResult(
                content=f"{fact.key} [{fact.category}]: {fact.value}",
                metadata={"key": fact.key, "category": fact.category},
            )

        if search:
            facts = store.search(search)
            if not facts:
                return ToolResult(content=f"No facts matching '{search}'.")
            lines = [f"{f.key} [{f.category}]: {f.value}" for f in facts[:20]]
            return ToolResult(
                content="\n".join(lines),
                metadata={"count": len(facts)},
            )

        # Fallback: return all facts
        facts = store.all_facts()
        if not facts:
            return ToolResult(content="No facts stored yet.")
        lines = [f"{f.key} [{f.category}]: {f.value}" for f in facts[:30]]
        if len(facts) > 30:
            lines.append(f"... [{len(facts) - 30} more facts stored]")
        return ToolResult(content="\n".join(lines), metadata={"count": len(facts)})
