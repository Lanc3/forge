"""
LlmBridge — client for the persistent llama-cpp worker.

The worker (gemma4_backend/app/llm/worker.py) is a long-lived subprocess
that loads Gemma 4 into VRAM once, installs a LlamaRAMCache for KV prefix
reuse, and then loops on NDJSON requests from stdin. This module owns a
module-level LlmSupervisor that:

  - spawns the worker on first use (or on explicit startup() call),
  - reads every stdout line and routes frames to the right per-request queue,
  - tails stderr and forwards it to our own stderr + optional listeners,
  - emits lifecycle events (loading/ready/crashed/respawning) to listeners,
  - restarts the worker with exponential backoff on unexpected exit,
  - writes a shutdown frame on graceful FastAPI shutdown.

Every LlmBridge instance shares the same supervisor -- instantiating more
than one does not load the model more than once. This is the whole point.

Public surface is unchanged for callers of the old bridge:

    bridge.complete(messages, profile, tools=..., on_token=..., stream=True)

plus two additions to plumb cancel through:

    bridge.cancel_current(session_id)     -> cancel the in-flight request
                                             belonging to a given session
    bridge.complete(..., session_id=sid)  -> associate a call with a session
                                             for the cancel lookup above

Tokens still stream through the `on_token(piece, kind)` callback where kind
is "thinking" inside <think>...</think> and "content" otherwise, and raw
<tool_call>...</tool_call> blocks are still filtered out of the streamed
content so the chat UI never sees XML leak through.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from queue import Empty, Queue
from typing import Any, Callable, Optional

from agent.inference_profiles import InferenceProfile


# ---------------------------------------------------------------------------
# CUDA env helper (unchanged from the old bridge)
# ---------------------------------------------------------------------------

def _load_llama_env_module(backend_root: Path):
    env_py = backend_root / "app" / "llama_env.py"
    if not env_py.is_file():
        return None
    try:
        spec = importlib.util.spec_from_file_location(
            "forge_llama_env", str(env_py),
            submodule_search_locations=[str(backend_root / "app")],
        )
        if spec is None or spec.loader is None:
            return None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)  # type: ignore[union-attr]
        return mod
    except Exception:
        return None


class LlmError(RuntimeError):
    """Raised when the worker fails or the bridge can't reach it."""


THINK_OPEN  = "<think>"
THINK_CLOSE = "</think>"


@dataclass
class LlmResult:
    content:       str
    thinking:      str
    tool_calls:    list[dict]
    finish_reason: str
    usage:         dict[str, int]


TokenCallback = Callable[[str, str], None]  # (piece, kind)


# ---------------------------------------------------------------------------
# LlmSupervisor -- owns the worker subprocess
# ---------------------------------------------------------------------------

class WorkerState:
    STOPPED     = "stopped"
    LOADING     = "loading"
    READY       = "ready"
    CRASHED     = "crashed"
    RESPAWNING  = "respawning"


StateListener = Callable[[str, dict], None]


