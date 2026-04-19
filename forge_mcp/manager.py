"""
Minimal MCP (Model Context Protocol) stdio client + manager.

We implement enough of MCP to support tools from the most common servers:
  - initialize
  - tools/list
  - tools/call

Config format (stored as JSON in <project>/.forge/mcp.json):
  {
    "servers": {
      "filesystem": {
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-filesystem", "."],
        "env": {},
        "enabled": true
      }
    }
  }

Each enabled server is spawned on project open; its tools are namespaced
`mcp.<server_name>.<tool_name>` and registered into the Forge ToolRegistry
so the agent can call them like any other tool.
"""

from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from queue import Queue, Empty
from typing import Any

from tools.tool_registry import BaseTool, ToolCall, ToolInfo, ToolResult


MCP_CONFIG_FILENAME = "mcp.json"
REQUEST_TIMEOUT = 30  # seconds


# ---------------------------------------------------------------------------
# JSON-RPC stdio client
# ---------------------------------------------------------------------------

@dataclass
class McpServerConfig:
    name:    str
    command: str
    args:    list[str] = field(default_factory=list)
    env:     dict[str, str] = field(default_factory=dict)
    enabled: bool = True

    @classmethod
    def from_dict(cls, name: str, d: dict) -> "McpServerConfig":
        return cls(
            name=name,
            command=d.get("command", ""),
            args=list(d.get("args", [])),
            env=dict(d.get("env", {})),
            enabled=bool(d.get("enabled", True)),
        )

    def to_dict(self) -> dict:
        return {
            "command": self.command,
            "args":    list(self.args),
            "env":     dict(self.env),
            "enabled": self.enabled,
        }


class McpServerProcess:
    """A running MCP server over stdio."""

    def __init__(self, cfg: McpServerConfig) -> None:
        self.cfg = cfg
        self.proc: subprocess.Popen | None = None
        self._next_id = 1
        self._responses: dict[int, dict] = {}
        self._resp_lock = threading.Lock()
        self._resp_event = threading.Event()
        self._alive = False
        self._reader: threading.Thread | None = None
        self._stderr_tail: Queue[str] = Queue(maxsize=200)

    def start(self) -> None:
        if self.proc is not None:
            return
        env = os.environ.copy()
        env.update(self.cfg.env or {})
        try:
            self.proc = subprocess.Popen(
                [self.cfg.command, *self.cfg.args],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=env,
            )
        except Exception as e:
            raise RuntimeError(f"Failed to start MCP server '{self.cfg.name}': {e}") from e

        self._alive = True
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()
        threading.Thread(target=self._stderr_loop, daemon=True).start()

        # Initialize handshake
        try:
            self._request("initialize", {
                "protocolVersion": "2024-11-05",
                "clientInfo": {"name": "forge", "version": "0.2.0"},
                "capabilities": {"tools": {}},
            })
            self._notify("notifications/initialized", {})
        except Exception as e:
            self.stop()
            raise RuntimeError(f"MCP init failed for '{self.cfg.name}': {e}") from e

    def stop(self) -> None:
        self._alive = False
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=3)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
        self.proc = None

    def is_running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def list_tools(self) -> list[dict]:
        try:
            resp = self._request("tools/list", {})
            return list(resp.get("tools", []))
        except Exception:
            return []

    def call_tool(self, name: str, arguments: dict) -> dict:
        return self._request("tools/call", {
            "name": name,
            "arguments": arguments or {},
        }, timeout=60)

    # -- stdio plumbing --------------------------------------------------

    def _request(self, method: str, params: dict, timeout: int = REQUEST_TIMEOUT) -> dict:
        if not self.is_running():
            raise RuntimeError(f"MCP server '{self.cfg.name}' is not running")

        rid = self._next_id
        self._next_id += 1
        payload = {"jsonrpc": "2.0", "id": rid, "method": method, "params": params}
        self._write(payload)

        deadline = time.time() + timeout
        while time.time() < deadline:
            with self._resp_lock:
                if rid in self._responses:
                    resp = self._responses.pop(rid)
                    if "error" in resp and resp["error"]:
                        raise RuntimeError(f"MCP error: {resp['error']}")
                    return resp.get("result") or {}
            self._resp_event.wait(timeout=0.2)
            self._resp_event.clear()
        raise TimeoutError(f"MCP request {method} timed out after {timeout}s")

    def _notify(self, method: str, params: dict) -> None:
        self._write({"jsonrpc": "2.0", "method": method, "params": params})

    def _write(self, obj: dict) -> None:
        if not self.proc or not self.proc.stdin:
            raise RuntimeError("MCP stdin not available")
        try:
            self.proc.stdin.write(json.dumps(obj) + "\n")
            self.proc.stdin.flush()
        except Exception as e:
            raise RuntimeError(f"MCP stdin write failed: {e}") from e

    def _read_loop(self) -> None:
        assert self.proc is not None and self.proc.stdout is not None
        for line in self.proc.stdout:
            if not self._alive:
                break
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            rid = obj.get("id")
            if rid is not None:
                with self._resp_lock:
                    self._responses[rid] = obj
                self._resp_event.set()

    def _stderr_loop(self) -> None:
        if not self.proc or not self.proc.stderr:
            return
        for line in self.proc.stderr:
            if self._stderr_tail.full():
                try:
                    self._stderr_tail.get_nowait()
                except Empty:
                    pass
            try:
                self._stderr_tail.put_nowait(line.rstrip("\n"))
            except Exception:
                pass

    def stderr_tail(self, n: int = 50) -> list[str]:
        out: list[str] = []
        while not self._stderr_tail.empty() and len(out) < n:
            try:
                out.append(self._stderr_tail.get_nowait())
            except Empty:
                break
        return out


