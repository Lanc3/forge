"""
ViewTool — read file contents with optional line range.

Read-only, always permitted. Output capped to protect context budget.
"""

from __future__ import annotations

from pathlib import Path

from tools.tool_registry import BaseTool, ToolCall, ToolInfo, ToolResult

MAX_CHARS = 32_000


class ViewTool:
    def info(self) -> ToolInfo:
        return ToolInfo(
            name="view",
            description=(
                "Read the contents of a file. Optionally specify start_line and end_line "
                "to read a specific range (1-indexed, inclusive). "
                "For large files always read a range rather than the whole file. "
                "Output is capped at 32 000 characters."
            ),
            parameters={
                "path": {
                    "type": "string",
                    "description": "Path to the file, relative to project root or absolute.",
                },
                "start_line": {
                    "type": "integer",
                    "description": "First line to return (1-indexed). Omit for start of file.",
                },
                "end_line": {
                    "type": "integer",
                    "description": "Last line to return (inclusive). Omit for end of file.",
                },
            },
            required=["path"],
        )

    def __init__(self, project_root: Path) -> None:
        self.project_root = Path(project_root)

    def run(self, call: ToolCall) -> ToolResult:
        inp = call.parsed_input()
        raw_path = inp.get("path", "").strip()
        if not raw_path:
            return ToolResult(content="No path provided.", is_error=True)

        path = self._resolve(raw_path)
        if not path:
            return ToolResult(content=f"Path not found: {raw_path}", is_error=True)

        if path.is_dir():
            return self._list_dir(path)

        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except Exception as e:
            return ToolResult(content=f"Cannot read file: {e}", is_error=True)

        lines = text.splitlines(keepends=True)
        start = int(inp.get("start_line", 1)) - 1   # 0-indexed
        end   = int(inp.get("end_line", len(lines)))  # inclusive

        start = max(0, start)
        end   = min(len(lines), end)
        selected = lines[start:end]

        # Number the lines
        numbered = "".join(
            f"{start + i + 1:4d}\t{line}"
            for i, line in enumerate(selected)
        )

        if len(numbered) > MAX_CHARS:
            numbered = numbered[:MAX_CHARS] + f"\n... [truncated at {MAX_CHARS} chars, {len(lines)} total lines]"

        return ToolResult(
            content=numbered or "(empty file)",
            metadata={"path": str(path), "total_lines": len(lines)},
        )

    def _resolve(self, raw: str) -> Path | None:
        p = Path(raw)
        if p.is_absolute() and p.exists():
            return p
        rel = self.project_root / raw
        if rel.exists():
            return rel
        return None

    def _list_dir(self, path: Path) -> ToolResult:
        try:
            entries = sorted(path.iterdir(), key=lambda p: (p.is_file(), p.name))
            lines = []
            for e in entries[:200]:
                prefix = "  " if e.is_file() else "/ "
                lines.append(f"{prefix}{e.name}")
            content = f"{path}/\n" + "\n".join(lines)
            if len(entries) > 200:
                content += f"\n... [{len(entries) - 200} more entries]"
            return ToolResult(content=content, metadata={"path": str(path), "is_dir": True})
        except Exception as e:
            return ToolResult(content=f"Cannot list directory: {e}", is_error=True)
