"""
Hooks runner — lifecycle hooks modelled on the Cursor `hooks.json` schema.

The Forge app reads `<project>/hooks.json` (root — committed to git),
falling back to `<project>/.cursor/hooks.json` and then the legacy
`<project>/.forge/hooks.json`. It fires bash scripts at named lifecycle
events:

    sessionStart          — when an AgentLoop session starts
    beforeShellExecution  — before BashTool runs a command
    afterFileEdit         — after EditTool / WriteTool writes a file
    preCompact            — before the history summarizer runs
    stop                  — when a session ends cleanly
    subagentStart         — when a sub-agent is spawned
    subagentStop          — when a sub-agent returns

Hooks are fire-and-forget advisory: non-zero exit codes are logged but do
NOT abort the Forge tool call (matching Cursor's current semantics). If a
hook needs to block a shell command it should exit non-zero AND write a
human-readable reason to stderr — the guard can then be honoured by the
tool that registered the hook if it opts in.

On Windows we still execute the `.sh` scripts via the system `bash`
interpreter (Git Bash / WSL). That matches the "keep bash only" choice
documented in the engine's README.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any


HOOKS_CONFIG_CANDIDATES = (
    "hooks.json",            # project-owned, committed to git
    ".cursor/hooks.json",    # Cursor-style compatibility
    ".forge/hooks.json",     # legacy runtime-cache location
)


@dataclass
class HookResult:
    event:    str
    command:  str
    exit:     int
    stdout:   str
    stderr:   str
    timed_out: bool = False


def _load_config(project_root: Path) -> dict[str, list[dict]]:
    for rel in HOOKS_CONFIG_CANDIDATES:
        p = project_root / rel
        if p.is_file():
            try:
                doc = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                continue
            hooks = doc.get("hooks")
            if isinstance(hooks, dict):
                return hooks
    return {}


def _resolve_cwd(project_root: Path) -> str:
    return str(project_root)


def run_hook(
    project_root: Path,
    event: str,
    context: dict[str, Any] | None = None,
) -> list[HookResult]:
    """
    Fire every hook registered for `event` in `hooks.json`. Returns the
    result of each. Errors are swallowed so a broken hook can never crash
    the agent loop.
    """
    cfg = _load_config(project_root)
    specs = cfg.get(event) or []
    if not specs:
        return []

    env = os.environ.copy()
    env["FORGE_HOOK_EVENT"] = event
    if context:
        for k, v in context.items():
            if isinstance(v, (str, int, float, bool)):
                env[f"FORGE_HOOK_{k.upper()}"] = str(v)

    results: list[HookResult] = []
    cwd = _resolve_cwd(project_root)
    for spec in specs:
        cmd = spec.get("command") if isinstance(spec, dict) else str(spec)
        if not cmd:
            continue
        timeout = float(spec.get("timeout", 10)) if isinstance(spec, dict) else 10.0
        try:
            # shell=True so `bash .forge/hooks/foo.sh` resolves the same
            # way on Linux, macOS, and Windows (under Git Bash / WSL).
            proc = subprocess.run(
                cmd,
                shell=True,
                cwd=cwd,
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            results.append(HookResult(
                event=event,
                command=cmd,
                exit=proc.returncode,
                stdout=proc.stdout,
                stderr=proc.stderr,
            ))
        except subprocess.TimeoutExpired as e:
            results.append(HookResult(
                event=event,
                command=cmd,
                exit=124,
                stdout=e.stdout or "",
                stderr=(e.stderr or "") + f"\n[hook timed out after {timeout}s]",
                timed_out=True,
            ))
        except Exception as e:
            results.append(HookResult(
                event=event,
                command=cmd,
                exit=1,
                stdout="",
                stderr=f"[hook execution failed: {e}]",
            ))
    return results


def first_blocking_reason(results: list[HookResult]) -> str | None:
    """Utility: if any hook exited non-zero, return its stderr as a reason."""
    for r in results:
        if r.exit != 0:
            msg = r.stderr.strip() or r.stdout.strip() or f"hook {r.command} exited {r.exit}"
            return msg
    return None