# ---------------------------------------------------------------------------
# Tool bridge — wraps a remote MCP tool in the Forge BaseTool interface
# ---------------------------------------------------------------------------

class McpToolBridge:
    def __init__(self, server: McpServerProcess, remote_name: str, description: str, schema: dict) -> None:
        self.server       = server
        self.remote_name  = remote_name
        self._description = description or f"MCP tool from {server.cfg.name}"
        self._schema      = schema or {}

    def info(self) -> ToolInfo:
        # Our ToolInfo wants flat parameters; use raw schema's "properties" and "required".
        properties = self._schema.get("properties", {}) if isinstance(self._schema, dict) else {}
        required   = list(self._schema.get("required", [])) if isinstance(self._schema, dict) else []
        return ToolInfo(
            name=f"mcp.{self.server.cfg.name}.{self.remote_name}",
            description=self._description,
            parameters=properties,
            required=required,
        )

    def run(self, call: ToolCall) -> ToolResult:
        try:
            result = self.server.call_tool(self.remote_name, call.parsed_input())
        except Exception as e:
            return ToolResult(content=f"MCP call failed: {e}", is_error=True)

        # Convert MCP content blocks → a single string
        blocks = result.get("content") or []
        pieces: list[str] = []
        for b in blocks:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "text":
                pieces.append(str(b.get("text", "")))
            elif b.get("type") == "image":
                pieces.append(f"[image:{b.get('mimeType','?')}]")
            else:
                pieces.append(json.dumps(b))

        text = "\n".join(pieces) or json.dumps(result)[:800]
        is_error = bool(result.get("isError"))
        return ToolResult(content=text, is_error=is_error, metadata={"mcp_server": self.server.cfg.name})


# ---------------------------------------------------------------------------
# Manager — one per project, loaded by PromptAssembler
# ---------------------------------------------------------------------------

class McpManager:
    def __init__(self, project_root: Path) -> None:
        self.project_root = Path(project_root)
        self.config_path  = self.project_root / ".forge" / MCP_CONFIG_FILENAME
        self.servers: dict[str, McpServerProcess] = {}

    # -- config --

    def load_config(self) -> dict[str, McpServerConfig]:
        if not self.config_path.is_file():
            return {}
        try:
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
        except Exception:
            return {}
        out: dict[str, McpServerConfig] = {}
        for name, d in (raw.get("servers") or {}).items():
            out[name] = McpServerConfig.from_dict(name, d)
        return out

    def save_config(self, configs: dict[str, McpServerConfig]) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        serializable = {
            "servers": {n: c.to_dict() for n, c in configs.items()}
        }
        self.config_path.write_text(
            json.dumps(serializable, indent=2), encoding="utf-8",
        )

    # -- lifecycle --

    def start_enabled(self) -> list[str]:
        """Start all enabled servers. Returns list of names that started successfully."""
        started: list[str] = []
        for name, cfg in self.load_config().items():
            if not cfg.enabled:
                continue
            if name in self.servers and self.servers[name].is_running():
                started.append(name)
                continue
            proc = McpServerProcess(cfg)
            try:
                proc.start()
                self.servers[name] = proc
                started.append(name)
            except Exception:
                # Record but don't crash the app
                self.servers[name] = proc
                continue
        return started

    def stop_all(self) -> None:
        for p in list(self.servers.values()):
            p.stop()
        self.servers.clear()

    def register_with_registry(self, registry) -> int:
        """Spawn each enabled server, list tools, register with registry."""
        added = 0
        for name, proc in list(self.servers.items()):
            if not proc.is_running():
                continue
            for t in proc.list_tools():
                remote_name = t.get("name", "")
                if not remote_name:
                    continue
                bridge = McpToolBridge(
                    server=proc,
                    remote_name=remote_name,
                    description=t.get("description", ""),
                    schema=t.get("inputSchema") or {},
                )
                registry.register(bridge)
                added += 1
        return added

    def summary(self) -> list[dict]:
        """JSON-able status list for the UI."""
        out: list[dict] = []
        configs = self.load_config()
        for name, cfg in configs.items():
            proc = self.servers.get(name)
            running = bool(proc and proc.is_running())
            tools = proc.list_tools() if running else []
            out.append({
                "name":    name,
                "enabled": cfg.enabled,
                "command": cfg.command,
                "args":    cfg.args,
                "running": running,
                "tools":   [
                    {"name": t.get("name", ""), "description": t.get("description", "")}
                    for t in tools
                ],
                "stderr":  proc.stderr_tail() if proc else [],
            })
        return out


_managers: dict[str, McpManager] = {}


def get_mcp_manager(project_root: Path) -> McpManager:
    key = str(Path(project_root).resolve())
    if key not in _managers:
        _managers[key] = McpManager(Path(project_root))
    return _managers[key]
