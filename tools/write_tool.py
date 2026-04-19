"""
WriteTool — create or fully overwrite a file.

Auto-permitted. Recorded in PatchStore for live diff display and revert.
Use for creating new files. For surgical edits use the edit tool instead.
"""

from __future__ import annotations

import hashlib
import time
from pathlib import Path

from tools.tool_registry import BaseTool, ToolCall, ToolInfo, ToolResult
from tools.edit_tool import Patch, get_patch_store
from agent.hooks import run_hook


class WriteTool:
    def info(self) -> ToolInfo:
        return ToolInfo(
            name="write",
            description=(
                "Create a new file or completely overwrite an existing file with the given content. "
                "Creates any missing parent directories automatically. "
                "For small targeted changes to existing files, prefer the edit tool. "
                "Every write is recorded so the user can revert it."
            ),
            parameters={
                "path": {
                    "type": "string",
                    "description": "Path to create/overwrite (relative to project root or absolute).",
                },
                "content": {
                    "type": "string",
                    "description": "Full file content to write.",
                },
                "session_id": {
                    "type": "string",
                    "description": "Session ID for patch tracking (injected automatically).",
                },
            },
            required=["path", "content"],
        )

    def __init__(self, project_root: Path) -> None:
        self.project_root = Path(project_root)

    def run(self, call: ToolCall) -> ToolResult:
        inp = call.parsed_input()
        raw_path   = inp.get("path", "").strip()
        content    = inp.get("content", "")
        session_id = inp.get("session_id", "unknown")

        if not raw_path:
            return ToolResult(content="No path provided.", is_error=True)

        path = self._resolve(raw_path)

        # Capture original for revert
        original = ""
        if path.exists() and path.is_file():
            try:
                original = path.read_text(encoding="utf-8")
            except Exception:
                pass

        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        except Exception as e:
            return ToolResult(content=f"Cannot write file: {e}", is_error=True)

        # Record patch
        patch_id = hashlib.sha1(
            f"{session_id}{path}{time.time()}".encode()
        ).hexdigest()[:12]
        get_patch_store().record(Patch(
            patch_id=patch_id,
            session_id=session_id,
            path=str(path),
            old_text=original,
            new_text=content,
        ))

        # Fire `afterFileEdit` hooks (non-blocking).
        try:
            run_hook(
                self.project_root,
                "afterFileEdit",
                {"path": str(path), "session_id": str(session_id)},
            )
        except Exception:
            pass

        action = "Overwrote" if original else "Created"
        try:
            display = path.relative_to(self.project_root)
        except ValueError:
            display = path

        return ToolResult(
            content=f"{action} {display} ({len(content.splitlines())} lines, patch {patch_id})",
            metadata={
                "patch_id": patch_id,
                "path":     str(path),
                "lines":    len(content.splitlines()),
                "action":   action.lower(),
            },
        )

    def _resolve(self, raw: str) -> Path:
        p = Path(raw)
        if p.is_absolute():
            return p
        return self.project_root / raw
