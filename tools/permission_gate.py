"""
PermissionGate — decides whether a tool call needs user approval.

Mode-aware (Cursor-style):
  - In agent mode (default):
      bash / shell / anything unknown  → PROMPT
      file write / edit                → ALLOW (live diff + revert)
      read-only tools                  → ALLOW
  - In plan mode or ask mode:
      write/bash are DENIED outright
      read-only tools are ALLOWED
"""

from __future__ import annotations

from enum import Enum
from tools.tool_registry import ToolCall
from agent.modes import Mode


class PermissionDecision(str, Enum):
    ALLOW  = "allow"
    DENY   = "deny"
    PROMPT = "prompt"


_BASH_TOOLS  = {"bash", "shell", "run", "execute"}
_WRITE_TOOLS = {"edit", "write", "patch", "str_replace"}
_READ_TOOLS  = {"view", "read", "glob", "grep", "ls", "search",
                "sub_agent", "memory_read", "todo_write", "skill_load",
                "ask_question"}


class PermissionGate:
    def __init__(self, always_allow_writes: bool = True, mode: Mode = Mode.AGENT) -> None:
        self.always_allow_writes = always_allow_writes
        self.mode = mode

    def set_mode(self, mode: Mode) -> None:
        self.mode = mode

    def check(self, call: ToolCall) -> PermissionDecision:
        name = call.name.lower()

        if any(name == t or name.startswith(t) for t in _READ_TOOLS):
            return PermissionDecision.ALLOW

        is_write = any(name == t or name.startswith(t) for t in _WRITE_TOOLS)
        is_bash  = any(name == t or name.startswith(t) for t in _BASH_TOOLS)

        if self.mode != Mode.AGENT and (is_write or is_bash):
            return PermissionDecision.DENY

        if is_write:
            return PermissionDecision.ALLOW if self.always_allow_writes else PermissionDecision.PROMPT

        if is_bash:
            return PermissionDecision.PROMPT

        # MCP and skill tools are namespaced (mcp.* / skill.*) so we can
        # allow them in agent mode without a permission modal; the MCP
        # client itself runs in a sandboxed subprocess. In non-agent modes
        # only read-only MCP tools would make sense but we're conservative.
        if name.startswith("mcp.") or name.startswith("skill_"):
            return PermissionDecision.ALLOW if self.mode == Mode.AGENT else PermissionDecision.DENY

        if self.mode != Mode.AGENT:
            return PermissionDecision.DENY
        return PermissionDecision.PROMPT
