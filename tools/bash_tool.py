"""
BashTool — execute shell commands in the project root.

Requires permission gate approval before running (PROMPT decision).
Streams stdout/stderr line-by-line to an optional on_line callback so the
UI can show output as it arrives. Output is capped to prevent flooding.

Long-running commands poll periodically so the user can kill the process
from the UI (see tools/bash_registry.py and POST /api/bash/kill).
"""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from tools.tool_registry import BaseTool, ToolCall, ToolInfo, ToolResult
from tools import bash_registry as bash_reg
from agent.hooks import run_hook, first_blocking_reason


MAX_OUTPUT_CHARS = 20_000
# Default timeout was 30s, which is too short for realistic dev workflows:
# `npx create-next-app`, `npm install`, `pip install`, `pytest` for anything
# non-trivial, and first-time Cargo/Go builds routinely take 60-300s. When
# the subprocess hits the timeout we kill the main npx/npm/etc. process,
# but its already-forked children keep running in the background -- so the
# USER sees the install succeed on disk while the MODEL gets back
# "Command timed out" and concludes (correctly from its POV) that the run
# failed. Default up to 120s covers most single-package installs; explicit
# timeout parameter can still extend to MAX_TIMEOUT for long builds.
DEFAULT_TIMEOUT = 120
MAX_TIMEOUT = 900
POLL_INTERVAL = 0.2


LineCallback = Callable[[str, str], None]  # (stream_name, line)


def _terminate_process_tree(proc: subprocess.Popen) -> None:
    """Best-effort kill; on Windows use taskkill /T so dev-server children die."""
    if proc.poll() is not None:
        return
    if sys.platform == "win32":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                capture_output=True,
                timeout=20,
                check=False,
            )
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
    else:
        try:
            proc.kill()
        except Exception:
            pass
    try:
        proc.wait(timeout=10)
    except Exception:
        pass


class BashTool:
    def info(self) -> ToolInfo:
        return ToolInfo(
            name="bash",
            description=(
                "Execute a shell command in the project root directory. "
                "Use for running tests, builds, git operations, package installs, "
                "and any other shell tasks. Output is capped at 20 000 characters. "
                "Prefer specific commands over broad ones "
                "(e.g. 'pytest tests/auth_test.py' not 'pytest')."
            ),
            parameters={
                "command": {
                    "type": "string",
                    "description": "The shell command to execute.",
                },
                "timeout": {
                    "type": "integer",
                    "description": (
                        "Timeout in seconds (default 120, max 900). "
                        "Use longer timeouts for package installs "
                        "(npm/pip/cargo), scaffolding commands like "
                        "`npx create-next-app`, and first-time builds."
                    ),
                },
            },
            required=["command"],
        )

    def __init__(
        self,
        project_root: Path,
        on_line: Optional[LineCallback] = None,
    ) -> None:
        self.project_root = Path(project_root)
        self.on_line = on_line

    def run(self, call: ToolCall) -> ToolResult:
        inp = call.parsed_input()
        command = inp.get("command", "").strip()
        if not command:
            return ToolResult(content="No command provided.", is_error=True)

        timeout = min(int(inp.get("timeout", DEFAULT_TIMEOUT) or DEFAULT_TIMEOUT), MAX_TIMEOUT)
        session_id = str(inp.get("session_id", "") or "").strip()
        tool_call_id = str(inp.get("tool_call_id", "") or call.id or "").strip()

        # Fire `beforeShellExecution` hooks; if any exit non-zero, block the run.
        try:
            hook_results = run_hook(
                self.project_root,
                "beforeShellExecution",
                {"command": command, "session_id": session_id},
            )
            reason = first_blocking_reason(hook_results)
            if reason:
                return ToolResult(
                    content=f"Blocked by beforeShellExecution hook: {reason}",
                    is_error=True,
                )
        except Exception:
            # Never let a broken hook stop real work — fall through.
            pass

        try:
            proc = subprocess.Popen(
                command,
                shell=True,
                cwd=str(self.project_root),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
        except Exception as e:
            return ToolResult(content=f"Failed to start command: {e}", is_error=True)

        stdout_buf: list[str] = []
        stderr_buf: list[str] = []

        def _pump(stream, buf: list[str], name: str) -> None:
            for line in stream:
                buf.append(line)
                if self.on_line:
                    try:
                        self.on_line(name, line.rstrip("\n"))
                    except Exception:
                        pass

        t_out = threading.Thread(target=_pump, args=(proc.stdout, stdout_buf, "stdout"), daemon=True)
        t_err = threading.Thread(target=_pump, args=(proc.stderr, stderr_buf, "stderr"), daemon=True)
        t_out.start()
        t_err.start()

        br: bash_reg.BashRun | None = None
        if session_id and tool_call_id:
            br = bash_reg.register(session_id, tool_call_id, command)

        deadline = time.monotonic() + timeout
        user_killed = False
        timed_out = False
        try:
            while True:
                if br and br.kill_requested.is_set():
                    user_killed = True
                    _terminate_process_tree(proc)
                    break
                rc = proc.poll()
                if rc is not None:
                    break
                if time.monotonic() >= deadline:
                    timed_out = True
                    _terminate_process_tree(proc)
                    break
                time.sleep(POLL_INTERVAL)
        finally:
            if br:
                bash_reg.unregister(session_id, tool_call_id)

        t_out.join(timeout=2)
        t_err.join(timeout=2)

        stdout_text = "".join(stdout_buf)
        stderr_text = "".join(stderr_buf)
        combined = stdout_text
        if stderr_text:
            combined += f"\n--- stderr ---\n{stderr_text}"

        if len(combined) > MAX_OUTPUT_CHARS:
            combined = combined[:MAX_OUTPUT_CHARS] + f"\n... [truncated, {len(combined)} total chars]"

        if user_killed:
            msg = (
                f"The user stopped this shell command from the Forge UI (Stop button).\n"
                f"Command: {command}\n"
                f"Partial output:\n{combined or '(no output yet)'}"
            )
            return ToolResult(
                content=msg,
                is_error=False,
                metadata={
                    "command": command,
                    "user_killed": True,
                    "exit_code": proc.poll(),
                },
            )

        if timed_out:
            return ToolResult(
                content=f"Command timed out after {timeout}s: {command}",
                is_error=True,
                metadata={"command": command, "timed_out": True},
            )

        return_code = proc.poll()
        if return_code is None:
            return_code = -1

        is_error = return_code != 0
        if is_error and not combined.strip():
            combined = f"Command failed with exit code {return_code}"

        return ToolResult(
            content=combined or "(no output)",
            is_error=is_error,
            metadata={"exit_code": return_code, "command": command},
        )
