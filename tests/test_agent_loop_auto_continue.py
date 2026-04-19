"""Tests for the AgentLoop ask_question auto-continue safety net.

When a turn executes an ask_question tool call and the model then emits
only a bare acknowledgement (no further tool calls), the loop must inject
ONE synthetic nudge and re-invoke the model so the task actually proceeds.
If the model stalls again on that second pass, the loop must give up --
no infinite loops.

These tests drive a real AgentLoop against a scripted fake LlmBridge so
the auto-continue machinery is exercised end-to-end without spinning the
real llama-cpp worker.
"""

from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent.agent_loop import AgentLoop, Session, EventType
from agent.inference_profiles import GEMMA4_CODER
from tools.permission_gate import PermissionGate
from tools.tool_registry import ToolRegistry, BaseTool, ToolCall, ToolInfo, ToolResult
from tools.ask_question_tool import AskQuestionTool


class _NoopTool(BaseTool):
    """Minimal tool used by tests that need a non-ask_question follow-up
    to verify the auto-continue flag is cleared correctly.

    Registered under the name ``ls`` so PermissionGate.check() sees it as
    a read-only tool and auto-allows it -- otherwise the gate issues a
    permission PROMPT and the test hangs waiting for a UI that doesn't exist.
    """

    def info(self) -> ToolInfo:
        return ToolInfo(
            name="ls", description="test-only no-op (registered as read-only)",
            parameters={}, required=[],
        )

    def run(self, call: ToolCall) -> ToolResult:
        return ToolResult(content="noop ok")


class _ScriptedBridge:
    """Returns a scripted sequence of model responses, one per complete()
    call. Each entry is a dict matching the shape AgentLoop expects.
    """

    def __init__(self, responses: list[dict]) -> None:
        self.responses = list(responses)
        self.call_count = 0
        self.calls_seen_history: list[list[dict]] = []

    def cancel_current(self, session_id: str) -> None:
        pass

    def complete(self, messages, profile, tools=None, on_token=None,
                 stream=True, session_id=None):
        self.call_count += 1
        self.calls_seen_history.append(list(messages))
        if not self.responses:
            # Default: silent turn end so a mis-scripted test still
            # terminates rather than hanging forever.
            return {
                "content": "", "thinking": "", "tool_calls": [],
                "finish_reason": "end_turn",
                "usage": {"prompt_tokens": 1, "completion_tokens": 0, "total_tokens": 1},
                "tool_call_parse_failed": False, "raw_content": "",
            }
        resp = self.responses.pop(0)
        base = {
            "content": "", "thinking": "", "tool_calls": [],
            "finish_reason": "end_turn",
            "usage": {"prompt_tokens": 10, "completion_tokens": 3, "total_tokens": 13},
            "tool_call_parse_failed": False, "raw_content": "",
        }
        base.update(resp)
        return base


def _build_loop(tmp_root: Path, bridge: _ScriptedBridge) -> AgentLoop:
    session = Session(session_id="sess-auto-continue", project_root=tmp_root)
    gate = PermissionGate()

    def on_ask(questions):
        # Canned answer: first option of first question.
        return {questions[0]["id"]: questions[0]["options"][0]["id"]}

    registry = ToolRegistry()
    registry.register(AskQuestionTool(on_ask_question=on_ask))
    registry.register(_NoopTool())

    return AgentLoop(session, registry, gate, bridge, GEMMA4_CODER)


async def _drain(loop: AgentLoop, msg: str) -> list:
    out = []
    async for ev in loop.run(msg, system_prompt="SYSTEM"):
        out.append(ev)
    return out


def test_auto_continue_fires_exactly_once_after_silent_ack():
    """ask_question -> bare ack -> auto-continue nudge -> real end_turn.

    Expect THREE model calls: the initial ask_question, the silent ack,
    and the post-nudge final turn. The turn must complete cleanly and
    the nudge must appear in the history handed to the third call.
    """
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)

        ask_call = {
            "id": "q_tc_1", "name": "ask_question",
            "input": {"questions": [{
                "id": "choice",
                "prompt": "Red or blue?",
                "options": ["red", "blue"],
            }]},
        }

        bridge = _ScriptedBridge([
            # 1: initial ask_question
            {"tool_calls": [ask_call], "finish_reason": "tool_use"},
            # 2: silent ack -- would normally strand the user
            {"content": "Got it, you picked red.",
             "tool_calls": [], "finish_reason": "end_turn"},
            # 3: post-nudge, model actually finishes the work
            {"content": "Done: wrote the red theme.",
             "tool_calls": [], "finish_reason": "end_turn"},
        ])

        loop = _build_loop(root, bridge)
        events = asyncio.run(_drain(loop, "please pick a color and theme the app"))

        assert bridge.call_count == 3, (
            f"expected exactly 3 model calls "
            f"(ask_question, silent ack, auto-continued finish) "
            f"but got {bridge.call_count}"
        )

        # The third model call's messages MUST contain the synthetic
        # system nudge injected by the auto-continue path.
        third_messages = bridge.calls_seen_history[2]
        joined = " ".join(
            m.get("content", "") for m in third_messages
            if isinstance(m.get("content", ""), str)
        )
        assert "intermediate input" in joined, (
            "expected the auto-continue nudge to appear in the 3rd call's "
            "message history, but found:\n" + joined[-400:]
        )

        # Loop must have completed normally (not cancelled / errored).
        finish_events = [e for e in events if e.type == EventType.TURN_COMPLETE]
        assert finish_events, "loop never emitted TURN_COMPLETE"
        assert finish_events[-1].data.get("finish_reason") == "end_turn"


