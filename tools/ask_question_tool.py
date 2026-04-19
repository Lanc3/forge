"""
AskQuestionTool — model-driven multiple-choice prompts with an interactive UI.

Pattern matches how Cursor / Claude Desktop handle structured questions:
the model emits a tool call describing one or more questions, the UI renders
clickable option cards, and the user's selections are returned to the model
as the tool result so the conversation continues with the answers in hand.

Flow
----
1. Model calls ``ask_question`` with a ``questions`` array. Each question is
   ``{id, prompt, options: [{id, label} | str], allow_multiple?: bool}``.
2. The tool validates / normalizes the payload and calls an
   ``on_ask_question`` callback injected by the AgentLoop. That callback:
     - creates a ``concurrent.futures.Future`` keyed by a request_id,
     - emits a ``QUESTION_REQUEST`` AgentEvent into the loop's side-event
       queue (so the WebSocket forwards it to the UI),
     - blocks the calling (executor-thread) until the UI responds with a
       ``question_response`` frame that ``AgentLoop.resolve_question``
       flips the future with, or cancel drops us out.
3. The returned answers dict is rendered as a human-readable string so
   downstream turns (which only see ``ToolResult.content``) can reason
   about what the user picked.

Letters (A/B/C/D...) are assigned automatically when the model passes
plain-string options, matching the "A) ... B) ..." chat convention the
user wants to make interactive.
"""

from __future__ import annotations

import json
import string
from typing import Any, Callable, Iterable

from tools.tool_registry import BaseTool, ToolCall, ToolInfo, ToolResult


# Signature of the callback AgentLoop registers on the tool. It receives the
# normalized questions list and must return the answers dict; raising any
# exception is treated as "no answer" and short-circuits the tool.
AskQuestionCallback = Callable[[list[dict]], dict]


def _letter(i: int) -> str:
    """A..Z, then AA, AB, ... — more than 26 options is not realistic but
    we don't want to crash if the model goes wild."""
    if i < 26:
        return string.ascii_uppercase[i]
    # simple base-26 fallback
    out = ""
    n = i
    while True:
        out = string.ascii_uppercase[n % 26] + out
        n = n // 26 - 1
        if n < 0:
            break
    return out


def _normalize_option(opt: Any, index: int) -> dict | None:
    """Coerce an option to ``{id, label}`` form. Returns None for junk."""
    if isinstance(opt, str):
        label = opt.strip()
        if not label:
            return None
        return {"id": _letter(index), "label": label}
    if isinstance(opt, dict):
        raw_id = opt.get("id")
        label = opt.get("label") or opt.get("text") or opt.get("value") or ""
        label = str(label).strip()
        if not label:
            return None
        oid = str(raw_id).strip() if raw_id else _letter(index)
        return {"id": oid or _letter(index), "label": label}
    return None


def _normalize_questions(raw: Iterable[Any]) -> list[dict]:
    out: list[dict] = []
    for i, q in enumerate(raw or []):
        if not isinstance(q, dict):
            continue
        prompt = str(q.get("prompt") or q.get("question") or "").strip()
        if not prompt:
            continue
        qid = str(q.get("id") or f"q{i + 1}").strip() or f"q{i + 1}"
        raw_options = q.get("options") or q.get("choices") or []
        if not isinstance(raw_options, list):
            continue
        options: list[dict] = []
        for j, opt in enumerate(raw_options):
            norm = _normalize_option(opt, j)
            if norm is not None:
                options.append(norm)
        if len(options) < 2:
            # Meaningless to ask with fewer than 2 options. Skip rather than
            # crash so a partially malformed payload still renders usable
            # questions.
            continue
        out.append({
            "id":             qid,
            "prompt":         prompt,
            "options":        options,
            "allow_multiple": bool(q.get("allow_multiple", False)),
        })
    return out


_CONTINUATION_DIRECTIVE = (
    "\n\nUse these answers to continue the task now. Call the next tool you "
    "need (view/edit/write/bash/etc.) immediately — do NOT stop the turn with "
    "a bare acknowledgement. The user is waiting for the actual work to be "
    "done, not for confirmation that their answer was received."
)


