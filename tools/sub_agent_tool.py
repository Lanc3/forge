"""
SubAgentTool — spawn a child agent for bounded search/read tasks.

Pattern: opencode's agent-tool.go ported to Python.
The child has access only to read-only tools (view, glob, grep). It completes
its task autonomously and returns a single summary string to the parent.

This keeps the parent agent's context clean — instead of the parent running
10 greps and wading through the raw output, the child handles the search and
reports "Found X in file Y at line Z".

Sub-agent UX events
-------------------
While the child runs, the parent's UI used to show nothing but a spinning
"sub_agent" tool pill. With a long-lived model worker the child is fast
enough that this is still a short window, but we still want to surface what
it's doing. A whitelisted subset of child AgentLoop events is forwarded to
the parent via a callback (set by the constructor and wired from
ws_router.py's _LoopStub). The UI renders them as nested activity pills
underneath the sub_agent tool row.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

from tools.tool_registry import (
    BaseTool, ToolCall, ToolInfo, ToolResult, ToolRegistry
)


SUB_AGENT_SYSTEM_PROMPT = """You are a focused sub-agent spawned to complete a single investigative task.

You have access to read-only tools: view, glob, grep.
You CANNOT edit files, run bash, or modify anything.

Your job is to investigate the task thoroughly and return a single concise report to the parent agent.
Be precise: include file paths, line numbers, and exact function/variable names you find.
When you have enough information to answer, stop calling tools and produce your final report."""


# Callback invoked with (event_type_str, data_dict) whenever the child
# AgentLoop emits a whitelisted event. Wired to AgentLoop.emit_sub_agent_event
# on the parent side so nested events flow into the parent's _side_events.
SubAgentEventCallback = Callable[[str, dict], None]


class SubAgentTool:
    """
    Spawns a child AgentLoop with a restricted tool set and runs it to completion.
    Returns the child's final message to the parent.
    """

    def info(self) -> ToolInfo:
        return ToolInfo(
            name="sub_agent",
            description=(
                "Spawn a sub-agent to investigate a specific question about the codebase. "
                "The sub-agent has view, glob, and grep tools only — it cannot edit or run commands. "
                "Use this when you need to search broadly or inspect many files and don't want "
                "that noise in your own context. Provide a detailed, self-contained prompt: the "
                "sub-agent has no memory of this conversation and can only read what you ask for. "
                "The sub-agent's response will be returned as a single string."
            ),
            parameters={
                "prompt": {
                    "type": "string",
                    "description": (
                        "Self-contained task description for the sub-agent. "
                        "Include all context the sub-agent needs — it has no memory of this conversation."
                    ),
                },
            },
            required=["prompt"],
        )

    def __init__(
        self,
        project_root: Path,
        parent_llm,
        parent_session_id: str,
        on_child_event: Optional[SubAgentEventCallback] = None,
    ) -> None:
        self.project_root      = project_root
        self.parent_llm        = parent_llm
        self.parent_session_id = parent_session_id
        self.on_child_event    = on_child_event

    def run(self, call: ToolCall) -> ToolResult:
        inp    = call.parsed_input()
        prompt = inp.get("prompt", "").strip()
        if not prompt:
            return ToolResult(content="No prompt provided.", is_error=True)

        # Fire `subagentStart` hooks (non-blocking).
        try:
            from agent.hooks import run_hook as _run_hook
            _run_hook(
                self.project_root,
                "subagentStart",
                {"parent_session_id": self.parent_session_id},
            )
        except Exception:
            pass

        t0 = time.time()
        try:
            result_text = asyncio.run(self._run_child(prompt))
        except RuntimeError:
            # We're inside an already-running loop — use a new thread
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(lambda: asyncio.run(self._run_child(prompt)))
                try:
                    result_text = future.result(timeout=600)
                except concurrent.futures.TimeoutError:
                    return ToolResult(
                        content="Sub-agent timed out after 600s.",
                        is_error=True,
                    )
        except Exception as e:
            return ToolResult(
                content=f"Sub-agent failed: {e}",
                is_error=True,
            )

        self._emit_event("sub_agent_complete", {
            "elapsed_ms":     int((time.time() - t0) * 1000),
            "summary_length": len(result_text or ""),
        })

        # Fire `subagentStop` hooks (non-blocking).
        try:
            from agent.hooks import run_hook as _run_hook
            _run_hook(
                self.project_root,
                "subagentStop",
                {"parent_session_id": self.parent_session_id},
            )
        except Exception:
            pass

        return ToolResult(
            content=result_text,
            metadata={"parent_session_id": self.parent_session_id},
        )

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _emit_event(self, event_type: str, data: dict) -> None:
        if not self.on_child_event:
            return
        try:
            self.on_child_event(event_type, data)
        except Exception:
            pass

    async def _run_child(self, prompt: str) -> str:
        """Spawn the child AgentLoop and run it to completion."""
        from agent.agent_loop import AgentLoop, Session
        from agent.inference_profiles import GEMMA4_SUB_AGENT
        from tools.permission_gate import PermissionGate
        from tools.view_tool import ViewTool
        from tools.glob_grep_tool import GlobTool, GrepTool

        # Child session — ephemeral, not persisted
        child_session = Session(
            session_id=f"child-{uuid.uuid4()}",
            project_root=self.project_root,
        )

        # Child gets a read-only registry
        registry = ToolRegistry()
        registry.register(ViewTool(self.project_root))
        registry.register(GlobTool(self.project_root))
        registry.register(GrepTool(self.project_root))

        gate  = PermissionGate(always_allow_writes=False)
        child = AgentLoop(
            child_session,
            registry,
            gate,
            self.parent_llm,
            GEMMA4_SUB_AGENT,
        )

        # Forwarded subset of child events -> parent _side_events via the
        # callback the parent registered on construction.
        forward_turn_start = "sub_agent_turn_start"
        forward_tool_start = "sub_agent_tool_start"
        forward_token_use  = "sub_agent_token_usage"

        final_content = ""
        turn_count = 0
        error_text: str | None = None
        stream = child.run(prompt, system_prompt=SUB_AGENT_SYSTEM_PROMPT)
        try:
            async for event in stream:
                et = event.type.value

                if et == "turn_start":
                    turn_count += 1
                    self._emit_event(forward_turn_start, {
                        "child_session_id": child_session.session_id,
                        "turn_index":       turn_count,
                    })
                elif et == "tool_start":
                    self._emit_event(forward_tool_start, {
                        "child_session_id": child_session.session_id,
                        "tool_name":        event.data.get("tool_name", ""),
                        "tool_input":       event.data.get("tool_input", {}),
                    })
                elif et == "token_usage":
                    self._emit_event(forward_token_use, {
                        "child_session_id": child_session.session_id,
                        "input_tokens":     int(event.data.get("input_tokens", 0) or 0),
                        "output_tokens":    int(event.data.get("output_tokens", 0) or 0),
                    })
                elif et == "content_delta":
                    final_content += event.data.get("content", "")
                elif et == "turn_complete":
                    final_content = event.data.get("content", "") or final_content
                    break
                elif et == "error":
                    error_text = f"[Sub-agent error] {event.data.get('error')}"
                    break
        finally:
            # Make sure the child's async generator is closed so its
            # cleanup (cancel scope, task teardown) runs now rather than
            # during asyncio.run()'s shutdown -- avoids the harmless but
            # noisy "async generator ignored GeneratorExit" warning.
            try:
                await stream.aclose()
            except Exception:
                pass

        if error_text is not None:
            return error_text
        return final_content or "[Sub-agent returned no content]"
