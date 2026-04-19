"""
GlobTool + GrepTool — file search utilities.

Both are read-only, always permitted, never blocked by permission gate.
Ported from opencode's glob.go and grep.go.
"""

from __future__ import annotations

import fnmatch
import os
import re
from pathlib import Path

from tools.tool_registry import BaseTool, ToolCall, ToolInfo, ToolResult

MAX_RESULTS = 200
MAX_GREP_LINES = 500

# Directories to always skip
_SKIP_DIRS = {
    ".git", ".hg", ".svn",
    "node_modules", "__pycache__", ".mypy_cache", ".pytest_cache",
    "venv", ".venv", "env", ".env",
    "dist", "build", ".next", ".nuxt",
    ".idea", ".vscode",
}


def _load_ignore(project_root: Path):
    """
    Returns a (possibly empty) IgnoreSet for the project. Empty IgnoreSets
    are falsy, so callers can `if ignore:` guard the per-entry lookup and
    avoid the overhead when the user hasn't opted into gitignore honoring.
    """
    try:
        from chunker.ignore import load_ignore_if_enabled
        return load_ignore_if_enabled(project_root)
    except Exception:
        from chunker.ignore import IgnoreSet
        return IgnoreSet([])


def _rel_posix(full: Path, root: Path) -> str:
    try:
        return full.relative_to(root).as_posix()
    except ValueError:
        return str(full).replace("\\", "/")


# ---------------------------------------------------------------------------
# GlobTool
# ---------------------------------------------------------------------------

class GlobTool:
    def info(self) -> ToolInfo:
        return ToolInfo(
            name="glob",
            description=(
                "Find files matching a glob pattern in the project. "
                "Use ** for recursive matching (e.g. '**/*.py' finds all Python files). "
                "Returns up to 200 matching paths relative to project root. "
                "Automatically skips node_modules, __pycache__, .git, and similar directories."
            ),
            parameters={
                "pattern": {
                    "type": "string",
                    "description": "Glob pattern, e.g. '**/*.ts', 'src/**/*.py', '*.json'",
                },
                "base_dir": {
                    "type": "string",
                    "description": "Start search from this subdirectory (relative to project root). Defaults to project root.",
                },
            },
            required=["pattern"],
        )

    def __init__(self, project_root: Path) -> None:
        self.project_root = Path(project_root)

    def run(self, call: ToolCall) -> ToolResult:
        inp     = call.parsed_input()
        pattern = inp.get("pattern", "").strip()
        base    = inp.get("base_dir", "").strip()

        if not pattern:
            return ToolResult(content="No pattern provided.", is_error=True)

        search_root = self.project_root / base if base else self.project_root
        if not search_root.exists():
            return ToolResult(content=f"Directory not found: {base}", is_error=True)

        matches: list[str] = []
        ignore = _load_ignore(self.project_root)
        for dirpath, dirnames, filenames in os.walk(search_root):
            # Prune skip dirs in-place so os.walk doesn't descend into them
            dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
            if ignore:
                dirnames[:] = [
                    d for d in dirnames
                    if not ignore.is_ignored(
                        _rel_posix(Path(dirpath) / d, self.project_root),
                        is_dir=True,
                    )
                ]

            for fname in filenames:
                full = Path(dirpath) / fname
                rel  = str(full.relative_to(self.project_root))
                if ignore and ignore.is_ignored(
                    _rel_posix(full, self.project_root), is_dir=False,
                ):
                    continue
                # Match against filename only for simple patterns, full rel path for **
                target = rel if "**" in pattern else fname
                if fnmatch.fnmatch(target, pattern.lstrip("**/").lstrip("/")):
                    matches.append(rel)
                elif fnmatch.fnmatch(rel, pattern):
                    matches.append(rel)

                if len(matches) >= MAX_RESULTS:
                    break
            if len(matches) >= MAX_RESULTS:
                break

        matches = sorted(set(matches))
        if not matches:
            return ToolResult(content=f"No files matching '{pattern}'", metadata={"count": 0})

        content = "\n".join(matches)
        if len(matches) >= MAX_RESULTS:
            content += f"\n... [showing first {MAX_RESULTS} results]"

        return ToolResult(content=content, metadata={"count": len(matches), "pattern": pattern})


# ---------------------------------------------------------------------------
# GrepTool
# ---------------------------------------------------------------------------

class GrepTool:
    def info(self) -> ToolInfo:
        return ToolInfo(
            name="grep",
            description=(
                "Search for a pattern inside files. Supports regex. "
                "Returns file:line_number:matching_line for each match, up to 500 results. "
                "Use include_pattern to restrict which files are searched (e.g. '*.py'). "
                "Automatically skips binary files and common non-code directories."
            ),
            parameters={
                "pattern": {
                    "type": "string",
                    "description": "Regex or literal string to search for.",
                },
                "include_pattern": {
                    "type": "string",
                    "description": "Glob pattern to restrict which files are searched, e.g. '*.py'.",
                },
                "base_dir": {
                    "type": "string",
                    "description": "Start search from this subdirectory (relative to project root).",
                },
                "case_sensitive": {
                    "type": "boolean",
                    "description": "Whether to match case-sensitively (default true).",
                },
            },
            required=["pattern"],
        )

    def __init__(self, project_root: Path) -> None:
        self.project_root = Path(project_root)

    def run(self, call: ToolCall) -> ToolResult:
        inp             = call.parsed_input()
        pattern         = inp.get("pattern", "").strip()
        include_pattern = inp.get("include_pattern", "").strip()
        base            = inp.get("base_dir", "").strip()
        case_sensitive  = inp.get("case_sensitive", True)

        if not pattern:
            return ToolResult(content="No pattern provided.", is_error=True)

        flags = 0 if case_sensitive else re.IGNORECASE
        try:
            regex = re.compile(pattern, flags)
        except re.error as e:
            return ToolResult(content=f"Invalid regex: {e}", is_error=True)

        search_root = self.project_root / base if base else self.project_root
        if not search_root.exists():
            return ToolResult(content=f"Directory not found: {base}", is_error=True)

        results: list[str] = []
        ignore = _load_ignore(self.project_root)

        for dirpath, dirnames, filenames in os.walk(search_root):
            dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
            if ignore:
                dirnames[:] = [
                    d for d in dirnames
                    if not ignore.is_ignored(
                        _rel_posix(Path(dirpath) / d, self.project_root),
                        is_dir=True,
                    )
                ]

            for fname in filenames:
                if include_pattern and not fnmatch.fnmatch(fname, include_pattern):
                    continue

                full = Path(dirpath) / fname
                rel  = str(full.relative_to(self.project_root))
                if ignore and ignore.is_ignored(
                    _rel_posix(full, self.project_root), is_dir=False,
                ):
                    continue

                try:
                    text = full.read_text(encoding="utf-8", errors="replace")
                except Exception:
                    continue

                # Skip binary-looking files (NUL bytes in first 1KB)
                if "\x00" in text[:1024]:
                    continue

                for lineno, line in enumerate(text.splitlines(), start=1):
                    if regex.search(line):
                        results.append(f"{rel}:{lineno}:{line.rstrip()}")
                        if len(results) >= MAX_GREP_LINES:
                            break

                if len(results) >= MAX_GREP_LINES:
                    break

        if not results:
            return ToolResult(
                content=f"No matches for '{pattern}'",
                metadata={"count": 0},
            )

        content = "\n".join(results)
        if len(results) >= MAX_GREP_LINES:
            content += f"\n... [truncated at {MAX_GREP_LINES} results]"

        return ToolResult(content=content, metadata={"count": len(results), "pattern": pattern})