class LlmSupervisor:
    """Owns exactly one persistent worker subprocess.

    Construct-once, use-for-lifetime-of-backend. Thread-safe: stdin writes
    are serialized by an internal lock, and each inflight request has its
    own response queue so multiple threads can `submit()` concurrently (the
    worker itself processes them FIFO, which is what we want on a single
    GPU anyway).
    """

    MAX_RESTARTS = 5
    RESTART_BACKOFF = (1.0, 2.0, 5.0, 10.0, 20.0)  # seconds
    READY_TIMEOUT_S = 180.0  # generous -- first load on CUDA can be slow

    def __init__(
        self,
        model_path: Path,
        python_exe: Path,
        backend_root: Path,
        n_ctx: int = 65536,
        n_gpu_layers: int = -1,
    ) -> None:
        self.model_path   = Path(model_path)
        self.python_exe   = Path(python_exe)
        self.backend_root = Path(backend_root)
        self.n_ctx        = int(n_ctx)
        self.n_gpu_layers = int(n_gpu_layers)

        self._proc: subprocess.Popen | None = None
        self._stdin_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._state: str = WorkerState.STOPPED
        self._state_data: dict = {}
        self._listeners: list[StateListener] = []
        self._listeners_lock = threading.Lock()

        # Per-request routing. Reader thread pushes frames into the queue
        # registered for request_id, or drops frames that don't match.
        self._routes_lock = threading.Lock()
        self._routes: dict[str, Queue] = {}

        # Ready event signalled when we receive {"type":"ready"} from stdout.
        self._ready_event = threading.Event()
        self._ready_info: dict = {}

        # Build once -- CUDA_PATH + DLL dirs for the spawned worker.
        self._subproc_env = self._build_subproc_env()

        self._reader_thread: threading.Thread | None = None
        self._stderr_thread: threading.Thread | None = None
        self._monitor_thread: threading.Thread | None = None
        self._shutting_down = False
        self._restart_count = 0

    # ------------------------------------------------------------------
    # Public lifecycle
    # ------------------------------------------------------------------

    def start(self) -> None:
        """Spawn the worker if it isn't running. Non-blocking."""
        with self._state_lock:
            if self._proc and self._proc.poll() is None:
                return
            self._shutting_down = False
            self._spawn_locked()

    def await_ready(self, timeout: float | None = None) -> bool:
        """Block until the worker emits its ready frame. Returns True on ready."""
        if not self._ready_event.wait(timeout=timeout if timeout is not None else self.READY_TIMEOUT_S):
            return False
        return self.state() == WorkerState.READY

    def shutdown(self, timeout: float = 5.0) -> None:
        """Graceful shutdown: write shutdown frame, wait, then kill."""
        with self._state_lock:
            self._shutting_down = True
            proc = self._proc
        if proc is None:
            return
        try:
            self._send_raw({"type": "shutdown"})
        except Exception:
            pass
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
            except Exception:
                pass
        self._set_state(WorkerState.STOPPED, {})

    # ------------------------------------------------------------------
    # State listeners (used by ws_router to forward to connected UIs)
    # ------------------------------------------------------------------

    def add_listener(self, fn: StateListener) -> None:
        with self._listeners_lock:
            self._listeners.append(fn)

    def remove_listener(self, fn: StateListener) -> None:
        with self._listeners_lock:
            try:
                self._listeners.remove(fn)
            except ValueError:
                pass

    def state(self) -> str:
        with self._state_lock:
            return self._state

    def state_snapshot(self) -> tuple[str, dict]:
        with self._state_lock:
            return self._state, dict(self._state_data)

    # ------------------------------------------------------------------
    # Request submission (used by LlmBridge.complete)
    # ------------------------------------------------------------------

    def submit(
        self,
        request: dict,
        timeout_s: float | None = None,
    ) -> Queue:
        """Write a request to the worker and return the response queue.

        The caller pulls NDJSON frames off the queue in order. The bridge
        is responsible for tagging `request_id`; this method just trusts it.
        """
        req_id = request.get("request_id")
        if not req_id:
            raise LlmError("submit() requires request_id on the request dict")

        q: Queue = Queue()
        with self._routes_lock:
            self._routes[req_id] = q

        # Make sure the worker is up before we try to write.
        self._ensure_up(timeout_s=timeout_s)

        try:
            self._send_raw(request)
        except Exception as e:
            with self._routes_lock:
                self._routes.pop(req_id, None)
            raise LlmError(f"Failed to send request to worker: {e}") from e

        return q

    def send_cancel(self, request_id: str) -> None:
        if not request_id:
            return
        try:
            self._send_raw({"type": "cancel", "request_id": request_id})
        except Exception:
            pass

    def release_route(self, request_id: str) -> None:
        with self._routes_lock:
            self._routes.pop(request_id, None)

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _build_subproc_env(self) -> dict[str, str]:
        env = os.environ.copy()
        mod = _load_llama_env_module(self.backend_root)
        if mod is None:
            return env
        try:
            return mod.build_llama_env(self.python_exe)  # type: ignore[attr-defined]
        except Exception as e:
            print(f"[llm_bridge] build_llama_env failed: {e}", file=sys.stderr)
            return env

    def _spawn_locked(self) -> None:
        """Must be called with _state_lock held."""
        if not self.model_path.exists():
            raise LlmError(f"Model not found: {self.model_path}")

        self._ready_event.clear()
        self._ready_info = {}

        cmd = [
            str(self.python_exe),
            "-u",  # unbuffered so our reader thread sees output promptly
            "-m", "app.llm.worker",
            "--model-path",   str(self.model_path.resolve()),
            "--n-ctx",        str(self.n_ctx),
            "--n-gpu-layers", str(self.n_gpu_layers),
        ]

        try:
            self._proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                cwd=str(self.backend_root),
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=self._subproc_env,
            )
        except OSError as e:
            self._proc = None
            raise LlmError(f"Failed to start worker subprocess: {e}") from e

        self._state = WorkerState.LOADING
        self._state_data = {"model_path": str(self.model_path)}
        self._fire_state_listeners(WorkerState.LOADING, self._state_data)

        self._reader_thread = threading.Thread(
            target=self._reader_loop, daemon=True, name="llm-worker-stdout",
        )
        self._reader_thread.start()
        self._stderr_thread = threading.Thread(
            target=self._stderr_loop, daemon=True, name="llm-worker-stderr",
        )
        self._stderr_thread.start()
        self._monitor_thread = threading.Thread(
            target=self._monitor_loop, daemon=True, name="llm-worker-monitor",
        )
        self._monitor_thread.start()

    def _send_raw(self, obj: dict) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None or proc.poll() is not None:
            raise LlmError("worker is not running")
        # `ensure_ascii=True` escapes every non-ASCII char as \uXXXX, which
        # makes the wire format pure ASCII and dodges any lone-surrogate
        # encoding crash at the stdin UTF-8 boundary. The worker re-decodes
        # it with json.loads on the other side, so Unicode round-trips
        # fine; we just never try to write a raw lone surrogate to a
        # UTF-8 pipe.
        line = json.dumps(obj, ensure_ascii=True) + "\n"
        with self._stdin_lock:
            try:
                proc.stdin.write(line)
                proc.stdin.flush()
            except (BrokenPipeError, OSError) as e:
                raise LlmError(f"worker stdin write failed: {e}") from e

    def _ensure_up(self, timeout_s: float | None) -> None:
        if self._proc is None or self._proc.poll() is not None:
            self.start()
        if not self._ready_event.is_set():
            if not self.await_ready(timeout=timeout_s):
                raise LlmError("worker did not become ready in time")

    def _set_state(self, state: str, data: dict) -> None:
        with self._state_lock:
            self._state = state
            self._state_data = dict(data)
        self._fire_state_listeners(state, data)

    def _fire_state_listeners(self, state: str, data: dict) -> None:
        with self._listeners_lock:
            listeners = list(self._listeners)
        for fn in listeners:
            try:
                fn(state, data)
            except Exception:
                pass

    # --- stdout reader ------------------------------------------------

    def _reader_loop(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        for raw in proc.stdout:
            line = raw.strip()
            if not line:
                continue
            try:
                frame = json.loads(line)
            except json.JSONDecodeError:
                # Worker shouldn't emit non-JSON on stdout, but don't
                # crash the reader if llama_cpp ever prints through it.
                continue
            t = frame.get("type")

            if t == "ready":
                self._ready_info = {
                    "load_time_ms": int(frame.get("load_time_ms") or 0),
                    "n_ctx":        int(frame.get("n_ctx") or self.n_ctx),
                    "n_gpu_layers": int(frame.get("n_gpu_layers") or self.n_gpu_layers),
                }
                self._set_state(WorkerState.READY, self._ready_info)
                self._ready_event.set()
                self._restart_count = 0  # healthy start clears backoff
                continue

            req_id = frame.get("request_id")
            if not req_id:
                # fatal / global error
                if t == "error":
                    self._set_state(
                        WorkerState.CRASHED,
                        {"error": frame.get("error", "unknown")},
                    )
                continue

            with self._routes_lock:
                q = self._routes.get(req_id)
            if q is not None:
                q.put(frame)

    # --- stderr reader ------------------------------------------------

    def _stderr_loop(self) -> None:
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        for raw in proc.stderr:
            line = raw.rstrip("\n")
            if not line:
                continue
            # Surface to our own stderr so the backend window shows CUDA
            # init / offloading logs. This is the fastest feedback path
            # when something goes wrong.
            try:
                sys.stderr.write(f"[worker] {line}\n")
                sys.stderr.flush()
            except Exception:
                pass

    # --- crash monitor + restarter -----------------------------------

    def _monitor_loop(self) -> None:
        proc = self._proc
        if proc is None:
            return
        rc = proc.wait()
        # Drain any remaining stdout/stderr before declaring crash
        if self._reader_thread and self._reader_thread.is_alive():
            self._reader_thread.join(timeout=1.0)

        # Fail any outstanding request queues so callers unblock.
        with self._routes_lock:
            outstanding = list(self._routes.items())
            self._routes.clear()
        for rid, q in outstanding:
            q.put({
                "type": "error",
                "request_id": rid,
                "error": f"worker exited unexpectedly (rc={rc})",
            })

        if self._shutting_down:
            self._set_state(WorkerState.STOPPED, {"rc": rc})
            return

        # Unexpected exit -> crashed, then maybe respawn.
        self._set_state(WorkerState.CRASHED, {"rc": rc})
        self._ready_event.clear()

        if self._restart_count >= self.MAX_RESTARTS:
            return
        delay = self.RESTART_BACKOFF[min(self._restart_count, len(self.RESTART_BACKOFF) - 1)]
        self._restart_count += 1
        self._set_state(
            WorkerState.RESPAWNING,
            {"attempt": self._restart_count, "delay_s": delay, "prev_rc": rc},
        )
        time.sleep(delay)

        with self._state_lock:
            if self._shutting_down:
                return
            try:
                self._spawn_locked()
            except Exception as e:
                self._set_state(
                    WorkerState.CRASHED,
                    {"error": f"respawn failed: {e}"},
                )


# ---------------------------------------------------------------------------
# Module-level singleton supervisor
# ---------------------------------------------------------------------------

_SHARED_SUPERVISOR: LlmSupervisor | None = None
_SHARED_LOCK = threading.Lock()


def get_supervisor(
    model_path: Path | None = None,
    python_exe: Path | None = None,
    backend_root: Path | None = None,
    n_ctx: int = 65536,
    n_gpu_layers: int = -1,
) -> LlmSupervisor:
    """Return the process-wide LlmSupervisor, creating it on first call.

    Subsequent calls may omit config args. If the supervisor already exists
    and new args are given, they are ignored -- the worker doesn't support
    mid-life reconfiguration (you'd need to restart the backend).
    """
    global _SHARED_SUPERVISOR
    with _SHARED_LOCK:
        if _SHARED_SUPERVISOR is None:
            if model_path is None or python_exe is None or backend_root is None:
                raise LlmError(
                    "get_supervisor() called before first-time init with config"
                )
            _SHARED_SUPERVISOR = LlmSupervisor(
                model_path=model_path,
                python_exe=python_exe,
                backend_root=backend_root,
                n_ctx=n_ctx,
                n_gpu_layers=n_gpu_layers,
            )
        return _SHARED_SUPERVISOR


def shutdown_supervisor(timeout: float = 5.0) -> None:
    global _SHARED_SUPERVISOR
    with _SHARED_LOCK:
        sup = _SHARED_SUPERVISOR
    if sup is not None:
        sup.shutdown(timeout=timeout)


# ---------------------------------------------------------------------------
# LlmBridge -- unchanged public surface, singleton-backed
# ---------------------------------------------------------------------------

class LlmBridge:
    """
    Thin wrapper around the shared LlmSupervisor.

    Every LlmBridge instance talks to the same long-lived worker. Public
    method signatures match the pre-persistent-worker bridge so callers
    don't need to change.
    """

    def __init__(
        self,
        model_path: Path,
        python_exe: Path,
        backend_root: Path,
        n_ctx: int = 65536,
        n_gpu_layers: int = -1,
    ) -> None:
        self.model_path   = Path(model_path)
        self.python_exe   = Path(python_exe)
        self.backend_root = Path(backend_root)
        self.n_ctx        = int(n_ctx)
        self.n_gpu_layers = int(n_gpu_layers)

        # Acquire (and lazily create) the shared supervisor. We don't
        # auto-start here -- api/main.py's lifespan does that -- but if
        # somebody instantiates a bridge before lifespan runs, start()
        # will be called on first complete().
        self._sup = get_supervisor(
            model_path=self.model_path,
            python_exe=self.python_exe,
            backend_root=self.backend_root,
            n_ctx=self.n_ctx,
            n_gpu_layers=self.n_gpu_layers,
        )

        # Session -> currently inflight request_id. Populated for each
        # complete() call made with a session_id; cancel_current() looks
        # up the session and sends a cancel frame for that id.
        self._session_requests: dict[str, str] = {}
        self._session_lock = threading.Lock()

    @property
    def supervisor(self) -> LlmSupervisor:
        return self._sup

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def complete(
        self,
        messages: list[dict],
        profile: InferenceProfile,
        tools: list[dict] | None = None,
        on_token: Optional[TokenCallback] = None,
        stream: bool = True,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        """Run a full chat completion. Blocks until the worker emits done/error.

        `on_token(piece, kind)` fires for each token with kind = 'thinking'
        inside <think>...</think> and 'content' otherwise. Raw tool-call XML
        is filtered from the streamed content so the chat UI never sees it.
        """
        result = self._complete_streaming(
            messages, profile, tools, on_token, stream, session_id,
        )
        tool_calls, clean_content = _extract_tool_calls(result.content)
        clean_thinking = result.thinking

        # Fallback: if no tool calls were found in the content stream, scan
        # the thinking stream too. Some model builds (gemma-4 variants, harmony-
        # style channel tokens like "<channel|>") keep an implicit <think>
        # open through the entire turn and emit tool_call blocks inside it.
        # Without this, every such turn stalls: finish_reason flips to
        # "end_turn" with zero tool_calls, the UI shows the "thought stream"
        # but no tool ever fires. We now promote thinking-stream tool calls
        # to real calls and strip them from the stored thinking text.
        if not tool_calls and result.thinking:
            promoted, clean_thinking = _extract_tool_calls(result.thinking)
            if promoted:
                tool_calls = promoted

        finish = "tool_use" if tool_calls else "end_turn"
        # Surface silent parsing failures: raw output looks like a tool call
        # attempt but produced zero parsed calls. Callers (AgentLoop) use
        # this to warn the user instead of ending the turn blankly. Check
        # BOTH streams so an attempt hidden inside <think> still surfaces.
        tool_call_parse_failed = (
            not tool_calls
            and (
                _looks_like_failed_tool_call(result.content)
                or _looks_like_failed_tool_call(result.thinking)
            )
        )
        if tool_call_parse_failed:
            # Persist the raw garbage to disk for later inspection --
            # the UI only shows an 800-char excerpt and the user may
            # need the full output to figure out what new format the
            # quant is hallucinating this time.
            _log_failed_tool_call(result.content or result.thinking)
        return {
            "content":       clean_content,
            "thinking":      clean_thinking,
            "tool_calls":    tool_calls,
            "finish_reason": finish,
            "usage":         result.usage,
            "tool_call_parse_failed": tool_call_parse_failed,
            "raw_content":   (result.content or result.thinking) if tool_call_parse_failed else "",
        }

    def cancel_current(self, session_id: str) -> None:
        """Cancel the in-flight completion for a given session, if any."""
        if not session_id:
            return
        with self._session_lock:
            req_id = self._session_requests.get(session_id)
        if req_id:
            self._sup.send_cancel(req_id)

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _complete_streaming(
        self,
        messages: list[dict],
        profile: InferenceProfile,
        tools: list[dict] | None,
        on_token: Optional[TokenCallback],
        stream: bool,
        session_id: str | None,
    ) -> LlmResult:
        augmented = list(messages)
        if tools:
            augmented = _inject_tool_definitions(augmented, tools)

        req_id = f"r_{uuid.uuid4().hex}"
        if session_id:
            with self._session_lock:
                self._session_requests[session_id] = req_id

        payload = {
            "type":              "complete",
            "request_id":        req_id,
            "session_id":        session_id or "",
            "messages":          augmented,
            "temperature":       profile.temperature,
            "max_tokens":        profile.max_tokens,
            "top_p":             profile.top_p,
            "top_k":             profile.top_k,
            "repeat_penalty":    profile.repeat_penalty,
            "frequency_penalty": profile.frequency_penalty,
            "stream":            bool(stream),
        }

        parser = _ThinkStreamParser()
        tc_filter = _ToolCallTokenFilter()
        full_content = ""
        full_thinking = ""
        usage: dict[str, int] = {}
        fatal_error: str | None = None

        def _emit_thinking(text: str) -> None:
            nonlocal full_thinking
            full_thinking += text
            if on_token:
                try:
                    on_token(text, "thinking")
                except Exception:
                    pass

        def _emit_content(text: str) -> None:
            nonlocal full_content
            full_content += text
            if not on_token:
                return
            for piece in tc_filter.feed(text):
                try:
                    on_token(piece, "content")
                except Exception:
                    pass

        def _flush_tc_filter() -> None:
            if not on_token:
                return
            for piece in tc_filter.flush():
                try:
                    on_token(piece, "content")
                except Exception:
                    pass

        try:
            q = self._sup.submit(payload)
        except Exception as e:
            if session_id:
                with self._session_lock:
                    self._session_requests.pop(session_id, None)
            raise LlmError(str(e)) from e

        try:
            while True:
                try:
                    frame = q.get(timeout=None)
                except Empty:
                    continue
                t = frame.get("type")
                if t == "token":
                    piece = frame.get("content", "")
                    if not piece:
                        continue
                    for kind, text in parser.feed(piece):
                        if kind == "thinking":
                            _emit_thinking(text)
                        else:
                            _emit_content(text)
                elif t == "done":
                    final = frame.get("content", "")
                    if not full_content and not full_thinking and final:
                        for kind, text in parser.feed(final):
                            if kind == "thinking":
                                _emit_thinking(text)
                            else:
                                _emit_content(text)
                    for kind, text in parser.flush():
                        if kind == "thinking":
                            _emit_thinking(text)
                        else:
                            _emit_content(text)
                    _flush_tc_filter()
                    usage = frame.get("usage", {}) or {}
                    break
                elif t == "error":
                    fatal_error = frame.get("error", "unknown error")
                    break
                elif t == "start":
                    continue
        finally:
            self._sup.release_route(req_id)
            if session_id:
                with self._session_lock:
                    if self._session_requests.get(session_id) == req_id:
                        self._session_requests.pop(session_id, None)

        if fatal_error:
            raise LlmError(fatal_error)

        return LlmResult(
            content=full_content.strip(),
            thinking=full_thinking.strip(),
            tool_calls=[],
            finish_reason="end_turn",
            usage=usage,
        )


# ---------------------------------------------------------------------------
# Streaming think-tag parser + tool-call token filter
# (Kept byte-for-byte compatible with the previous bridge so the smoke
# tests at tests/smoke_test.py continue to pass unchanged.)
# ---------------------------------------------------------------------------

class _ThinkStreamParser:
    def __init__(self) -> None:
        self._buf = ""
        self._inside = False

    def feed(self, chunk: str) -> list[tuple[str, str]]:
        self._buf += chunk
        out: list[tuple[str, str]] = []

        while True:
            target = THINK_CLOSE if self._inside else THINK_OPEN
            idx = self._buf.find(target)
            if idx == -1:
                safe = len(self._buf) - (len(target) - 1)
                if safe > 0:
                    emit = self._buf[:safe]
                    self._buf = self._buf[safe:]
                    kind = "thinking" if self._inside else "content"
                    if emit:
                        out.append((kind, emit))
                break
            head = self._buf[:idx]
            if head:
                kind = "thinking" if self._inside else "content"
                out.append((kind, head))
            self._buf = self._buf[idx + len(target):]
            self._inside = not self._inside

        return out

    def flush(self) -> list[tuple[str, str]]:
        if not self._buf:
            return []
        kind = "thinking" if self._inside else "content"
        out = [(kind, self._buf)]
        self._buf = ""
        return out


class _ToolCallTokenFilter:
    """Streaming filter: hide tool-call markup from content as it streams.

    Handles several marker-pair variants. Gemma-4 Q4 occasionally emits its
    own ``<|tool_call>...<tool_call|>`` framing instead of our canonical
    ``<tool_call>...</tool_call>``; if we only stripped the canonical form
    the raw tool-call text would leak into the chat UI while the agent loop
    still tried (and failed) to dispatch it.
    """

    # Tried in order. Longest / most-specific markers first so that e.g.
    # "<|tool_call|>" wins over "<|tool_call>".
    #
    # Both tool_call AND tool_response markers go through this filter.
    # The model is ONLY supposed to emit tool_call; tool_response is the
    # runtime's channel back to the model. But Gemma-4 Q4 happily
    # hallucinates entire fake <|tool_response>...<tool_call|> blocks
    # (pretending to narrate its own tool runs) and we need to strip
    # those from the UI too -- they're not real runs.
    MARKER_PAIRS: tuple[tuple[str, str], ...] = (
        # Canonical tool-call forms
        ("<|tool_call|>",      "<|/tool_call|>"),
        ("<|tool_call>",       "<tool_call|>"),
        ("<|tool_call>",       "<|/tool_call>"),
        ("<tool_call>",        "</tool_call>"),
        ("```tool_call",       "```"),
        # Hallucinated tool-response blocks
        ("<|tool_response|>",  "<|/tool_response|>"),
        ("<|tool_response>",   "<|/tool_response>"),
        ("<|tool_response>",   "<tool_response|>"),
        ("<|tool_response>",   "<tool_call|>"),
        ("<tool_response>",    "</tool_response>"),
    )

    _MAX_OPEN_LEN = max(len(o) for o, _ in MARKER_PAIRS)
    _MAX_CLOSE_LEN = max(len(c) for _, c in MARKER_PAIRS)

    def __init__(self) -> None:
        self._buf = ""
        # While hiding, we track ALL plausible close markers (not just one)
        # because a single open marker like "<|tool_response>" can be paired
        # with multiple closes (observed: "<|/tool_response>",
        # "<tool_response|>", "<tool_call|>"). We consume up to whichever
        # one shows up earliest in the stream.
        self._hiding_closes: tuple[str, ...] | None = None

    @classmethod
    def _closes_for_open(cls, open_marker: str) -> tuple[str, ...]:
        return tuple(c for o, c in cls.MARKER_PAIRS if o == open_marker)

    def feed(self, chunk: str) -> list[str]:
        self._buf += chunk
        out: list[str] = []
        while True:
            if self._hiding_closes is None:
                earliest_idx = -1
                earliest_open: str | None = None
                for open_m, _close_m in self.MARKER_PAIRS:
                    idx = self._buf.find(open_m)
                    if idx == -1:
                        continue
                    if (
                        earliest_idx == -1
                        or idx < earliest_idx
                        or (idx == earliest_idx and len(open_m) > len(earliest_open or ""))
                    ):
                        earliest_idx = idx
                        earliest_open = open_m
                if earliest_idx == -1 or earliest_open is None:
                    # No open marker yet; emit everything except the last
                    # (MAX_OPEN_LEN - 1) chars in case an open marker is
                    # straddling a token boundary.
                    safe = len(self._buf) - (self._MAX_OPEN_LEN - 1)
                    if safe > 0:
                        emit = self._buf[:safe]
                        self._buf = self._buf[safe:]
                        if emit:
                            out.append(emit)
                    break
                head = self._buf[:earliest_idx]
                if head:
                    out.append(head)
                self._buf = self._buf[earliest_idx + len(earliest_open):]
                self._hiding_closes = self._closes_for_open(earliest_open)
            else:
                # Find the EARLIEST occurrence of any candidate close marker.
                best_idx = -1
                best_close: str | None = None
                for close_m in self._hiding_closes:
                    idx = self._buf.find(close_m)
                    if idx == -1:
                        continue
                    if best_idx == -1 or idx < best_idx or (
                        idx == best_idx and len(close_m) > len(best_close or "")
                    ):
                        best_idx = idx
                        best_close = close_m
                if best_idx == -1 or best_close is None:
                    # keep buffering, but trim so buffer can't grow without bound
                    safe = len(self._buf) - (self._MAX_CLOSE_LEN - 1)
                    if safe > 0:
                        self._buf = self._buf[safe:]
                    break
                self._buf = self._buf[best_idx + len(best_close):]
                self._hiding_closes = None
        return out

    def flush(self) -> list[str]:
        # Unterminated tool-call block at end of stream: drop it entirely.
        if self._hiding_closes is not None:
            self._buf = ""
            return []
        if not self._buf:
            return []
        emit = self._buf
        self._buf = ""
        return [emit] if emit else []


# ---------------------------------------------------------------------------
# Tool call injection + extraction (unchanged)
# ---------------------------------------------------------------------------

TOOL_SYSTEM_ADDENDUM = """
You have access to tools. To invoke a tool, emit EXACTLY this format and
nothing else for that call:

<tool_call>
{"name": "TOOL_NAME", "id": "UNIQUE_ID", "input": {"PARAM": "VALUE"}}
</tool_call>

Rules (non-negotiable):
- The body between the tags MUST be valid JSON with DOUBLE QUOTES.
- Inside string values, escape newlines as \\n, quotes as \\", backslashes as \\\\.
- Do NOT use single quotes. Do NOT emit <|tool_call|>, <|tool_call>, or <tool_call|>.
- Do NOT prefix the JSON with `call:` — the `name` field carries the tool name.
- Do NOT wrap values with <|"|> or any other non-JSON delimiter.
- NEVER emit <|tool_response>, <tool_response>, or any variant. That
  marker is reserved for the runtime to return tool results to you.
  You do not write tool output — you call the tool and the runtime runs
  it for real, then replies with the actual output on the next turn.
  Do NOT narrate fake runs like "Creating project... Done." Just emit
  the tool_call and stop.
- You may emit multiple <tool_call> blocks back-to-back; they are executed in order.
- After your tool calls, STOP. The runtime will re-invoke you with tool results.
- When the user's ORIGINAL request has actually been executed (files
  edited, tests run, etc.), produce a normal text reply with NO tool_call
  block. Do NOT treat an intermediate ask_question answer as completion.
- To create or overwrite a file, use the `write` tool. To make surgical
  edits to an existing file, use `edit`. Do NOT paste file contents into
  the chat instead of calling a tool.
- When you need the user to pick between discrete options, call the
  `ask_question` tool. NEVER write 'A) ... B) ...' or numbered choices
  as plain chat text — the UI cannot turn that into clickable buttons.
  After ask_question returns answers, IMMEDIATELY call the next tool
  to continue the task. Do not end the turn with a bare acknowledgement.

Example — create a file named index.html:

<tool_call>
{"name": "write", "id": "w1", "input": {"path": "index.html", "content": "<!DOCTYPE html>\\n<html>\\n  <body>hi</body>\\n</html>\\n"}}
</tool_call>

Example — ask the user to pick between two options:

<tool_call>
{"name": "ask_question", "id": "q1", "input": {"questions": [{"id": "scope", "prompt": "Which framework should I use?", "options": ["React", "Vue", "Svelte"]}]}}
</tool_call>

You may include private reasoning inside <think>...</think> tags before
any tool calls. Content inside <think> is hidden from the user by default
but shown in a collapsible "thinking" trace.
"""


# Tag pairs the extractor accepts, in try-order. The canonical pair is
# the one we instruct the model to use; the others are observed failure
# modes on Gemma-4 Q4 that we forgive rather than silently dropping.
_TOOL_CALL_TAG_PAIRS: tuple[tuple[str, str], ...] = (
    ("<tool_call>",    "</tool_call>"),
    ("<|tool_call|>",  "<|/tool_call|>"),
    ("<|tool_call>",   "<tool_call|>"),
    ("<|tool_call>",   "<|/tool_call>"),
    # Mixed-marker case observed with Q4 gemma-4: the opener is the
    # canonical ``<tool_call>`` but the closer is the harmony-style
    # ``<tool_call|>`` (no slash, trailing pipe). Without this pair the
    # perfectly-well-formed JSON body in between is dropped and the turn
    # fails with "could not be parsed" even though the call is pristine.
    ("<tool_call>",    "<tool_call|>"),
    ("<tool_call>",    "<|/tool_call|>"),
    ("```tool_call",   "```"),
    ("```tool_call\n", "\n```"),
)

# Hallucinated tool-RESPONSE blocks. The model is not supposed to emit
# these at all -- tool_response is the runtime's channel back to it --
# but the Q4 quant narrates fake runs like:
#     <|tool_response>response:bash{value:<|"|>Creating project...<|"|>}<tool_call|>
# We strip these from stored content so the UI / future turns never see
# them, and we also surface them to the user as "tried to call a tool
# and failed" so the blank-turn UX of v1 doesn't reappear.
_TOOL_RESPONSE_TAG_PAIRS: tuple[tuple[str, str], ...] = (
    ("<|tool_response|>",  "<|/tool_response|>"),
    ("<|tool_response>",   "<|/tool_response>"),
    ("<|tool_response>",   "<tool_response|>"),
    ("<|tool_response>",   "<tool_call|>"),
    ("<tool_response>",    "</tool_response>"),
)

# Shorthand body form observed in the wild: `call:write{...}` with no
# JSON wrapper around name. Captured name, and the start of the args blob.
_CALL_SHORTHAND_RE = re.compile(
    r"(?:^|\s)call\s*:\s*([A-Za-z_][A-Za-z0-9_\-]*)\s*(\{)",
    re.DOTALL,
)


def _normalize_gemma_call_double_brace(s: str) -> str:
    """Gemma Q4 sometimes emits ``call:edit{{``; shorthand regex expects one ``{``."""
    return re.sub(
        r"(call\s*:\s*[A-Za-z_][A-Za-z0-9_\-]*)\s*\{\{",
        r"\1{",
        s,
    )


def _normalize_tool_input_aliases(name: str, inp: dict) -> dict:
    """Map common hallucinated keys to Forge tool schemas."""
    out = dict(inp)
    n = str(name).strip().lower()
    if n in ("edit", "write", "view", "glob", "grep") and "path" not in out:
        if "file_path" in out:
            out["path"] = out.pop("file_path")
    if n == "edit":
        if "old_str" not in out and "old_text" in out:
            out["old_str"] = out.pop("old_text")
        if "new_str" not in out and "new_text" in out:
            out["new_str"] = out.pop("new_text")
    return out


def _inject_tool_definitions(
    messages: list[dict], tools: list[dict]
) -> list[dict]:
    tool_descriptions = json.dumps(tools, indent=2)
    addendum = (
        f"\nAvailable tools:\n```json\n{tool_descriptions}\n```\n"
        + TOOL_SYSTEM_ADDENDUM
    )
    result = list(messages)
    if result and result[0].get("role") == "system":
        result[0] = {**result[0], "content": result[0]["content"] + addendum}
    else:
        result.insert(0, {"role": "system", "content": addendum.strip()})
    return result


def _find_matching_brace(s: str, start: int) -> int:
    """Index of the ``}`` matching the ``{`` at ``start``. ``-1`` if unmatched.

    Respects both "..." and '...' string literals (plus backslash escapes).
    Single-quoted strings are accepted because the quantized model
    sometimes emits them by mistake and we want to tolerate that.
    """
    if start < 0 or start >= len(s) or s[start] != "{":
        return -1
    depth = 0
    in_str: str | None = None
    escape = False
    i = start
    while i < len(s):
        ch = s[i]
        if in_str is not None:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == in_str:
                in_str = None
        else:
            if ch == '"' or ch == "'":
                in_str = ch
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return i
        i += 1
    return -1


_PSEUDO_QUOTE = '<|"|>'


def _normalize_pseudo_quotes(s: str) -> str:
    """Convert ``<|"|>...<|"|>`` pseudo-quote pairs into proper JSON strings.

    The Q4 quant treats ``<|"|>`` as a raw-string delimiter so it can
    embed unescaped real double-quotes inside, e.g. ``<|"|>className="x"<|"|>``.
    A naive ``.replace('<|"|>', '"')`` produces broken JSON full of
    stray ``"`` characters from the inner content. Instead we pair the
    delimiters up and emit each inner payload through ``json.dumps``,
    which handles quote/backslash/newline escaping correctly.

    Unterminated pseudo-quotes (the last pair missing its close, as
    happens when the model hits ``max_tokens`` mid-string) are treated
    as strings running to end-of-input -- better a salvageable truncated
    tool call than a silent failure.
    """
    out: list[str] = []
    i = 0
    while True:
        start = s.find(_PSEUDO_QUOTE, i)
        if start < 0:
            out.append(s[i:])
            break
        out.append(s[i:start])
        inner_start = start + len(_PSEUDO_QUOTE)
        end = s.find(_PSEUDO_QUOTE, inner_start)
        if end < 0:
            # Unterminated: emit the remainder as one JSON string and stop.
            out.append(json.dumps(s[inner_start:]))
            return "".join(out)
        out.append(json.dumps(s[inner_start:end]))
        i = end + len(_PSEUDO_QUOTE)
    return "".join(out)


def _split_string_regions(s: str) -> list[tuple[str, str]]:
    """Partition ``s`` into alternating ``('str', …)`` and ``('code', …)``
    regions so callers can apply text rewrites to the code portions only.

    Only *double-quoted* strings count as a string region. Single-quoted
    "strings" are left as code because they are NOT valid JSON and the
    whole point of ``_relax_json`` is to rewrite them into double-quoted
    form -- if we treated them as string regions we'd never touch them.

    Respects backslash escapes. A trailing unterminated string runs to
    end-of-input.
    """
    out: list[tuple[str, str]] = []
    buf: list[str] = []
    kind = "code"
    escape = False
    for ch in s:
        if kind == "code":
            if ch == '"':
                if buf:
                    out.append(("code", "".join(buf)))
                    buf = []
                buf.append(ch)
                kind = "str"
                continue
            buf.append(ch)
        else:
            buf.append(ch)
            if escape:
                escape = False
                continue
            if ch == "\\":
                escape = True
                continue
            if ch == '"':
                out.append(("str", "".join(buf)))
                buf = []
                kind = "code"
    if buf:
        out.append((kind, "".join(buf)))
    return out


def _relax_json(s: str) -> str:
    """Small, conservative JSON relaxations for common model mistakes.

    - ``<|"|>`` pseudo-quote pairs → properly-escaped JSON strings
    - unquoted object keys (``{path: ...}``) → double-quoted (``{"path": ...}``)
    - single-quoted keys/values → double-quoted
    - trailing commas before ``}`` / ``]`` → removed

    Crucially, all of these rewrites run on the *non-string* regions of
    the input. Without this guard, a string value containing text like
    ``"One setup choice: how much..."`` would have the word ``choice``
    mis-identified as an unquoted key and be rewritten to
    ``"One setup "choice": how much..."`` which breaks the whole blob.
    """
    s = _normalize_pseudo_quotes(s)

    def _rewrite_code(c: str) -> str:
        c = re.sub(
            r"(?<=[{,\s])([A-Za-z_][A-Za-z0-9_\-]*)\s*:",
            r'"\1":',
            c,
        )
        # single-quoted keys:  'name' :  ->  "name":
        c = re.sub(r"(?<=[{,\s])'([^'\\]*)'\s*:", r'"\1":', c)
        # single-quoted short string values (no embedded quotes/escapes).
        # Note: this one runs in code regions because it targets a ``:'``
        # boundary that only exists outside strings.
        c = re.sub(r":\s*'([^'\\\n]*)'", r': "\1"', c)
        # trailing commas
        c = re.sub(r",(\s*[}\]])", r"\1", c)
        return c

    parts: list[str] = []
    for kind, chunk in _split_string_regions(s):
        if kind == "code":
            parts.append(_rewrite_code(chunk))
        else:
            parts.append(chunk)
    return "".join(parts)


def _escape_raw_controls_in_strings(s: str) -> str:
    """Escape raw control characters that appear inside JSON string literals.

    Strict JSON forbids U+0000..U+001F inside string values, but the model
    frequently emits real newlines inside multi-line ``content`` fields
    (because that's how file contents naturally look) without escaping
    them. Without this fix, every ``write`` call that contains a literal
    newline blows up ``json.loads`` and the whole tool call is dropped.

    This pass walks ``s`` once, tracking string state (respecting ``\\"``
    and ``\\'`` escapes), and rewrites raw ``\\n``/``\\r``/``\\t``/other
    sub-0x20 chars as their ``\\n``/``\\r``/``\\t``/``\\u00XX`` escaped
    forms when they appear inside a string.
    """
    out: list[str] = []
    in_str: str | None = None
    escape = False
    for ch in s:
        if in_str is not None:
            if escape:
                out.append(ch)
                escape = False
                continue
            if ch == "\\":
                out.append(ch)
                escape = True
                continue
            if ch == in_str:
                out.append(ch)
                in_str = None
                continue
            if ch == "\n":
                out.append("\\n")
                continue
            if ch == "\r":
                out.append("\\r")
                continue
            if ch == "\t":
                out.append("\\t")
                continue
            o = ord(ch)
            if o < 0x20:
                out.append(f"\\u{o:04x}")
                continue
            out.append(ch)
        else:
            if ch == '"' or ch == "'":
                in_str = ch
            out.append(ch)
    return "".join(out)


def _escape_invalid_backslashes_in_strings(s: str) -> str:
    """Turn ``\\X`` inside JSON strings into ``\\\\X`` whenever ``X`` is not
    a valid JSON escape character.

    Q4 gemma-4 regularly embeds regex literals directly in its JSON args:
      ``{"pattern": "\\.md$"}`` — Python strings ``\\.`` — strict JSON rejects
    because ``\\.`` isn't one of ``\\" \\\\ \\/ \\b \\f \\n \\r \\t \\uXXXX``.
    We double the backslash so ``json.loads`` accepts it; the resulting
    value (``\\.md$``) is exactly what the regex engine expects anyway.
    """
    valid = set('"\\/bfnrtu')
    out: list[str] = []
    in_str: str | None = None
    i = 0
    n = len(s)
    while i < n:
        ch = s[i]
        if in_str is not None:
            if ch == "\\" and i + 1 < n:
                nxt = s[i + 1]
                if nxt in valid:
                    out.append(ch)
                    out.append(nxt)
                    i += 2
                    continue
                # Invalid escape — double the backslash so strict JSON
                # treats it as a literal "\\X" rather than erroring out.
                out.append("\\\\")
                i += 1
                continue
            if ch == in_str:
                in_str = None
            out.append(ch)
            i += 1
            continue
        if ch == '"' or ch == "'":
            in_str = ch
        out.append(ch)
        i += 1
    return "".join(out)


def _early_array_close_candidates(s: str):
    """Yield copies of ``s`` with a single suspicious early-array-close
    ``]`` removed, for recovery from the ``[{…}], {…}, {…}]`` pattern
    Q4 gemma-4 produces when it forgets the array is still open.

    Concretely we look for ``]`` (outside string literals) followed by
    ``,`` and then another container-start (``{``, ``[``, ``"``). In
    well-formed JSON that sequence only occurs when the array has really
    closed — but in gemma-4 misfires it's the telltale sign the model
    double-closed. Respects string literals (with backslash escapes) so
    stray ``]`` inside a string value are never touched.
    """
    in_str: str | None = None
    escape = False
    positions: list[int] = []
    i = 0
    n = len(s)
    while i < n:
        ch = s[i]
        if in_str is not None:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == in_str:
                in_str = None
            i += 1
            continue
        if ch == '"' or ch == "'":
            in_str = ch
            i += 1
            continue
        if ch == "]":
            j = i + 1
            while j < n and s[j] in " \t\r\n":
                j += 1
            if j < n and s[j] == ",":
                k = j + 1
                while k < n and s[k] in " \t\r\n":
                    k += 1
                if k < n and s[k] in '{["':
                    positions.append(i)
        i += 1
    for pos in positions:
        yield s[:pos] + s[pos + 1:]


def _try_json_loads_lenient(candidate: str) -> dict | None:
    """Try to parse ``candidate`` as JSON with several escalating relaxations.

    Order of attempts (each only runs if the previous failed):
      1. Strict ``json.loads``.
      2. Escape raw control chars inside string literals.
      3. Escape invalid ``\\X`` backslash escapes inside string literals
         (regex patterns like ``\\.`` embedded as-is by the model).
      4. Apply ``_relax_json`` (unquoted keys, single quotes, trailing commas).
      5..N. Combinations of the above so a single blob that needs both
         unquoted-key fixes AND invalid-backslash fixes still parses.
    """
    for transform in (
        lambda x: x,
        _escape_raw_controls_in_strings,
        _escape_invalid_backslashes_in_strings,
        _relax_json,
        lambda x: _escape_raw_controls_in_strings(_relax_json(x)),
        lambda x: _escape_invalid_backslashes_in_strings(_relax_json(x)),
        lambda x: _escape_invalid_backslashes_in_strings(
            _escape_raw_controls_in_strings(_relax_json(x))
        ),
    ):
        try:
            candidate2 = transform(candidate)
        except Exception:
            continue
        try:
            parsed = json.loads(candidate2)
        except json.JSONDecodeError:
            continue
        except Exception:
            continue
        return parsed if isinstance(parsed, dict) else None

    # Last-ditch recovery: Q4 gemma-4 occasionally closes an array early
    # and then keeps appending items (``[{…}], {…}, {…}]``). The transforms
    # above can't repair structure -- they only rewrite tokens -- so try
    # removing one suspicious early ``]`` at a time and re-running the
    # full ladder for each candidate. Conservative by design (only `]`
    # followed by `,` and another container-start is considered).
    fully_relaxed_base = _escape_invalid_backslashes_in_strings(
        _escape_raw_controls_in_strings(_relax_json(candidate))
    )
    for repaired in _early_array_close_candidates(fully_relaxed_base):
        try:
            parsed = json.loads(repaired)
        except json.JSONDecodeError:
            continue
        except Exception:
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


def _build_tool_call(name: str, raw_id: Any, inp: Any) -> dict | None:
    if not name:
        return None
    name = str(name).strip().lower()
    if isinstance(inp, str):
        try:
            inp = json.loads(inp)
        except json.JSONDecodeError:
            inp = {"raw": inp}
    if not isinstance(inp, dict):
        inp = {"raw": inp}
    inp = _normalize_tool_input_aliases(name, inp)
    tc_id = str(raw_id) if raw_id else f"tc_auto_{int(time.time() * 1000)}"
    return {"id": tc_id, "name": name, "input": inp}


def _try_parse_canonical_json(body: str) -> dict | None:
    s = body.strip()
    # Strip a leading ``` or ```json / ```tool_call fence if the model
    # wrapped the JSON in a code block. Matching trailing fence is best-
    # effort; _find_matching_brace below doesn't care about what follows.
    s = re.sub(r"^```(?:json|tool_call)?\s*", "", s)
    s = re.sub(r"\s*```\s*$", "", s)
    start = s.find("{")
    if start < 0:
        return None
    end = _find_matching_brace(s, start)
    if end >= 0:
        candidate = s[start:end + 1]
    else:
        # Truncated: no matching close brace. Normalize <|"|>...<|"|>
        # pseudo-quote pairs to real JSON strings FIRST -- otherwise the
        # balance checker will mistake literal `"` chars inside JSX
        # (className="...") for real quote delimiters and the brace
        # counting goes off. Then synthesize the missing closes so the
        # lenient parser gets a complete document. Better a partial
        # tool call (content cut off at the truncation point) than a
        # silent failure of the whole turn.
        normalized = _normalize_pseudo_quotes(s[start:])
        candidate = _complete_unterminated_json(normalized)
        if candidate is None:
            return None
    parsed = _try_json_loads_lenient(candidate)
    if not isinstance(parsed, dict):
        return None
    name = parsed.get("name") or parsed.get("tool") or ""
    inp = parsed.get("input")
    if inp is None:
        inp = parsed.get("arguments")
    if inp is None:
        inp = parsed.get("parameters", {})
    return _build_tool_call(name, parsed.get("id"), inp)


def _complete_unterminated_json(s: str) -> str | None:
    """Best-effort: close unbalanced brackets/strings at end of a truncated
    JSON blob. Returns the padded string, or ``None`` if the blob doesn't
    start with ``{``. Does NOT try to recover missing values / colons --
    only appends trailing ``"``, ``}``, ``]`` to rebalance.
    """
    if not s.startswith("{"):
        return None
    in_str: str | None = None
    escape = False
    stack: list[str] = []  # of '{' or '['
    for ch in s:
        if in_str is not None:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == in_str:
                in_str = None
        else:
            if ch == '"' or ch == "'":
                in_str = ch
            elif ch == "{":
                stack.append("{")
            elif ch == "[":
                stack.append("[")
            elif ch == "}" and stack and stack[-1] == "{":
                stack.pop()
            elif ch == "]" and stack and stack[-1] == "[":
                stack.pop()
    tail: list[str] = []
    if in_str is not None:
        tail.append(in_str)  # close the open string
    # Close unbalanced structures in LIFO order.
    for opener in reversed(stack):
        tail.append("}" if opener == "{" else "]")
    return s + "".join(tail)


def _try_parse_call_shorthand(body: str) -> dict | None:
    """Handle ``call:NAME{args}`` bodies the model emits without JSON wrapper."""
    s = body.strip()
    m = _CALL_SHORTHAND_RE.search(s)
    if not m:
        return None
    name = m.group(1)
    brace_start = m.start(2)
    end = _find_matching_brace(s, brace_start)
    if end >= 0:
        blob = s[brace_start:end + 1]
    else:
        # Truncated shorthand body. Normalize pseudo-quotes (which gives
        # us a real JSON string for any unterminated <|"|>...) and close
        # unbalanced brackets so we can still recover the partial args.
        normalized = _normalize_pseudo_quotes(s[brace_start:])
        blob = _complete_unterminated_json(normalized)
        if blob is None:
            return None
    args = _try_json_loads_lenient(blob)
    if not isinstance(args, dict):
        return None
    return _build_tool_call(name, None, args)


def _parse_tool_call_body(body: str) -> dict | None:
    body = _normalize_gemma_call_double_brace(body.strip())
    parsed = _try_parse_canonical_json(body)
    if parsed is not None:
        return parsed
    return _try_parse_call_shorthand(body)


# Heuristic detector for "the model tried to call a tool but we couldn't
# parse any of its attempts." Used by the agent loop to warn the user
# instead of silently ending the turn with no tool activity.
_TOOL_CALL_INTENT_RE = re.compile(
    r"("
    r"<tool_call>|</tool_call>|<\|?/?tool_call\|?>|"
    r"<tool_response>|</tool_response>|<\|?/?tool_response\|?>|"
    r"(?:^|\s)call\s*:\s*[A-Za-z_]|"
    r"(?:^|\s)response\s*:\s*[A-Za-z_]"
    r")",
    re.IGNORECASE | re.MULTILINE,
)


def _looks_like_failed_tool_call(content: str) -> bool:
    if not content:
        return False
    return bool(_TOOL_CALL_INTENT_RE.search(content))


def _log_failed_tool_call(raw: str) -> None:
    """Append the raw model output to ``.forge/tool_call_failures.log``.

    Best-effort: if we can't find a project root or the write fails, just
    swallow the error -- we never want debug logging to crash a turn.
    The file is JSON-lines so it's trivial to inspect later.
    """
    try:
        # Walk up from CWD looking for a .forge dir; fall back to ./.forge
        cwd = Path.cwd()
        target_dir: Path | None = None
        for candidate in [cwd, *cwd.parents]:
            if (candidate / ".forge").is_dir():
                target_dir = candidate / ".forge"
                break
        if target_dir is None:
            target_dir = cwd / ".forge"
            target_dir.mkdir(parents=True, exist_ok=True)

        log_path = target_dir / "tool_call_failures.log"
        entry = {
            "ts": time.time(),
            "raw": raw,
        }
        with log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _extract_tool_calls(content: str) -> tuple[list[dict], str]:
    """Extract tool calls from raw model output.

    Tolerant to several observed bad formats (see module docstring / the
    ``_TOOL_CALL_TAG_PAIRS`` and ``_try_parse_call_shorthand`` paths).
    Returns ``(tool_calls, content_with_blocks_removed)``.
    """
    content = _normalize_gemma_call_double_brace(content)
    tool_calls: list[dict] = []
    clean = content

    for open_tag, close_tag in _TOOL_CALL_TAG_PAIRS:
        pattern = re.compile(
            re.escape(open_tag) + r"(.*?)" + re.escape(close_tag),
            re.DOTALL,
        )

        def _sub(m: re.Match) -> str:
            tc = _parse_tool_call_body(m.group(1))
            if tc is not None:
                tool_calls.append(tc)
                return ""
            # Leave the block in clean output so the user can SEE why
            # parsing failed rather than getting a silently blank turn.
            return m.group(0)

        clean = pattern.sub(_sub, clean)

    # Strip hallucinated tool-response blocks. Do NOT try to parse them as
    # calls -- they're the model pretending to be the runtime, so their
    # contents are fabricated. We just want them out of the chat.
    for open_tag, close_tag in _TOOL_RESPONSE_TAG_PAIRS:
        pattern = re.compile(
            re.escape(open_tag) + r".*?" + re.escape(close_tag),
            re.DOTALL,
        )
        clean = pattern.sub("", clean)

    # Truncation-recovery: if the model hit max_tokens mid-tool-call the
    # closing marker never arrived, so the tag-pair loop above didn't
    # match anything. Try to salvage by locating an open marker in the
    # surviving content and parsing from there to end-of-string as a
    # best-effort body. `_normalize_pseudo_quotes` already handles
    # unterminated <|"|> strings by treating them as running-to-eof.
    if not tool_calls:
        tool_calls.extend(_recover_truncated_tool_calls(clean))
        if tool_calls:
            # Strip everything from the first recovered open marker to eof.
            cut = _first_open_marker_index(clean)
            if cut >= 0:
                clean = clean[:cut]

    # Last-resort: if we found no tagged blocks at all but the model
    # emitted bare `call:NAME{...}` shorthand, honour it.
    if not tool_calls:
        shorthand = _try_parse_call_shorthand(clean)
        if shorthand is not None:
            tool_calls.append(shorthand)
            # Strip the shorthand from clean content.
            m = _CALL_SHORTHAND_RE.search(clean)
            if m is not None:
                brace_start = m.start(2)
                end = _find_matching_brace(clean, brace_start)
                if end >= 0:
                    clean = (clean[:m.start()] + clean[end + 1:]).strip()

    return tool_calls, clean.strip()


_OPEN_TOOL_CALL_MARKERS: tuple[str, ...] = (
    "<|tool_call|>",
    "<|tool_call>",
    "<tool_call>",
    "```tool_call",
)


def _first_open_marker_index(s: str) -> int:
    """Return the index of the earliest tool-call open marker, or -1."""
    best = -1
    for m in _OPEN_TOOL_CALL_MARKERS:
        idx = s.find(m)
        if idx == -1:
            continue
        if best == -1 or idx < best:
            best = idx
    return best


def _recover_truncated_tool_calls(content: str) -> list[dict]:
    """Salvage a single tool call when the closing marker is missing.

    Only fires when the regular tag-pair extraction produced zero hits.
    Looks for any known open marker, treats everything after it as the
    body, and runs it through the same lenient parser used for well-
    terminated calls. Returns [] if nothing parsable can be recovered.
    """
    idx = _first_open_marker_index(content)
    if idx < 0:
        return []
    # Skip past the marker itself.
    for m in _OPEN_TOOL_CALL_MARKERS:
        if content.startswith(m, idx):
            body = content[idx + len(m):]
            tc = _parse_tool_call_body(body)
            return [tc] if tc is not None else []
    return []