def test_auto_continue_capped_at_one_even_if_model_still_silent():
    """If the model stays silent after the nudge, the loop must still
    end instead of looping forever. Cap is exactly one nudge per turn."""
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)

        ask_call = {
            "id": "q_tc_1", "name": "ask_question",
            "input": {"questions": [{
                "id": "choice",
                "prompt": "Red or blue?",
                "options": ["red", "blue"],
            }]},
        }

        bridge = _ScriptedBridge([
            {"tool_calls": [ask_call], "finish_reason": "tool_use"},
            {"content": "Got it.", "tool_calls": [], "finish_reason": "end_turn"},
            {"content": "Still just acking.", "tool_calls": [], "finish_reason": "end_turn"},
            # 4th entry only consumed if the cap is broken -- used as a
            # canary. If the loop ever calls here, the cap failed.
            {"content": "SHOULD NOT BE REACHED",
             "tool_calls": [], "finish_reason": "end_turn"},
        ])

        loop = _build_loop(root, bridge)
        events = asyncio.run(_drain(loop, "please pick"))

        assert bridge.call_count == 3, (
            "auto-continue must be capped at exactly one extra call; "
            f"got {bridge.call_count} model calls"
        )
        assert any(e.type == EventType.TURN_COMPLETE for e in events)


def test_no_auto_continue_when_non_ask_question_tool_follows():
    """If the model emits a NON-ask_question tool call after ask_question,
    the auto-continue flag is cleared and the nudge never fires. This
    prevents the nudge from cluttering healthy multi-turn flows where
    the model correctly continues the task with real work."""
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)

        ask_call = {
            "id": "q_tc_1", "name": "ask_question",
            "input": {"questions": [{
                "id": "choice",
                "prompt": "Red or blue?",
                "options": ["red", "blue"],
            }]},
        }
        # A non-ask_question tool call -- this is the "healthy" path we
        # want to verify doesn't trigger the nudge. Uses "ls" so the
        # permission gate treats it as a read-only tool and auto-allows.
        noop_call = {"id": "n_tc_1", "name": "ls", "input": {}}

        bridge = _ScriptedBridge([
            {"tool_calls": [ask_call], "finish_reason": "tool_use"},
            # Model proceeds correctly with a real non-ask_question tool.
            {"tool_calls": [noop_call], "finish_reason": "tool_use"},
            # Then ends the turn cleanly.
            {"content": "All done.", "tool_calls": [], "finish_reason": "end_turn"},
        ])

        loop = _build_loop(root, bridge)
        asyncio.run(_drain(loop, "please pick"))

        # Exactly 3 model calls: ask_question, noop, genuine end_turn.
        # No auto-continue nudge should be triggered because the noop
        # call cleared the flag before the end_turn iteration.
        assert bridge.call_count == 3, (
            f"expected 3 model calls (no auto-continue), got {bridge.call_count}"
        )
        all_content = " ".join(
            m.get("content", "")
            for msgs in bridge.calls_seen_history
            for m in msgs
            if isinstance(m.get("content", ""), str)
        )
        assert "intermediate input" not in all_content, (
            "auto-continue nudge should not fire when the model produces "
            "a real non-ask_question tool call after ask_question"
        )


def main() -> int:
    print("[auto_continue] ask_question safety net")
    test_auto_continue_fires_exactly_once_after_silent_ack()
    print("  fires exactly once after silent ack: ok")
    test_auto_continue_capped_at_one_even_if_model_still_silent()
    print("  capped at one even if model stays silent: ok")
    test_no_auto_continue_when_non_ask_question_tool_follows()
    print("  no nudge when model emits real follow-up tool call: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
