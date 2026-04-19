"""
EditTool — surgical string-replace file editing with patch store.

Auto-permitted (no bash approval needed). Every edit is recorded in
the PatchStore so the UI can show a live diff and offer one-click revert.
Pattern: opencode's edit.go / patch.go ported to Python.
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from tools.tool_registry import BaseTool, ToolCall, ToolInfo, ToolResult
from agent.hooks import run_hook


# ---------------------------------------------------------------------------
# Patch store — in-memory log of every edit (persisted to SQLite in Phase 2)
# ---------------------------------------------------------------------------

@dataclass
class Patch:
    patch_id:   str
    session_id: str
    path:       str
    old_text:   str
    new_text:   str
    created_at: float = field(default_factory=time.time)


class PatchStore:
    """In-memory patch log. Phase 2 will persist this to SQLite."""

    def __init__(self) -> None:
        self._patches: list[Patch] = []

    def record(self, patch: Patch) -> None:
        self._patches.append(patch)

    def for_session(self, session_id: str) -> list[Patch]:
        return [p for p in self._patches if p.session_id == session_id]

    def revert(self, patch_id: str) -> Optional[Patch]:
        for p in reversed(self._patches):
            if p.patch_id == patch_id:
                return p
        return None


# Module-level store (shared across all EditTool instances in a process)
_patch_store = PatchStore()


def get_patch_store() -> PatchStore:
    return _patch_store


# ---------------------------------------------------------------------------
# EditTool
# ---------------------------------------------------------------------------

class EditTool:
    def info(self) -> ToolInfo:
        return ToolInfo(
            name="edit",
            description=(
                "Edit a file by replacing an exact string with a new string. "
                "old_str must match the file content exactly (including whitespace and indentation). "
                "If old_str appears more than once, the edit is rejected — make old_str more specific. "
                "Every edit is recorded so the user can revert it. "
                "For creating new files use the write tool instead."
            ),
            parameters={
                "path": {
                    "type": "string",
                    "description": "Path to the file to edit (relative to project root or absolute).",
                },
                "old_str": {
                    "type": "string",
                    "description": "Exact string to replace. Must appear exactly once in the file.",
                },
                "new_str": {
                    "type": "string",
                    "description": "String to replace old_str with. May be empty to delete old_str.",
                },
                "session_id": {
                    "type": "string",
                    "description": "Session ID for patch tracking (injected automatically).",
                },
            },
            required=["path", "old_str", "new_str"],
        )

    def __init__(self, project_root: Path) -> None:
        self.project_root = Path(project_root)

    def run(self, call: ToolCall) -> ToolResult:
        inp = call.parsed_input()
        raw_path   = inp.get("path", "").strip()
        old_str    = inp.get("old_str", "")
        new_str    = inp.get("new_str", "")
        session_id = inp.get("session_id", "unknown")

        if not raw_path:
            return ToolResult(content="No path provided.", is_error=True)

        path = self._resolve(raw_path)
        if path is None:
            return ToolResult(content=f"File not found: {raw_path}", is_error=True)

        if not path.is_file():
            return ToolResult(content=f"Not a file: {raw_path}", is_error=True)

        try:
            original = path.read_text(encoding="utf-8")
        except Exception as e:
            return ToolResult(content=f"Cannot read file: {e}", is_error=True)

        count = original.count(old_str)
        if count == 0:
            return ToolResult(
                content=(
                    f"old_str not found in {raw_path}.\n"
                    "Check indentation and whitespace — the match must be exact."
                ),
                is_error=True,
            )
        if count > 1:
            return ToolResult(
                content=(
                    f"old_str appears {count} times in {raw_path}. "
                    "Make old_str more specific so it matches exactly once."
                ),
                is_error=True,
            )

        new_content = original.replace(old_str, new_str, 1)

        try:
            path.write_text(new_content, encoding="utf-8")
        except Exception as e:
            return ToolResult(content=f"Cannot write file: {e}", is_error=True)

        # Record patch for revert
        patch_id = hashlib.sha1(
            f"{session_id}{path}{time.time()}".encode()
        ).hexdigest()[:12]
        _patch_store.record(Patch(
            patch_id=patch_id,
            session_id=session_id,
            path=str(path),
            old_text=old_str,
            new_text=new_str,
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

        return ToolResult(
            content=f"Edited {path.relative_to(self.project_root)} (patch {patch_id})",
            metadata={
                "patch_id": patch_id,
                "path":     str(path),
                "old_str":  old_str[:200],
                "new_str":  new_str[:200],
            },
        )

    def _resolve(self, raw: str) -> Path | None:
        p = Path(raw)
        if p.is_absolute() and p.exists():
            return p
        rel = self.project_root / raw
        if rel.exists():
            return rel
        return None
