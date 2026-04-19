"""Tests for tools/ask_question_tool.py.

Covers:
  - happy path: string options are auto-lettered A/B/C, single pick is
    rendered in the tool result in a model-friendly way
  - dict options keep their ids
  - malformed questions (<2 options, empty prompt, non-list) are rejected
  - unconfigured (no on_ask_question) returns is_error=True
  - a single question dict (not wrapped in a list) is accepted
  - cross-thread integration with a concurrent.futures.Future so the real
    AgentLoop plumbing is exercised end-to-end without spinning the actual
    model supervisor
"""

from __future__ import annotations

import concurrent.futures as cf
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools.ask_question_tool import AskQuestionTool, _normalize_questions
from tools.tool_registry import ToolCall


def _run_tool(tool: AskQuestionTool, questions):
    return tool.run(ToolCall(id="ask-1", name="ask_question", input={
        "questions": questions,
    }))


def test_normalize_auto_letters_string_options():
    raw = [{
        "id": "scope",
        "prompt": "What's the project state?",
        "options": [
            "No idea yet",
            "Vague idea",
            "Clear concept",
            "Existing work",
        ],
    }]
    out = _normalize_questions(raw)
    assert len(out) == 1
    q = out[0]
    assert q["id"] == "scope"
    assert [o["id"] for o in q["options"]] == ["A", "B", "C", "D"]
    assert q["options"][0]["label"] == "No idea yet"
    assert q["allow_multiple"] is False


def test_normalize_keeps_dict_option_ids():
    raw = [{
        "prompt": "Pick colour",
        "options": [
            {"id": "red", "label": "Red"},
            {"id": "blue", "label": "Blue"},
        ],
    }]
    out = _normalize_questions(raw)
    assert [o["id"] for o in out[0]["options"]] == ["red", "blue"]


def test_normalize_drops_questions_with_fewer_than_two_options():
    raw = [
        {"prompt": "only one", "options": ["a"]},
        {"prompt": "two", "options": ["a", "b"]},
        {"prompt": "", "options": ["a", "b"]},  # empty prompt
        {"prompt": "bad", "options": "not a list"},
    ]
    out = _normalize_questions(raw)
    assert len(out) == 1
    assert out[0]["prompt"] == "two"


def test_run_without_callback_errors():
    tool = AskQuestionTool(on_ask_question=None)
    res = _run_tool(tool, [{"prompt": "x", "options": ["a", "b"]}])
    assert res.is_error
    assert "not wired up" in res.content.lower()


def test_run_with_empty_array_errors():
    tool = AskQuestionTool(on_ask_question=lambda qs: {})
    res = _run_tool(tool, [])
    assert res.is_error


def test_run_accepts_single_question_dict_not_wrapped_in_list():
    """Q4 gemma sometimes forgets the outer list. Must still work."""
    captured: list = []

    def cb(qs):
        captured.append(qs)
        return {qs[0]["id"]: qs[0]["options"][0]["id"]}

    tool = AskQuestionTool(on_ask_question=cb)
    res = tool.run(ToolCall(
        id="ask", name="ask_question",
        input={"questions": {"prompt": "p?", "options": ["x", "y"]}},
    ))
    assert not res.is_error, res.content
    assert len(captured) == 1
    assert captured[0][0]["options"][0]["id"] == "A"
    assert "A: x" in res.content


def test_run_renders_single_pick_in_content():
    def cb(qs):
        # user picked B on a single question
        return {qs[0]["id"]: "B"}

    tool = AskQuestionTool(on_ask_question=cb)
    res = tool.run(ToolCall(
        id="ask", name="ask_question",
        input={"questions": [{
            "id": "scope",
            "prompt": "How advanced?",
            "options": ["No idea", "Vague", "Clear", "Existing"],
        }]},
    ))
    assert not res.is_error
    assert "User responded" in res.content
    assert "How advanced?" in res.content
    assert "B: Vague" in res.content
    assert res.metadata["answers"] == {"scope": "B"}
    # Forward-momentum directive MUST be appended to any non-empty answer
    # payload -- this is the primary fix for the "model stops after a tool
    # answer and user has to type 'continue'" bug.
    assert "continue the task" in res.content.lower()


def test_run_no_answer_omits_continuation_directive():
    """The 'did not respond' path is a terminal state; appending the
    'continue the task' nudge to it would confuse the model into acting on
    an answer that never arrived. Verify the directive is scoped to
    non-empty responses only."""
    tool = AskQuestionTool(on_ask_question=lambda qs: {})
    res = _run_tool(tool, [{"prompt": "x?", "options": ["a", "b"]}])
    assert not res.is_error
    assert "did not respond" in res.content.lower()
    assert "continue the task" not in res.content.lower()


def test_run_renders_multi_pick_list_in_content():
    def cb(qs):
        return {qs[0]["id"]: ["A", "C"]}

    tool = AskQuestionTool(on_ask_question=cb)
    res = tool.run(ToolCall(
        id="ask", name="ask_question",
        input={"questions": [{
            "id": "platforms",
            "prompt": "Target platforms",
            "options": ["PC", "Mac", "Linux"],
            "allow_multiple": True,
        }]},
    ))
    assert not res.is_error
    assert "A: PC" in res.content and "C: Linux" in res.content


def test_run_handles_no_answer_gracefully():
    """If the UI never responds (cancel, timeout), we must still produce a
    non-error tool result so the loop continues cleanly."""
    tool = AskQuestionTool(on_ask_question=lambda qs: {})
    res = _run_tool(tool, [{"prompt": "x?", "options": ["a", "b"]}])
    assert not res.is_error
    assert "did not respond" in res.content.lower()


def test_cross_thread_future_integration():
    """End-to-end shape of the AgentLoop wiring: tool blocks in its
    executor thread, another thread sets the future, tool returns the
    answers. This is the exact contract
    `AgentLoop.request_question_sync` + `resolve_question` implement."""

    fut: cf.Future = cf.Future()

    def simulated_loop_callback(questions):
        # The real AgentLoop emits an event and then blocks on fut.result().
        return fut.result(timeout=5.0)

    tool = AskQuestionTool(on_ask_question=simulated_loop_callback)

    pool = cf.ThreadPoolExecutor(max_workers=1)
    run_fut = pool.submit(
        tool.run,
        ToolCall(id="ask", name="ask_question", input={"questions": [
            {"prompt": "Pick one", "options": ["alpha", "beta"]},
        ]}),
    )

    # The tool thread should still be blocked -- no result available yet.
    assert not run_fut.done()

    # Simulated UI response: the WS handler's resolve_question would do
    # exactly this -- fut.set_result(answers).
    fut.set_result({"q1": "B"})

    res = run_fut.result(timeout=5.0)
    pool.shutdown(wait=True)

    assert not res.is_error
    assert "B: beta" in res.content
    assert res.metadata["answers"] == {"q1": "B"}


def main() -> int:
    print("[ask_question] normalize + run + cross-thread")
    test_normalize_auto_letters_string_options()
    test_normalize_keeps_dict_option_ids()
    test_normalize_drops_questions_with_fewer_than_two_options()
    test_run_without_callback_errors()
    test_run_with_empty_array_errors()
    test_run_accepts_single_question_dict_not_wrapped_in_list()
    test_run_renders_single_pick_in_content()
    test_run_renders_multi_pick_list_in_content()
    test_run_handles_no_answer_gracefully()
    test_run_no_answer_omits_continuation_directive()
    test_cross_thread_future_integration()
    print("  all ask_question tests passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
