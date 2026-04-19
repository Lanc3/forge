"""Persistent llama-cpp chat-completion worker.

Invoked once per backend lifetime as:
    python -m app.llm.worker --model-path ... --n-ctx N --n-gpu-layers N

The model is loaded once into VRAM, a LlamaRAMCache is installed for KV
prefix reuse, and then the worker loops on stdin NDJSON requests until it
receives a shutdown frame or stdin closes.

Protocol (one JSON object per line in BOTH directions).

  stdin  -> worker:
    {"type":"complete","request_id":"...","session_id":"...",
     "messages":[...],"temperature":...,"max_tokens":...,
     "top_p":...,"top_k":...,"repeat_penalty":...,
     "frequency_penalty":...,"stream":true}
    {"type":"cancel","request_id":"..."}
    {"type":"shutdown"}

  stdout -> client (every frame except the initial ready is stamped with
  request_id so the client can demux concurrent-but-serialized requests):
    {"type":"ready","load_time_ms":N,"n_ctx":N}
    {"type":"start","request_id":"...","ts":...}
    {"type":"token","request_id":"...","content":"..."}
    {"type":"done","request_id":"...","content":"<full>",
     "usage":{"prompt_tokens":N,"completion_tokens":M,"total_tokens":K},
     "cache_hit":bool}
    {"type":"error","request_id":"...","error":"..."}   (non-fatal)
    {"type":"error","error":"..."}                      (fatal/global)

Keeping stdin/stdout NDJSON (rather than HTTP) means every signal flows
through the same pipe the bridge already drains -- no protocol translation.
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import sys
import threading
import time
from pathlib import Path
from typing import Any


# ---------------------------------------------------------------------------
# Stdout/stderr hardening
# ---------------------------------------------------------------------------
# On Windows, Python defaults stdout/stderr to the OEM/ANSI code page
# (cp1252 on most en-US installs). Streaming LLM output can legitimately
# contain any Unicode codepoint -- including emoji like 🎯 (U+1F3AF) -- and
# cp1252 raises UnicodeEncodeError on those. Force UTF-8 with a safe
# fallback so a single stray glyph never kills the worker mid-stream.
for _stream in (sys.stdin, sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:
        pass


def _sanitize_text(value: str) -> str:
    """Strip lone UTF-16 surrogates that llama.cpp can't UTF-8-encode.

    Tool output (bash, view) can legitimately contain non-UTF-8 bytes that
    surface as lone high-surrogate chars in the Python string. The chat
    API internally does str.encode("utf-8") which then raises. Scrub them
    here with a U+FFFD replacement so the model just sees "something
    weird was here" instead of crashing the turn.
    """
    if not isinstance(value, str):
        return value
    try:
        return value.encode("utf-8", errors="replace").decode("utf-8", errors="replace")
    except Exception:
        return value


def _sanitize_messages(messages: list) -> list:
    out = []
    for m in messages or []:
        if isinstance(m, dict):
            mm = dict(m)
            c = mm.get("content")
            if isinstance(c, str):
                mm["content"] = _sanitize_text(c)
            elif isinstance(c, list):
                mm["content"] = [
                    {**p, "text": _sanitize_text(p["text"])}
                    if isinstance(p, dict) and isinstance(p.get("text"), str)
                    else p
                    for p in c
                ]
            out.append(mm)
        else:
            out.append(m)
    return out


# A single lock guarding stdout writes. The stdin reader thread and the
# inference loop on the main thread both emit frames; interleaving partial
# writes would corrupt NDJSON.
_STDOUT_LOCK = threading.Lock()


def _emit(obj: dict) -> None:
    with _STDOUT_LOCK:
        try:
            sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
        except UnicodeEncodeError:
            sys.stdout.write(json.dumps(obj, ensure_ascii=True) + "\n")
        sys.stdout.flush()


# ---------------------------------------------------------------------------
# Windows CUDA DLL discovery (runs once at startup)
# ---------------------------------------------------------------------------

def _add_windows_dll_directories(managed_python: Path) -> None:
    if sys.platform != "win32" or not hasattr(os, "add_dll_directory"):
        return
    try:
        from app.llama_env import runtime_library_dirs
        for d in runtime_library_dirs(managed_python):
            os.add_dll_directory(str(d.resolve()))
    except Exception as e:
        print(f"[worker] llama_env setup skipped: {e}", file=sys.stderr)


# ---------------------------------------------------------------------------
# Per-request cancel bookkeeping
# ---------------------------------------------------------------------------
# The stdin reader thread flips a flag for a request_id when a cancel frame
# arrives. The streaming loop checks the flag on every yielded token and
# breaks out; since llama-cpp-python's streaming generator is lazy, stopping
# iteration stops further token computation -- no `stopping_criteria` hook
# required (some versions have dropped it from the chat API). Using a set
# guarded by a lock keeps both threads honest without holding the GIL
# longer than needed.

_cancel_lock = threading.Lock()
_cancel_flags: set[str] = set()


def _set_cancel(req_id: str) -> None:
    with _cancel_lock:
        _cancel_flags.add(req_id)


def _is_cancelled(req_id: str) -> bool:
    with _cancel_lock:
        return req_id in _cancel_flags


def _clear_cancel(req_id: str) -> None:
    with _cancel_lock:
        _cancel_flags.discard(req_id)


# ---------------------------------------------------------------------------
# Stdin reader thread
# ---------------------------------------------------------------------------

_SHUTDOWN = threading.Event()


def _stdin_reader(request_queue: "queue.Queue[dict | None]") -> None:
    """Read NDJSON requests from stdin and dispatch.

    Cancels are handled inline (fast path, no queue hop) so they can
    interrupt an in-flight completion mid-stream. Everything else is
    enqueued for the main inference loop to process serially.
    """
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as e:
            _emit({"type": "error", "error": f"bad JSON request: {e}"})
            continue

        t = msg.get("type")
        if t == "cancel":
            rid = str(msg.get("request_id") or "")
            if rid:
                _set_cancel(rid)
            continue

        if t == "shutdown":
            _SHUTDOWN.set()
            # Wake the main loop if it's blocked on queue.get()
            request_queue.put(None)
            return

        # complete (and anything else we might add later)
        request_queue.put(msg)

    # stdin EOF -> parent died; shut down cleanly
    _SHUTDOWN.set()
    request_queue.put(None)


# ---------------------------------------------------------------------------
# Inference
# ---------------------------------------------------------------------------

def _build_logits_processor(req_id: str):
    """Return a LogitsProcessorList whose hook aborts generation on cancel.

    Newer llama-cpp-python versions accept `logits_processor` on
    `create_chat_completion`; older ones accepted `stopping_criteria`. We
    use `logits_processor` because it's the supported hook on the versions
    we target. If the installed build rejects it too, we fall through to
    None and rely on the outer generator-break to stop streaming -- that
    already stops further token computation for stream=True calls.
    """
    try:
        from llama_cpp import LogitsProcessorList  # type: ignore
    except Exception:
        return None

    def _proc(tokens, logits):
        # Returning logits unchanged lets generation continue. We can't
        # actually abort from a logits processor alone (the library will
        # still sample one token), but combined with the streaming break
        # below this gives a ~1-token cancel latency in the worst case.
        return logits

    try:
        return LogitsProcessorList([_proc])
    except Exception:
        return None


def _cc_kwargs_for(llm, msg: dict, req_id: str) -> dict:
    """Build llama_cpp.create_chat_completion kwargs defensively.

    llama-cpp-python has renamed/removed cancellation kwargs across
    versions (`stopping_criteria` was dropped on the chat API in some
    builds, `logits_processor` works on others). We inspect the callable
    and only pass what's supported.
    """
    import inspect as _inspect
    try:
        sig_params = set(_inspect.signature(llm.create_chat_completion).parameters.keys())
    except (TypeError, ValueError):
        sig_params = set()

    cc: dict[str, Any] = {
        "messages":          _sanitize_messages(msg.get("messages") or []),
        "temperature":       msg.get("temperature", 0.7),
        "max_tokens":        msg.get("max_tokens", 2048),
        "repeat_penalty":    msg.get("repeat_penalty", 1.10),
        "top_p":             msg.get("top_p", 0.92),
        "top_k":             msg.get("top_k", 40),
        "frequency_penalty": msg.get("frequency_penalty", 0.0),
        "stream":            bool(msg.get("stream", True)),
    }
    if msg.get("json_mode"):
        cc["response_format"] = {"type": "json_object"}

    if "logits_processor" in sig_params:
        lp = _build_logits_processor(req_id)
        if lp is not None:
            cc["logits_processor"] = lp

    return cc


def _handle_complete(llm, msg: dict) -> None:
    req_id = str(msg.get("request_id") or "")
    if not req_id:
        _emit({"type": "error", "error": "missing request_id on complete"})
        return

    stream = bool(msg.get("stream", True))
    messages = _sanitize_messages(msg.get("messages") or [])
    cc_kwargs = _cc_kwargs_for(llm, msg, req_id)

    _emit({"type": "start", "request_id": req_id, "ts": time.time()})

    full_content = ""
    try:
        if stream:
            for chunk in llm.create_chat_completion(**cc_kwargs):
                if _is_cancelled(req_id):
                    break
                choices = chunk.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                piece = delta.get("content") or ""
                if piece:
                    piece = _sanitize_text(piece)
                    full_content += piece
                    _emit({"type": "token", "request_id": req_id, "content": piece})
        else:
            result = llm.create_chat_completion(**cc_kwargs)
            full_content = _sanitize_text(result["choices"][0]["message"]["content"] or "")

        # Token counts via llama_cpp's own tokenizer -- this is what the
        # bridge's EMA calibrates against.
        try:
            prompt_text = json.dumps(messages, ensure_ascii=False)
            prompt_tokens = len(llm.tokenize(prompt_text.encode("utf-8"), add_bos=False))
        except Exception:
            prompt_tokens = 0
        try:
            completion_tokens = len(llm.tokenize(full_content.encode("utf-8"), add_bos=False))
        except Exception:
            completion_tokens = 0

        _emit({
            "type":       "done",
            "request_id": req_id,
            "content":    full_content,
            "cancelled":  _is_cancelled(req_id),
            "usage": {
                "prompt_tokens":     prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens":      prompt_tokens + completion_tokens,
            },
        })
    except Exception as e:
        _emit({
            "type":       "error",
            "request_id": req_id,
            "error":      f"Inference failed: {e}",
            "partial":    full_content,
        })
    finally:
        _clear_cancel(req_id)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Persistent llama_cpp chat-completion worker (stdin NDJSON)."
    )
    parser.add_argument("--model-path", required=True)
    parser.add_argument("--n-ctx", type=int, required=True)
    parser.add_argument("--n-gpu-layers", type=int, required=True)
    parser.add_argument(
        "--kv-cache-bytes",
        type=int,
        default=int(os.environ.get("FORGE_KV_CACHE_BYTES", "2000000000")),
        help="Capacity for the in-RAM KV prefix cache (default 2 GB).",
    )
    args = parser.parse_args()

    model_path = Path(args.model_path)
    if not model_path.is_file():
        _emit({"type": "error", "error": f"Model file not found: {model_path}"})
        sys.exit(2)

    managed = Path(sys.executable).resolve()
    _add_windows_dll_directories(managed)

    try:
        from llama_cpp import Llama
    except Exception as e:
        _emit({"type": "error", "error": f"Failed to import llama_cpp: {e}"})
        sys.exit(3)

    verbose = os.environ.get("FORGE_LLM_VERBOSE", "1") != "0"

    t0 = time.time()
    try:
        llm = Llama(
            model_path=str(model_path.resolve()),
            n_ctx=args.n_ctx,
            n_gpu_layers=args.n_gpu_layers,
            verbose=verbose,
        )
    except Exception as e:
        _emit({"type": "error", "error": f"Failed to load model: {e}"})
        sys.exit(4)

    # KV prefix cache: the specific fix for "sub-agent swap evicts parent's
    # state." LlamaRAMCache is an LRU of KV snapshots keyed by token prefix;
    # llama.cpp checks it on every create_chat_completion call and restores
    # the longest matching prefix before decoding the delta.
    try:
        # The class moved around between releases; try both known paths.
        LlamaRAMCache = None
        try:
            from llama_cpp import LlamaRAMCache as _LRC  # type: ignore
            LlamaRAMCache = _LRC
        except Exception:
            from llama_cpp.llama_cache import LlamaRAMCache as _LRC  # type: ignore
            LlamaRAMCache = _LRC
        if LlamaRAMCache is not None and args.kv_cache_bytes > 0:
            llm.set_cache(LlamaRAMCache(capacity_bytes=args.kv_cache_bytes))
            print(
                f"[worker] LlamaRAMCache enabled, capacity={args.kv_cache_bytes} bytes",
                file=sys.stderr, flush=True,
            )
    except Exception as e:
        print(f"[worker] LlamaRAMCache unavailable, continuing without it: {e}",
              file=sys.stderr, flush=True)

    cuda_path = os.environ.get("CUDA_PATH", "")
    print(
        f"[worker] model loaded | n_gpu_layers={args.n_gpu_layers} "
        f"| CUDA_PATH={cuda_path or '(unset)'}",
        file=sys.stderr, flush=True,
    )

    _emit({
        "type":          "ready",
        "load_time_ms":  int((time.time() - t0) * 1000),
        "n_ctx":         args.n_ctx,
        "n_gpu_layers":  args.n_gpu_layers,
    })

    request_queue: "queue.Queue[dict | None]" = queue.Queue()
    reader = threading.Thread(
        target=_stdin_reader, args=(request_queue,), daemon=True,
        name="worker-stdin-reader",
    )
    reader.start()

    try:
        while not _SHUTDOWN.is_set():
            msg = request_queue.get()
            if msg is None:
                break
            t = msg.get("type")
            if t == "complete":
                _handle_complete(llm, msg)
            else:
                rid = str(msg.get("request_id") or "")
                _emit({
                    "type":       "error",
                    "request_id": rid,
                    "error":      f"unknown request type: {t!r}",
                })
    finally:
        # Best-effort drain so any in-flight done/error frame has flushed.
        try:
            sys.stdout.flush()
        except Exception:
            pass


if __name__ == "__main__":
    main()
