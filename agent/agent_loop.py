"""
AgentLoop — the core agentic harness engine.

Pattern: opencode's processGeneration() ported to Python.
- Infinite tool-call loop: call model → execute tools → append results → repeat
- Breaks only when model returns a non-tool finish reason
- Emits NDJSON events to a queue consumed by the WebSocket layer
- Hard cancel via asyncio.Event
"""

from __future__ import annotations

import asyncio
import concurrent.futures as _cf
import json
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, AsyncIterator

from agent.inference_profiles import InferenceProfile, GEMMA4_CODER
from agent.llm_bridge import LlmBridge, LlmError
from agent.modes import Mode, is_write_allowed, is_bash_allowed
from tools.tool_registry import ToolRegistry, ToolCall, ToolResult
from tools.permission_gate import PermissionGate, PermissionDecision


# ---------------------------------------------------------------------------
# Event types — these become NDJSON frames on the WebSocket
# ---------------------------------------------------------------------------

class EventType(str, Enum):
    CONTENT_DELTA      = "content_delta"
    THINKING_DELTA     = "thinking_delta"
    TOOL_START         = "tool_start"
    TOOL_STREAM        = "tool_stream"       # stdout/stderr line during tool run
    TOOL_RESULT        = "tool_result"
    PERMISSION_REQUEST = "permission_request"
    PERMISSION_GRANTED = "permission_granted"
    PERMISSION_DENIED  = "permission_denied"
    # Interactive multiple-choice prompts driven by the ask_question tool.
    # The UI receives QUESTION_REQUEST, renders clickable option cards, and
    # posts a question_response frame on the WebSocket; the loop resolves
    # a pending concurrent.futures.Future so the (blocked) tool thread
    # returns the answers to the model as its tool result.
    QUESTION_REQUEST   = "question_request"
    QUESTION_ANSWERED  = "question_answered"
    TURN_COMPLETE      = "turn_complete"
    TURN_START         = "turn_start"
    SUMMARIZING        = "summarizing"
    ERROR              = "error"
    TOKEN_USAGE        = "token_usage"
    TODOS_UPDATE       = "todos_update"
    MODE_CHANGE        = "mode_change"
    SESSION_STATE      = "session_state"
    # Sub-agent lifecycle events (bubbled up from a child AgentLoop so the
    # UI can show nested activity instead of a dead spinner while the
    # sub-agent is working).
    SUB_AGENT_TURN_START   = "sub_agent_turn_start"
    SUB_AGENT_TOOL_START   = "sub_agent_tool_start"
    SUB_AGENT_TOKEN_USAGE  = "sub_agent_token_usage"
    SUB_AGENT_COMPLETE     = "sub_agent_complete"
    # LlmSupervisor lifecycle (broadcast so the UI can show model state).
    MODEL_LOADING          = "model_loading"
    MODEL_READY            = "model_ready"
    MODEL_CRASHED          = "model_crashed"
    MODEL_RESPAWNING       = "model_respawning"


@dataclass
class AgentEvent:
    type: EventType
    data: dict[str, Any] = field(default_factory=dict)
    session_id: str = ""
    timestamp: float = field(default_factory=time.time)

    def to_ndjson(self) -> str:
        return json.dumps({
            "type": self.type.value,
            "session_id": self.session_id,
            "timestamp": self.timestamp,
            **self.data,
        })


# ---------------------------------------------------------------------------
# Message history types
# ---------------------------------------------------------------------------

class Role(str, Enum):
    SYSTEM    = "system"
    USER      = "user"
    ASSISTANT = "assistant"
    TOOL      = "tool"


@dataclass
class Message:
    role: Role
    content: str
    tool_calls: list[dict] = field(default_factory=list)
    tool_results: list[dict] = field(default_factory=list)
    message_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    created_at: float = field(default_factory=time.time)

    def to_llm_dict(self) -> dict:
        """Convert to llama_cpp / OpenAI chat format (tool_calls need nested function)."""
        d: dict[str, Any] = {"role": self.role.value, "content": self.content}
        if self.tool_calls:
            oai_calls: list[dict[str, Any]] = []
            for tc in self.tool_calls:
                tid = str(tc.get("id", ""))
                name = str(tc.get("name", ""))
                inp = tc.get("input", {})
                if isinstance(inp, str):
                    args = inp
                else:
                    args = json.dumps(inp, ensure_ascii=False)
                oai_calls.append({
                    "id": tid,
                    "type": "function",
                    "function": {
                        "name": name,
                        "arguments": args,
                    },
                })
            d["tool_calls"] = oai_calls
        return d


class FinishReason(str, Enum):
    TOOL_USE   = "tool_use"
    END_TURN   = "end_turn"
    CANCELLED  = "cancelled"
    ERROR      = "error"
    MAX_TOKENS = "max_tokens"


# ---------------------------------------------------------------------------
# Session state
# ---------------------------------------------------------------------------

@dataclass
class TodoItem:
    id: str
    content: str
    status: str = "pending"   # pending | in_progress | completed | cancelled
    created_at: float = field(default_factory=time.time)