def _render_answers(questions: list[dict], answers: dict) -> str:
    """Human-readable summary the model can reason over on the next turn.

    Intentionally appends a forward-momentum directive to every non-empty
    answer payload. Without this, weak instruction-followers (e.g. Gemma-4
    Q4) routinely read the tool result as "user turn complete" and end
    the turn with a bare acknowledgement, forcing the human to type
    "continue" to resume the task. The directive is a single sentence in
    the model-facing tool result only — the UI already rendered the
    user's click before this runs, so it never reaches the user.
    """
    if not answers:
        return "User did not respond (cancelled or timed out)."
    lines = ["User responded:"]
    for q in questions:
        picked = answers.get(q["id"])
        if picked is None:
            lines.append(f"- {q['prompt']}\n    (no answer)")
            continue
        label_by_id = {o["id"]: o["label"] for o in q["options"]}
        if isinstance(picked, list):
            parts = [f"{pid}: {label_by_id.get(pid, pid)}" for pid in picked]
            resolved = ", ".join(parts) if parts else "(none)"
        else:
            resolved = f"{picked}: {label_by_id.get(str(picked), picked)}"
        lines.append(f"- {q['prompt']}\n    -> {resolved}")
    return "\n".join(lines) + _CONTINUATION_DIRECTIVE


class AskQuestionTool:
    """Presents structured multiple-choice questions to the user.

    The tool blocks (in its executor thread) until the UI either sends a
    ``question_response`` WebSocket frame or the AgentLoop is cancelled.
    This is deliberate -- keeping the tool synchronous means the model's
    next turn already has the answers in its tool-result message, exactly
    like any other tool call.
    """

    def __init__(self, on_ask_question: AskQuestionCallback | None = None) -> None:
        self.on_ask_question = on_ask_question

    def info(self) -> ToolInfo:
        return ToolInfo(
            name="ask_question",
            description=(
                "Ask the user one or more multiple-choice questions and wait for "
                "their picks. You MUST use this tool for ANY discrete-choice prompt "
                "(yes/no, scope, framework pick, etc.) -- NEVER write letter-prefixed "
                "prompts like 'A) ... B) ...' or numbered lists in chat, because the "
                "UI cannot turn those into clickable buttons and the user will be "
                "forced to answer in text. Use it when you need a definitive yes/no, "
                "need to disambiguate an unclear request, or need to gather scoping "
                "info before proceeding. You may chain questions -- call the tool "
                "again after reading the first answer if subsequent questions depend "
                "on earlier picks. Avoid for free-form input (file paths, free text) "
                "-- just ask directly in chat. "
                "IMPORTANT: after the user answers, the answer is intermediate INPUT, "
                "not task completion. Immediately continue executing the task -- call "
                "the next tool you need (view/edit/write/bash/etc.). Do NOT end the "
                "turn with a bare acknowledgement like 'Got it' or 'Great choice'."
            ),
            parameters={
                "questions": {
                    "type": "array",
                    "description": (
                        "Array of question objects. Each: "
                        "{id (unique string), prompt (text shown to user), "
                        "options (array of {id, label} or plain strings — "
                        "letters A/B/C… are auto-assigned when strings), "
                        "allow_multiple (bool, default false)}."
                    ),
                    "items": {
                        "type": "object",
                        "properties": {
                            "id":     {"type": "string"},
                            "prompt": {"type": "string"},
                            "options": {
                                "type": "array",
                                "items": {
                                    "oneOf": [
                                        {"type": "string"},
                                        {
                                            "type": "object",
                                            "properties": {
                                                "id":    {"type": "string"},
                                                "label": {"type": "string"},
                                            },
                                        },
                                    ],
                                },
                            },
                            "allow_multiple": {"type": "boolean"},
                        },
                        "required": ["prompt", "options"],
                    },
                },
            },
            required=["questions"],
        )

    def run(self, call: ToolCall) -> ToolResult:
        if self.on_ask_question is None:
            return ToolResult(
                content=(
                    "ask_question is not wired up in this session "
                    "(no UI is listening). Ask the question in plain chat instead."
                ),
                is_error=True,
            )

        raw = call.parsed_input().get("questions")
        # Accept a single question object as a convenience — the Q4 model
        # sometimes forgets to wrap its one-question payload in a list.
        if isinstance(raw, dict):
            raw = [raw]
        if not isinstance(raw, list) or not raw:
            return ToolResult(
                content="ask_question requires a non-empty 'questions' array.",
                is_error=True,
            )

        questions = _normalize_questions(raw)
        if not questions:
            return ToolResult(
                content=(
                    "ask_question: no valid questions after normalization. "
                    "Each needs a non-empty prompt and >= 2 options."
                ),
                is_error=True,
            )

        try:
            answers = self.on_ask_question(questions) or {}
        except Exception as e:
            return ToolResult(
                content=f"ask_question failed while waiting for UI: {e}",
                is_error=True,
            )

        content = _render_answers(questions, answers)
        return ToolResult(
            content=content,
            metadata={
                "answers":   answers,
                "questions": questions,
                # Store a JSON blob so the UI can re-hydrate past tool
                # results with the original choice context if it wants.
                "payload":   json.dumps(
                    {"questions": questions, "answers": answers},
                    ensure_ascii=False,
                ),
            },
        )
