"""
WebSocket router — the streaming core of the harness.

Client → server:
  { type: "user_message", content, session_id }
  { type: "cancel", session_id }
  { type: "permission_response", request_id, granted }
  { type: "mode_change", mode }                  (agent|plan|ask)
  { type: "profile_change", profile }            (inference profile key)
  { type: "clear_history" }
  { type: "compact" }                             (force summarization)

Server → client:
  NDJSON AgentEvent frames (see agent/agent_loop.EventType)
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from agent.agent_loop import AgentLoop, Session, EventType, AgentEvent
from agent.llm_bridge import LlmBridge, WorkerState
from agent.inference_profiles import (
    GEMMA4_CODER, GEMMA4_PLANNER, GEMMA4_GENERAL,
    GEMMA4_JSON_STRICT, GEMMA4_SUMMARIZER,
)
from agent.modes import Mode
from tools.tool_registry import ToolRegistry
from tools.permission_gate import PermissionGate
from api.session_store import get_session_store
from api.settings_store import load_settings
from chunker.prompt_assembler import PromptAssembler
from api.config import get_config
from forge_mcp.manager import get_mcp_manager


router = APIRouter()

_active_loops: dict[str, AgentLoop] = {}
_assemblers:   dict[str, PromptAssembler] = {}


PROFILES = {
    "gemma4_coder":       GEMMA4_CODER,
    "gemma4_planner":     GEMMA4_PLANNER,
    "gemma4_general":     GEMMA4_GENERAL,
    "gemma4_json_strict": GEMMA4_JSON_STRICT,
    "gemma4_summarizer":  GEMMA4_SUMMARIZER,
}


@router.websocket("/ws/agent/{session_id}")
async def agent_ws(websocket: WebSocket, session_id: str, project_root: str = ""):
    await websocket.accept()
    store = get_session_store()
    cfg   = get_config()

    resolved_root = project_root or cfg.project_root
    if not resolved_root:
        await websocket.send_text(
            '{"type":"error","error":"No project root set. Open a directory in the welcome screen."}'
        )
        await websocket.close()
        return

    project_root_path = Path(resolved_root)
    settings = load_settings(project_root_path)

    # Get or create session. Passing project_root lets the SQLite-backed
    # store rehydrate past sessions from .forge/sessions.db on reconnect —
    # survives backend restarts so /clear and window reloads are safe.
    session = store.get(session_id, project_root_path)
    if session is None:
        session = Session(
            session_id=session_id,
            project_root=project_root_path,
        )
        try:
            session.mode = Mode(settings.mode)
        except ValueError:
            session.mode = Mode.AGENT
        session.profile_name = settings.profile
        store.save(session)

    # Build bridge + assembler (persistent per project for TF-IDF reuse)
    llm = LlmBridge(
        model_path=Path(cfg.model_path),
        python_exe=Path(cfg.python_exe),
        backend_root=Path(cfg.backend_root),
        n_ctx=cfg.n_ctx,
    )

    assembler = _assemblers.get(resolved_root)
    if assembler is None:
        assembler = PromptAssembler(project_root_path)
        _assemblers[resolved_root] = assembler

    # Start MCP servers for this project (once)
    mcp_mgr = get_mcp_manager(project_root_path)
    try:
        mcp_mgr.start_enabled()
    except Exception:
        pass

    # Registry with per-session callbacks that route into the agent loop.
    # We create the loop first (need its emit callbacks), then build the registry.
    class _LoopStub:
        def __init__(self) -> None:
            self.target: AgentLoop | None = None
        def on_bash_line(self, stream: str, line: str) -> None:
            if self.target:
                self.target.emit_tool_line(stream, line)
        def on_todos_change(self, payload: dict) -> None:
            if self.target:
                self.target.emit_todos(payload)
        def on_sub_agent_event(self, event_type_str: str, data: dict) -> None:
            if not self.target:
                return
            try:
                et = EventType(event_type_str)
            except ValueError:
                return
            self.target.emit_sub_agent_event(et, data)
        def on_ask_question(self, questions: list) -> dict:
            if not self.target:
                return {}
            return self.target.request_question_sync(questions)
    stub = _LoopStub()

    registry = ToolRegistry.with_default_tools(
        project_root_path,
        llm_bridge=llm,
        session_id=session_id,
        on_bash_line=stub.on_bash_line,
        on_todos_change=stub.on_todos_change,
        on_sub_agent_event=stub.on_sub_agent_event,
        on_ask_question=stub.on_ask_question,
    )
    # Register MCP tools
    try:
        mcp_mgr.register_with_registry(registry)
    except Exception:
        pass

    gate = PermissionGate(mode=session.mode)
    profile = PROFILES.get(session.profile_name, GEMMA4_CODER)
    loop = AgentLoop(session, registry, gate, llm, profile)
    stub.target = loop
    _active_loops[session_id] = loop

    # Send an initial session_state so the UI can restore
    await _send_state(websocket, session)

    # Wire up model lifecycle events. We push the current state immediately
    # so a late-connecting UI doesn't sit confused, then register a listener
    # that forwards every subsequent state change to this WebSocket.
    sup = llm.supervisor
    ws_loop = asyncio.get_running_loop()

    async def _send_ndjson(payload: dict) -> None:
        try:
            await websocket.send_text(json.dumps(payload))
        except Exception:
            pass

    def _state_to_event_type(state: str) -> EventType | None:
        mapping = {
            WorkerState.LOADING:    EventType.MODEL_LOADING,
            WorkerState.READY:      EventType.MODEL_READY,
            WorkerState.CRASHED:    EventType.MODEL_CRASHED,
            WorkerState.RESPAWNING: EventType.MODEL_RESPAWNING,
        }
        return mapping.get(state)

    def _on_supervisor_state(state: str, data: dict) -> None:
        et = _state_to_event_type(state)
        if et is None:
            return
        ev = AgentEvent(type=et, session_id=session_id, data=dict(data))
        asyncio.run_coroutine_threadsafe(
            _send_ndjson(json.loads(ev.to_ndjson())), ws_loop,
        )

    # Emit the current state once so the UI shows the right strip on connect
    cur_state, cur_data = sup.state_snapshot()
    cur_et = _state_to_event_type(cur_state)
    if cur_et is not None:
        await websocket.send_text(AgentEvent(
            type=cur_et, session_id=session_id, data=cur_data,
        ).to_ndjson())

    sup.add_listener(_on_supervisor_state)

    try:
        async for raw in _receive(websocket):
            msg = _parse(raw)
            if msg is None:
                continue
            msg_type = msg.get("type", "")

            if msg_type == "user_message":
                content = msg.get("content", "").strip()
                if not content:
                    continue

                system_prompt = await assembler.build(content, session)

                async def _stream(sp: str = system_prompt, c: str = content):
                    try:
                        async for event in loop.run(c, sp):
                            try:
                                await websocket.send_text(event.to_ndjson())
                            except Exception:
                                break
                    finally:
                        store.save(session)
                asyncio.create_task(_stream())

            elif msg_type == "cancel":
                loop.cancel()

            elif msg_type == "permission_response":
                request_id = msg.get("request_id", "")
                granted    = bool(msg.get("granted", False))
                await loop.resolve_permission(request_id, granted)

            elif msg_type == "question_response":
                request_id = msg.get("request_id", "")
                answers    = msg.get("answers") or {}
                if not isinstance(answers, dict):
                    answers = {}
                await loop.resolve_question(request_id, answers)

            elif msg_type == "mode_change":
                try:
                    new_mode = Mode(msg.get("mode", "agent"))
                except ValueError:
                    new_mode = Mode.AGENT
                session.mode = new_mode
                gate.set_mode(new_mode)
                await websocket.send_text(AgentEvent(
                    type=EventType.MODE_CHANGE,
                    session_id=session_id,
                    data={"mode": new_mode.value},
                ).to_ndjson())

            elif msg_type == "profile_change":
                name = msg.get("profile", "gemma4_coder")
                if name in PROFILES:
                    session.profile_name = name
                    loop.profile = PROFILES[name]
                    await _send_state(websocket, session)

            elif msg_type == "clear_history":
                session.history.clear()
                session.summary_message_id = None
                session.total_input_tokens = 0
                session.total_output_tokens = 0
                session.todos.clear()
                session.title = ""
                await _send_state(websocket, session)

            elif msg_type == "compact":
                # Force a summary pass using the loop's summarizer.
                # Accepts an optional `preserve` string (Claude Code
                # `/compact preserve X` pattern) — passed through to the
                # summarizer's system prompt.
                preserve = msg.get("preserve") or None
                async def _compact(p: str | None = preserve):
                    try:
                        async for ev in loop._summarize(session_id, preserve=p):
                            try:
                                await websocket.send_text(ev.to_ndjson())
                            except Exception:
                                break
                    finally:
                        store.save(session)
                asyncio.create_task(_compact())

    except WebSocketDisconnect:
        loop.cancel()
    finally:
        try:
            sup.remove_listener(_on_supervisor_state)
        except Exception:
            pass
        _active_loops.pop(session_id, None)
        store.save(session)


async def _send_state(ws: WebSocket, session: Session) -> None:
    ev = AgentEvent(
        type=EventType.SESSION_STATE,
        session_id=session.session_id,
        data={
            "mode":    session.mode.value if hasattr(session.mode, "value") else str(session.mode),
            "profile": session.profile_name,
            "title":   session.title,
            "todos": [
                {"id": t.id, "content": t.content, "status": t.status}
                for t in session.todos
            ],
            "total_input":   session.total_input_tokens,
            "total_output":  session.total_output_tokens,
            "message_count": len(session.history),
        },
    )
    try:
        await ws.send_text(ev.to_ndjson())
    except Exception:
        pass


async def _receive(ws: WebSocket):
    while True:
        try:
            text = await ws.receive_text()
            yield text
        except WebSocketDisconnect:
            return
        except Exception:
            return


def _parse(raw: str) -> dict | None:
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None