@dataclass
class Session:
    session_id: str
    project_root: Path
    history: list[Message] = field(default_factory=list)
    summary_message_id: str | None = None
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    created_at: float = field(default_factory=time.time)
    mode: Mode = Mode.AGENT
    profile_name: str = "gemma4_coder"
    todos: list[TodoItem] = field(default_factory=list)
    title: str = ""  # first user message, for the history picker
    # Calibrated chars-per-token ratio, updated via EMA each turn using the
    # llama.cpp-reported usage.prompt_tokens. Starts at the crude 4.0 default
    # and converges to reality within a few turns, so our char-based budget
    # estimates (history_tokens, prompt composition) track the real token count.
    calib_chars_per_token: float = 4.0


# ---------------------------------------------------------------------------
# AgentLoop
# ---------------------------------------------------------------------------

class AgentLoop:
    """
    The core loop. Usage:
        loop = AgentLoop(session, registry, gate, llm_bridge)
        async for event in loop.run("fix the bug in auth.py"):
            ws.send(event.to_ndjson())
    """

    # History token budget (tokens, not chars — approximated at 4 chars/token)
    HISTORY_TOKEN_BUDGET = 24_000
    SUMMARIZE_THRESHOLD  = 18_000   # trigger summarizer when history hits this

    def __init__(
        self,
        session: Session,
        registry: ToolRegistry,
        gate: PermissionGate,
        llm: LlmBridge,
        profile: InferenceProfile = GEMMA4_CODER,
    ) -> None:
        self.session  = session
        self.registry = registry
        self.gate     = gate
        self.llm      = llm
        self.profile  = profile
        self._cancel  = asyncio.Event()
        self._pending_permissions: dict[str, asyncio.Future] = {}
        # ask_question futures live on a threadpool-safe primitive because
        # the tool blocks inside a run_in_executor() worker thread; setting
        # the result from the WS handler (asyncio thread) must be safe
        # without hopping back through the event loop.
        self._pending_questions: dict[str, _cf.Future] = {}
        # Async side-channel for events pushed from worker threads (tool
        # streaming output, todos updates, MCP stderr) — drained by the loop.
        self._side_events: asyncio.Queue[AgentEvent] | None = None
        # Must not be named `_loop` — that shadows the `_loop()` async method below.
        self._event_loop: asyncio.AbstractEventLoop | None = None
        self._active_tool_call_id: str | None = None
        # Auto-continue bookkeeping for ask_question: when the previous
        # iteration executed an ask_question tool call, the model often
        # (especially Q4 Gemma) treats the returned answer as task completion
        # and emits a bare acknowledgement with no tool calls -- stranding the
        # user, who then has to type "continue" manually. We inject ONE
        # synthetic nudge in that situation so the loop keeps going. The flag
        # is raised when tool_calls contains ask_question, and consumed on
        # the very next iteration. Capped at one auto-continue per round so
        # a stubbornly silent model still ends the turn instead of looping.
        self._just_answered_question: bool = False
        self._auto_continue_used: bool = False

    # --- Context-engineering knobs (Phase B plumbing) ------------------
    #
    # These are read fresh from api.settings_store at the start of each turn
    # so the UI can change them mid-session without a reconnect. They default
    # to zero/false so AgentLoop behaves identically to today when no project
    # has customized settings.

    def _settings(self):
        try:
            from api.settings_store import load_settings
            return load_settings(self.session.project_root)
        except Exception:
            return None

    def _tool_result_max_chars(self) -> int:
        s = self._settings()
        return int(getattr(s, "tool_result_max_chars", 0) or 0) if s else 0

    def _protect_last_k(self) -> int:
        s = self._settings()
        return int(getattr(s, "protect_last_k", 0) or 0) if s else 0

    def _auto_compact(self) -> bool:
        s = self._settings()
        return bool(getattr(s, "auto_compact", True)) if s else True

    # Called by tool callbacks (executed in worker threads)
    def emit_tool_line(self, stream: str, line: str) -> None:
        if self._event_loop is None or self._side_events is None:
            return
        call_id = self._active_tool_call_id or ""
        ev = AgentEvent(
            type=EventType.TOOL_STREAM,
            session_id=self.session.session_id,
            data={"tool_call_id": call_id, "stream": stream, "line": line},
        )
        self._event_loop.call_soon_threadsafe(self._side_events.put_nowait, ev)

    def emit_sub_agent_event(self, event_type: EventType, data: dict) -> None:
        """Forward a whitelisted child-loop event into the parent's stream.

        Called from SubAgentTool while the child AgentLoop is running.
        Every emission is stamped with parent_tool_call_id so the UI can
        render nested activity pills under the sub_agent tool row.
        """
        if self._event_loop is None or self._side_events is None:
            return
        payload = dict(data)
        payload["parent_tool_call_id"] = self._active_tool_call_id or ""
        ev = AgentEvent(
            type=event_type,
            session_id=self.session.session_id,
            data=payload,
        )
        self._event_loop.call_soon_threadsafe(self._side_events.put_nowait, ev)

    def emit_todos(self, payload: dict) -> None:
        """Called from todo_write tool (worker thread)."""
        items = payload.get("items", []) if isinstance(payload, dict) else payload
        merge = bool(payload.get("merge", False)) if isinstance(payload, dict) else False

        # Apply to session (thread-safe enough for our use)
        from agent.agent_loop import TodoItem  # local import to avoid cycle on reload
        if merge:
            by_id = {t.id: t for t in self.session.todos}
            for t in items:
                by_id[t["id"]] = TodoItem(
                    id=t["id"], content=t["content"], status=t["status"],
                )
            self.session.todos = list(by_id.values())
        else:
            self.session.todos = [
                TodoItem(id=t["id"], content=t["content"], status=t["status"])
                for t in items
            ]

        if self._event_loop is None or self._side_events is None:
            return
        ev = AgentEvent(
            type=EventType.TODOS_UPDATE,
            session_id=self.session.session_id,
            data={"todos": [
                {"id": t.id, "content": t.content, "status": t.status}
                for t in self.session.todos
            ]},
        )
        self._event_loop.call_soon_threadsafe(self._side_events.put_nowait, ev)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def cancel(self) -> None:
        """Signal the loop to stop after the current tool finishes.

        Also asks the LlmBridge to cancel the in-flight completion belonging
        to this session, so mid-generation Esc stops at the next token
        instead of running all the way to max_tokens.
        """
        self._cancel.set()
        try:
            cancel_fn = getattr(self.llm, "cancel_current", None)
            if callable(cancel_fn):
                cancel_fn(self.session.session_id)
        except Exception:
            pass
        # Release anything blocked in ask_question so the tool thread
        # completes and the loop can observe the cancel flag.
        for fut in list(self._pending_questions.values()):
            if not fut.done():
                try:
                    fut.set_result({})
                except Exception:
                    pass
        self._pending_questions.clear()

    # ------------------------------------------------------------------
    # ask_question plumbing
    # ------------------------------------------------------------------

    def request_question_sync(self, questions: list[dict]) -> dict:
        """Block the calling (worker) thread until the UI answers.

        Invoked by ``AskQuestionTool.run`` via the ``on_ask_question``
        callback registered in ``with_default_tools``. Pushes a
        QUESTION_REQUEST event into the side-event queue (so the WebSocket
        forwards it) and waits on a thread-safe future which
        ``resolve_question`` sets from the asyncio handler.
        """
        if self._event_loop is None or self._side_events is None:
            return {}

        request_id = str(uuid.uuid4())
        fut: _cf.Future = _cf.Future()
        self._pending_questions[request_id] = fut

        ev = AgentEvent(
            type=EventType.QUESTION_REQUEST,
            session_id=self.session.session_id,
            data={
                "request_id":   request_id,
                "tool_call_id": self._active_tool_call_id or "",
                "questions":    questions,
            },
        )
        self._event_loop.call_soon_threadsafe(self._side_events.put_nowait, ev)

        try:
            # Long but finite — cheaper than hanging the worker forever if
            # the websocket dies while awaiting a click. Cancel.set() also
            # resolves the future, so this typically returns in < 1s.
            return fut.result(timeout=600.0) or {}
        except _cf.TimeoutError:
            return {}
        except Exception:
            return {}
        finally:
            self._pending_questions.pop(request_id, None)

    async def resolve_question(
        self, request_id: str, answers: dict | None,
    ) -> None:
        """WS handler calls this when a ``question_response`` frame arrives."""
        fut = self._pending_questions.get(request_id)
        if fut is None or fut.done():
            return
        try:
            fut.set_result(answers or {})
        except Exception:
            pass
        # Let the UI know the answer was accepted (useful for dismissing
        # the inline card in case the model stalls before running the tool
        # result round-trip).
        if self._event_loop is not None and self._side_events is not None:
            ev = AgentEvent(
                type=EventType.QUESTION_ANSWERED,
                session_id=self.session.session_id,
                data={"request_id": request_id, "answers": answers or {}},
            )
            self._event_loop.call_soon_threadsafe(
                self._side_events.put_nowait, ev,
            )

    def is_busy(self) -> bool:
        return not self._cancel.is_set() and bool(self.session.history)

    async def resolve_permission(self, request_id: str, granted: bool) -> None:
        """Called by the WebSocket layer when the user approves/denies a bash call."""
        fut = self._pending_permissions.get(request_id)
        if fut and not fut.done():
            fut.set_result(granted)

    async def run(
        self,
        user_message: str,
        system_prompt: str = "",
    ) -> AsyncIterator[AgentEvent]:
        """
        Async generator — yields AgentEvents.
        Runs the full tool-call loop until end_turn or cancel.
        """
        self._cancel.clear()
        self._event_loop = asyncio.get_event_loop()
        self._side_events = asyncio.Queue()
        # Reset per-turn auto-continue state so each user request gets a
        # fresh one-shot budget for the ask_question nudge.
        self._just_answered_question = False
        self._auto_continue_used = False
        sid = self.session.session_id

        # Fire `sessionStart` hooks once per turn (first turn of a session is
        # the cheapest place; guarded with `_hooks_session_started` so repeat
        # turns don't re-fire). Non-blocking.
        if not getattr(self, "_hooks_session_started", False):
            try:
                from agent.hooks import run_hook as _run_hook
                _run_hook(
                    self.session.project_root,
                    "sessionStart",
                    {"session_id": sid},
                )
            except Exception:
                pass
            self._hooks_session_started = True

        # Build and store user message
        user_msg = Message(role=Role.USER, content=user_message)
        self.session.history.append(user_msg)
        if not self.session.title and user_message:
            self.session.title = user_message.strip().splitlines()[0][:80]

        yield AgentEvent(
            type=EventType.TURN_START,
            session_id=sid,
            data={"mode": getattr(self.session.mode, "value", "agent")},
        )

        # Check if we should summarize before this turn.
        # Honor settings.auto_compact (default True). When disabled, the user
        # is expected to run /compact manually.
        if self._auto_compact() and self._history_tokens() > self.SUMMARIZE_THRESHOLD:
            async for event in self._summarize(sid):
                yield event

        try:
            async for event in self._loop(system_prompt, sid):
                yield event
        except asyncio.CancelledError:
            yield AgentEvent(
                type=EventType.TURN_COMPLETE,
                session_id=sid,
                data={"finish_reason": FinishReason.CANCELLED.value},
            )

    # ------------------------------------------------------------------
    # Internal loop
    # ------------------------------------------------------------------

    async def _loop(
        self, system_prompt: str, sid: str
    ) -> AsyncIterator[AgentEvent]:
        """The infinite tool-call loop."""
        while True:
            if self._cancel.is_set():
                yield AgentEvent(
                    type=EventType.TURN_COMPLETE,
                    session_id=sid,
                    data={"finish_reason": FinishReason.CANCELLED.value},
                )
                return

            # Build message list for LLM (tool defs added below via bridge)
            messages = self._build_messages(system_prompt)
            pre_call_chars = self._messages_char_total(messages)
            from agent.modes import allowed_tools
            allowed = allowed_tools(
                self.session.mode, self.registry.names(),
            )
            tools = self.registry.infos_filtered(allowed)

            # Stream tokens via a thread-safe queue so we can yield them.
            token_queue: asyncio.Queue = asyncio.Queue()
            loop = asyncio.get_event_loop()

            def _on_token(piece: str, kind: str) -> None:
                loop.call_soon_threadsafe(token_queue.put_nowait, ("token", kind, piece))

            def _blocking_call() -> dict:
                try:
                    out = self.llm.complete(
                        messages, self.profile,
                        tools=tools, on_token=_on_token,
                        session_id=self.session.session_id,
                    )
                    loop.call_soon_threadsafe(token_queue.put_nowait, ("result", None, out))
                except Exception as e:
                    loop.call_soon_threadsafe(token_queue.put_nowait, ("error", None, str(e)))

            exec_fut = loop.run_in_executor(None, _blocking_call)

            response: dict | None = None
            error: str | None = None

            while True:
                kind, sub, data = await token_queue.get()
                if kind == "token":
                    if sub == "thinking":
                        yield AgentEvent(
                            type=EventType.THINKING_DELTA,
                            session_id=sid,
                            data={"content": data},
                        )
                    else:
                        yield AgentEvent(
                            type=EventType.CONTENT_DELTA,
                            session_id=sid,
                            data={"content": data},
                        )
                elif kind == "result":
                    response = data
                    break
                elif kind == "error":
                    error = data
                    break

            # Ensure the executor future is finished
            try:
                await exec_fut
            except Exception:
                pass

            if error or response is None:
                yield AgentEvent(
                    type=EventType.ERROR,
                    session_id=sid,
                    data={"error": error or "empty response"},
                )
                return

            content    = response.get("content", "")
            thinking   = response.get("thinking", "")
            tool_calls = response.get("tool_calls", [])
            finish     = response.get("finish_reason", "end_turn")
            tc_parse_failed = bool(response.get("tool_call_parse_failed"))

            # Emit token usage
            u = response.get("usage", {}) or {}
            prompt_toks     = int(u.get("prompt_tokens", 0) or 0)
            completion_toks = int(u.get("completion_tokens", 0) or 0)
            self.session.total_input_tokens  += prompt_toks
            self.session.total_output_tokens += completion_toks

            # Calibrate chars-per-token from this turn's observed usage, then
            # compute composition breakdown so the UI can show where context
            # is going (and later phases can trigger targeted pruning).
            self._update_calibration(pre_call_chars, prompt_toks)
            comp = self._prompt_component_sizes(system_prompt)
            yield AgentEvent(
                type=EventType.TOKEN_USAGE,
                session_id=sid,
                data={
                    "input_tokens":   prompt_toks,
                    "output_tokens":  completion_toks,
                    "total_input":    self.session.total_input_tokens,
                    "total_output":   self.session.total_output_tokens,
                    "history_tokens": self._history_tokens(),
                    # Rich composition (new) — optional fields the UI may render.
                    "system_tokens":       comp["system"],
                    "rag_tokens":          comp["rag"],
                    "history_only_tokens": comp["history"],
                    "tool_result_tokens":  comp["tool_results"],
                    "estimated_prompt_tokens": comp["total"],
                    "chars_per_token":     round(self._chars_per_token(), 3),
                },
            )

            # Store assistant message (thinking is kept out of persisted history
            # to save tokens on subsequent turns — the UI already rendered it)
            assistant_msg = Message(
                role=Role.ASSISTANT,
                content=content,
                tool_calls=tool_calls,
            )
            self.session.history.append(assistant_msg)

            # No tool calls → done. But first, if the model tried to call a
            # tool and we couldn't parse any variant, surface that to the
            # user instead of silently ending the turn. Otherwise the agent
            # looks like it "chose not to" edit files when really its
            # output was malformed.
            if finish != "tool_use" or not tool_calls:
                if tc_parse_failed:
                    yield AgentEvent(
                        type=EventType.ERROR,
                        session_id=sid,
                        data={
                            "error": (
                                "Model emitted a tool-call attempt that could not "
                                "be parsed. No tool was executed. This is usually "
                                "a Gemma-4 Q4 formatting hiccup — try rephrasing "
                                "the request or lowering temperature."
                            ),
                            "kind": "tool_call_parse_failed",
                            # Full raw is logged to .forge/tool_call_failures.log;
                            # the UI excerpt is large enough to usually contain
                            # the whole tool-call attempt but capped so we don't
                            # blow up the websocket frame on huge pages.
                            "raw_excerpt": (response.get("raw_content", "") or "")[:4000],
                        },
                    )

                # Auto-continue safety net: the previous iteration ran
                # ask_question and the model responded with a bare ack
                # (no tool_calls). Inject ONE synthetic nudge as a tool
                # message so the model is re-invoked with explicit
                # instructions to continue the task. Capped at one per
                # turn -- if the second pass also stalls, treat the turn
                # as genuinely done.
                if (
                    self._just_answered_question
                    and not self._auto_continue_used
                    and not tc_parse_failed
                    and not self._cancel.is_set()
                ):
                    self._just_answered_question = False
                    self._auto_continue_used = True
                    nudge = Message(
                        role=Role.USER,
                        content=(
                            "[system] You just received an ask_question answer. "
                            "That is intermediate input, not task completion. "
                            "Continue the original task NOW by calling the next "
                            "tool you need (view/edit/write/bash/etc.). If the "
                            "task is genuinely complete, summarize what you "
                            "actually executed — do not end the turn on a bare "
                            "acknowledgement of the answer."
                        ),
                    )
                    self.session.history.append(nudge)
                    continue

                yield AgentEvent(
                    type=EventType.TURN_COMPLETE,
                    session_id=sid,
                    data={"finish_reason": finish, "content": content},
                )
                return

            # Consumed: this iteration produced real tool calls, so any
            # ask_question auto-continue budget from a prior iteration is
            # moot. We'll re-raise the flag below if ask_question is in
            # the current batch.
            self._just_answered_question = False

            # Execute tool calls, collect results
            tool_results = []
            for tc in tool_calls:
                if self._cancel.is_set():
                    break

                tc_id = tc.get("id", str(uuid.uuid4()))
                tc_in = tc.get("input", {}) or {}
                inp = dict(tc_in) if isinstance(tc_in, dict) else {}
                if tc.get("name") == "bash":
                    inp["session_id"] = sid
                    inp["tool_call_id"] = tc_id
                tool_call = ToolCall(
                    id=tc_id,
                    name=tc.get("name", ""),
                    input=inp,
                )

                yield AgentEvent(
                    type=EventType.TOOL_START,
                    session_id=sid,
                    data={
                        "tool_call_id": tool_call.id,
                        "tool_name":    tool_call.name,
                        "tool_input":   tool_call.input,
                    },
                )

                # Run through permission gate — may block for user approval
                async for perm_event in self._check_permission(tool_call, sid):
                    yield perm_event
                    if perm_event.type == EventType.PERMISSION_DENIED:
                        tool_results.append({
                            "tool_call_id": tool_call.id,
                            "content": "Permission denied by user.",
                            "is_error": True,
                        })
                        continue

                # Execute tool — drain side events (bash lines, todo updates)
                # while it runs.
                self._active_tool_call_id = tool_call.id
                exec_fut = asyncio.get_event_loop().run_in_executor(
                    None,
                    lambda tc=tool_call: self.registry.run(tc),
                )
                result: ToolResult | None = None
                while True:
                    done = exec_fut.done()
                    # drain any pending side events without blocking long
                    while self._side_events and not self._side_events.empty():
                        try:
                            yield self._side_events.get_nowait()
                        except asyncio.QueueEmpty:
                            break
                    if done:
                        result = exec_fut.result()
                        break
                    try:
                        ev = await asyncio.wait_for(
                            self._side_events.get(), timeout=0.1,
                        )
                        yield ev
                    except asyncio.TimeoutError:
                        continue
                self._active_tool_call_id = None
                assert result is not None

                yield AgentEvent(
                    type=EventType.TOOL_RESULT,
                    session_id=sid,
                    data={
                        "tool_call_id": tool_call.id,
                        "tool_name":    tool_call.name,
                        "content":      result.content,
                        "is_error":     result.is_error,
                        "metadata":     result.metadata,
                    },
                )

                tool_results.append({
                    "tool_call_id": tool_call.id,
                    "content":      result.content,
                    "is_error":     result.is_error,
                })

            # Append tool results as a tool message and loop again.
            # Soft-trim (Phase B) runs against the copy we persist to history:
            # the UI already received the full content in the TOOL_RESULT event
            # above, so trimming here only affects what the model re-reads on
            # subsequent turns — it cannot hide information from the user.
            self._apply_soft_trim_to_tool_results(tool_results)
            tool_msg = Message(
                role=Role.TOOL,
                content="",
                tool_results=tool_results,
            )
            self.session.history.append(tool_msg)

            # Raise the ask_question flag if any call in this round was
            # ask_question. Consumed by the end-of-turn check on the NEXT
            # iteration (see above) so a silent-ack response still yields
            # one auto-continue nudge.
            if any(
                str(tc.get("name", "")).lower() == "ask_question"
                for tc in tool_calls
            ):
                self._just_answered_question = True
            # → loop back to model call

    # ------------------------------------------------------------------
    # Permission gate
    # ------------------------------------------------------------------

    async def _check_permission(
        self, tool_call: ToolCall, sid: str
    ) -> AsyncIterator[AgentEvent]:
        decision = self.gate.check(tool_call)
        if decision == PermissionDecision.ALLOW:
            return
        if decision == PermissionDecision.DENY:
            yield AgentEvent(
                type=EventType.PERMISSION_DENIED,
                session_id=sid,
                data={"tool_call_id": tool_call.id, "tool_name": tool_call.name},
            )
            return

        # PROMPT — block and wait for UI response
        request_id = str(uuid.uuid4())
        fut: asyncio.Future = asyncio.get_event_loop().create_future()
        self._pending_permissions[request_id] = fut

        yield AgentEvent(
            type=EventType.PERMISSION_REQUEST,
            session_id=sid,
            data={
                "request_id":   request_id,
                "tool_call_id": tool_call.id,
                "tool_name":    tool_call.name,
                "tool_input":   tool_call.input,
            },
        )

        try:
            granted = await asyncio.wait_for(fut, timeout=120.0)
        except asyncio.TimeoutError:
            granted = False
        finally:
            self._pending_permissions.pop(request_id, None)

        if granted:
            yield AgentEvent(
                type=EventType.PERMISSION_GRANTED,
                session_id=sid,
                data={"request_id": request_id, "tool_call_id": tool_call.id},
            )
        else:
            yield AgentEvent(
                type=EventType.PERMISSION_DENIED,
                session_id=sid,
                data={"request_id": request_id, "tool_call_id": tool_call.id},
            )

    # ------------------------------------------------------------------
    # Summarization (Phase 4 — stub wired in now, implemented later)
    # ------------------------------------------------------------------

    def _split_history_for_summarize(self, history: list["Message"]) -> tuple[list["Message"], list["Message"]]:
        """
        Return (to_summarize, to_preserve) split of history based on
        settings.protect_last_k. A 'turn' here is a user message — we keep
        everything from the K-th most recent user message onward verbatim.

        When K <= 0 (legacy default), to_preserve is empty → replace-all
        behavior matches the original opencode-derived implementation.
        """
        k = self._protect_last_k()
        if k <= 0 or not history:
            return history[:], []

        # Find indices of user messages; the K-th from the end marks the cut.
        user_indices = [i for i, m in enumerate(history) if m.role == Role.USER]
        if len(user_indices) <= k:
            # Nothing old enough to summarize; leave untouched.
            return [], history[:]
        cut = user_indices[-k]
        return history[:cut], history[cut:]

    async def _summarize(self, sid: str, preserve: str | None = None) -> AsyncIterator[AgentEvent]:
        """
        Compact prior history into a summary message while keeping the last
        protect_last_k user turns verbatim. Accepts an optional preservation
        hint (Claude Code `/compact preserve X` pattern).
        """
        yield AgentEvent(
            type=EventType.SUMMARIZING,
            session_id=sid,
            data={"progress": "History approaching limit — summarizing..."},
        )

        # Fire `preCompact` hooks (non-blocking).
        try:
            from agent.hooks import run_hook as _run_hook
            _run_hook(
                self.session.project_root,
                "preCompact",
                {"session_id": sid},
            )
        except Exception:
            pass

        to_summarize, to_preserve = self._split_history_for_summarize(self.session.history)
        if not to_summarize:
            # Nothing to do — keep recent turns, skip the LLM call entirely.
            yield AgentEvent(
                type=EventType.SUMMARIZING,
                session_id=sid,
                data={"progress": "Nothing old enough to summarize.", "done": True},
            )
            return

        from summarizer.summarizer import Summarizer
        summarizer = Summarizer(self.llm)
        summary_text = await asyncio.get_event_loop().run_in_executor(
            None,
            lambda: summarizer.summarize(to_summarize, preserve=preserve),
        )

        # Rebuild history as: [summary_msg, ...preserved_tail]. The protected
        # tail keeps tool results, assistant thinking, and user context fresh
        # so the model doesn't lose the thread of what it was just doing.
        summary_msg = Message(role=Role.ASSISTANT, content=summary_text)
        self.session.history = [summary_msg] + to_preserve
        self.session.summary_message_id = summary_msg.message_id

        yield AgentEvent(
            type=EventType.SUMMARIZING,
            session_id=sid,
            data={
                "progress": "Summary complete.",
                "done": True,
                "summarized_messages": len(to_summarize),
                "preserved_messages":  len(to_preserve),
            },
        )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _build_messages(self, system_prompt: str) -> list[dict]:
        """
        Assembles the message list for the LLM.
        Slices history from summary_message_id if one exists.

        Phase B: when settings.protect_last_k > 0, TOOL messages older than
        the last K rounds have their bodies replaced with a placeholder so
        the model knows the call happened but the content was dropped. This
        is the "tool result clearing" pattern used by Claude Code / OpenClaw:
        it recovers the most compressible slice of context cheaply without
        paying for a full summarize pass.
        """
        msgs = []
        if system_prompt:
            msgs.append({"role": "system", "content": system_prompt})

        history = self.session.history
        offset = 0
        if self.session.summary_message_id:
            for i, m in enumerate(history):
                if m.message_id == self.session.summary_message_id:
                    offset = i
                    history = history[i:]
                    break

        for idx, m in enumerate(history):
            if m.role == Role.TOOL:
                absolute_idx = idx + offset
                clear = self._should_hard_clear(self.session.history, absolute_idx)
                for tr in m.tool_results:
                    content = tr["content"]
                    if clear:
                        content = self._hard_clear_placeholder(
                            self.session.history, absolute_idx,
                        )
                    msgs.append({
                        "role": "tool",
                        "tool_call_id": tr["tool_call_id"],
                        "content": content,
                    })
            else:
                msgs.append(m.to_llm_dict())

        return msgs

    # ------------------------------------------------------------------
    # Token accounting
    # ------------------------------------------------------------------
    #
    # These are intentionally char-based approximations. The llama.cpp worker
    # is a short-lived subprocess (see gemma4_backend/app/llm/worker.py) so we
    # cannot cheaply call its tokenizer from here. Instead we:
    #   1. Count characters exactly (including tool_results — see bug fix note
    #      below) for every component of the rendered prompt.
    #   2. Divide by Session.calib_chars_per_token, which is an EMA of
    #      observed chars / prompt_tokens from llama.cpp usage reports.
    # Net result: estimates converge to reality within a few turns regardless
    # of the tokenizer in use, and remain accurate across language mixes.

    _HARD_MIN_CPT = 2.5   # floor so a pathological short-token run can't
    _HARD_MAX_CPT = 6.0   # push the ratio out of plausible bounds

    def _chars_per_token(self) -> float:
        cpt = getattr(self.session, "calib_chars_per_token", 4.0) or 4.0
        return max(self._HARD_MIN_CPT, min(self._HARD_MAX_CPT, float(cpt)))

    def _chars_to_tokens(self, chars: int) -> int:
        return int(chars / self._chars_per_token())

    @staticmethod
    def _tool_call_chars(tool_calls: list[dict]) -> int:
        """Size of serialized tool_calls attached to an assistant message."""
        if not tool_calls:
            return 0
        return sum(len(json.dumps(tc, ensure_ascii=False)) for tc in tool_calls)

    @staticmethod
    def _tool_result_chars(tool_results: list[dict]) -> int:
        """Size of all tool_result content strings on a TOOL message."""
        if not tool_results:
            return 0
        total = 0
        for tr in tool_results:
            c = tr.get("content", "")
            if isinstance(c, str):
                total += len(c)
            else:
                total += len(json.dumps(c, ensure_ascii=False))
        return total

    def _history_char_breakdown(self) -> dict[str, int]:
        """
        Exact char counts across session history, split by component.

        Previously this undercounted tool-heavy sessions badly: TOOL messages
        are appended with content="" (see `_loop`) and the payload lives on
        `Message.tool_results[*].content`. The old estimator summed only
        `m.content` + `tool_calls`, so thousands of chars of grep/view output
        were invisible — which is exactly the case where we most want
        compaction to fire. `_history_tokens` now derives from this helper.
        """
        content_chars = 0       # user/assistant content
        tool_call_chars = 0     # serialized assistant tool_calls
        tool_result_chars = 0   # all TOOL message bodies

        for m in self.session.history:
            if m.role == Role.TOOL:
                tool_result_chars += self._tool_result_chars(m.tool_results)
            else:
                content_chars += len(m.content or "")
                tool_call_chars += self._tool_call_chars(m.tool_calls)

        return {
            "content_chars":      content_chars,
            "tool_call_chars":    tool_call_chars,
            "tool_result_chars":  tool_result_chars,
            "total_chars":        content_chars + tool_call_chars + tool_result_chars,
        }

    def _history_tokens(self) -> int:
        """Calibrated token estimate for everything in session.history."""
        return self._chars_to_tokens(self._history_char_breakdown()["total_chars"])

    # --- Prompt composition (what actually gets sent this turn) --------

    _RAG_MARKER = "## Retrieved code context"

    def _split_system_prompt(self, system_prompt: str) -> tuple[int, int]:
        """
        Return (system_chars, rag_chars) for the assembled system prompt.

        PromptAssembler emits retrieved chunks under a '## Retrieved code
        context' heading; everything above that marker is the stable system
        (mode prompt + rules + memories + skills + todos). Splitting on the
        marker is robust enough — the heading is a deliberate literal in
        chunker/prompt_assembler.py — and it keeps the helper fully decoupled
        from the assembler (the loop never imports it).
        """
        if not system_prompt:
            return 0, 0
        idx = system_prompt.find(self._RAG_MARKER)
        if idx < 0:
            return len(system_prompt), 0
        return idx, len(system_prompt) - idx

    def _prompt_component_sizes(self, system_prompt: str) -> dict[str, int]:
        """
        Token estimates for each component of the prompt we're about to send.

        Returns keys: system, rag, history, tool_results, total. `history`
        excludes tool_result bodies so TokenBar can display them separately —
        tool results are the most compressible slice and the first target of
        the Phase B pruning cascade.
        """
        sys_chars, rag_chars = self._split_system_prompt(system_prompt)
        br = self._history_char_breakdown()
        history_chars = br["content_chars"] + br["tool_call_chars"]
        tool_result_chars = br["tool_result_chars"]
        cpt = self._chars_per_token()
        return {
            "system":       int(sys_chars / cpt),
            "rag":          int(rag_chars / cpt),
            "history":      int(history_chars / cpt),
            "tool_results": int(tool_result_chars / cpt),
            "total": int((sys_chars + rag_chars + history_chars + tool_result_chars) / cpt),
        }

    # --- Pruning cascade helpers (Phase B) -----------------------------

    @staticmethod
    def _soft_trim(text: str, max_chars: int) -> str:
        """
        Head+tail preserving truncation with a structured middle marker.

        The marker is intentionally model-legible ("re-run with narrower args"
        nudges the model toward view(start_line,end_line) / grep filters)
        without polluting retrieval or breaking code fences visibly.
        """
        if max_chars <= 0 or len(text) <= max_chars:
            return text
        half = max(256, max_chars // 2)  # give both sides meaningful context
        head_n = half
        tail_n = max_chars - head_n
        dropped = len(text) - max_chars
        return (
            text[:head_n]
            + f"\n... [truncated {dropped:,} chars; "
              f"re-run the tool with narrower args if you need this range] ...\n"
            + text[-tail_n:]
        )

    def _apply_soft_trim_to_tool_results(self, tool_results: list[dict]) -> None:
        """
        Mutates tool_results in place, trimming any .content that exceeds
        `tool_result_max_chars`. Called just before the TOOL Message is
        appended to session.history — the UI has already seen the full blob
        via the TOOL_RESULT event, so trimming here only affects what the
        model re-reads on subsequent turns.
        """
        cap = self._tool_result_max_chars()
        if cap <= 0:
            return
        for tr in tool_results:
            c = tr.get("content")
            if isinstance(c, str):
                trimmed = self._soft_trim(c, cap)
                if trimmed is not c:
                    tr["content"] = trimmed
                    tr.setdefault("_soft_trimmed", True)

    def _assistant_tool_call_for(self, history, tool_msg_index: int) -> dict | None:
        """
        Walk backward from a TOOL message to the assistant message that spawned
        it. Used to recover tool_name + input so hard-clear placeholders can
        keep a breadcrumb of what was called even after the result is dropped.
        """
        for j in range(tool_msg_index - 1, -1, -1):
            m = history[j]
            if m.role == Role.ASSISTANT and m.tool_calls:
                return m.tool_calls[0]  # good enough for placeholder text
            if m.role == Role.USER:
                break
        return None

    def _should_hard_clear(self, history, tool_msg_index: int) -> bool:
        """
        True when a TOOL message is old enough to be hard-cleared.

        A "round" is an assistant+tool pair. We keep the last K rounds
        verbatim; anything older is eligible for clearing. K comes from
        settings.protect_last_k; when K <= 0, never hard-clear (old behavior).
        """
        k = self._protect_last_k()
        if k <= 0:
            return False
        # Count tool messages that come AFTER this one; if >= k, this one is old.
        later_tools = sum(
            1 for m in history[tool_msg_index + 1:] if m.role == Role.TOOL
        )
        return later_tools >= k

    def _hard_clear_placeholder(self, history, tool_msg_index: int) -> str:
        """Generate the placeholder string replacing a dropped tool body."""
        tc = self._assistant_tool_call_for(history, tool_msg_index)
        if not tc:
            return "[tool result cleared to save context; re-run the tool if needed]"
        name = tc.get("name", "?")
        inp = tc.get("input", {})
        # Short single-line summary; truncate long args.
        try:
            inp_str = json.dumps(inp, ensure_ascii=False)
        except Exception:
            inp_str = str(inp)
        if len(inp_str) > 200:
            inp_str = inp_str[:200] + "…"
        return (
            f"[tool result cleared to save context. tool={name} "
            f"input={inp_str}. re-run the tool if you need this data]"
        )

    def _messages_char_total(self, messages: list[dict]) -> int:
        """Raw char total of the list we hand to LlmBridge (excludes tool defs)."""
        total = 0
        for m in messages:
            c = m.get("content")
            if isinstance(c, str):
                total += len(c)
            tcs = m.get("tool_calls") or []
            if tcs:
                total += sum(len(json.dumps(tc, ensure_ascii=False)) for tc in tcs)
        return total

    def _update_calibration(self, messages_chars: int, prompt_tokens: int) -> None:
        """
        EMA update of chars-per-token using an observed llama.cpp usage report.

        llama.cpp's reported prompt_tokens includes its chat-template framing
        plus any tool-definition injection done in LlmBridge. That extra
        overhead is stable per request shape, so the ratio calibrates against
        whatever framing the current model+profile actually produces — much
        more accurate than a hard-coded 4.0.
        """
        if prompt_tokens <= 0 or messages_chars <= 0:
            return
        observed = messages_chars / prompt_tokens
        if not (self._HARD_MIN_CPT <= observed <= self._HARD_MAX_CPT):
            return
        prev = float(getattr(self.session, "calib_chars_per_token", 4.0) or 4.0)
        alpha = 0.3  # EMA weight on new observation
        self.session.calib_chars_per_token = (1 - alpha) * prev + alpha * observed
