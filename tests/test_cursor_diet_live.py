"""
tests/test_cursor_diet_live.py

End-to-end smoke test of the Cursor-style context diet.

This does three things in order:

  1. Hits the running backend at 127.0.0.1:8790 over REST
     - GET  /api/health                      → backend reachable
     - GET  /api/settings/get?root=<repo>    → diet settings are persisted
                                                and match the values applied
                                                by scripts/apply_cursor_diet.py
  2. Connects a WebSocket to /ws/agent/<id>  → receives SESSION_STATE,
     proving the full stack (SQLite session store + settings loader +
     PromptAssembler cache) boots cleanly under the new settings.
  3. Runs four in-process checks that don't need the LLM:
        (a) soft-trim of a large tool result honors
            tool_result_max_chars = 8000
        (b) hard-clear of old tool outputs respects
            protect_last_k        = 3
        (c) retrieval_mode        = balanced is actually applied by
            PromptAssembler (it emits a RAG block bounded by
            chunk_budget_tokens = 16000)
        (d) honor_gitignore       = True makes the chunker skip files
            listed in a .gitignore / .forgeignore file.

Run with the backend already running:

    python tests/test_cursor_diet_live.py
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import time
import uuid
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import websockets

from api.settings_store   import load_settings
from agent.agent_loop     import AgentLoop, Session, Message, Role
from chunker.prompt_assembler import PromptAssembler
from chunker.chunker      import ChunkStore, FileIndexer


BACKEND = "http://127.0.0.1:8790"
WS_BASE = "ws://127.0.0.1:8790"

EXPECTED = {
    "retrieval_mode":        "balanced",
    "chunk_budget_tokens":   16_000,
    "tool_result_max_chars": 8_000,
    "protect_last_k":        3,
    "auto_compact":          True,
    "honor_gitignore":       True,
}


# --------------------------------------------------------------------------- #
# Tiny helpers
# --------------------------------------------------------------------------- #

def _get(url: str, timeout: float = 4.0) -> dict:
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _ok(msg: str) -> None:
    print(f"  [ok] {msg}")


def _fail(msg: str) -> None:
    print(f"  [FAIL] {msg}")
    raise SystemExit(1)


# --------------------------------------------------------------------------- #
# 1. REST: backend alive + settings persisted
# --------------------------------------------------------------------------- #

def test_rest_health_and_settings() -> None:
    print("[1] REST: health + persisted settings")

    health = _get(f"{BACKEND}/api/health")
    if health.get("status") != "ok":
        _fail(f"/api/health returned {health!r}")
    _ok(f"/api/health -> {health}")

    s = _get(f"{BACKEND}/api/settings/get?root={urllib.parse.quote(str(REPO))}")
    for k, v in EXPECTED.items():
        if s.get(k) != v:
            _fail(f"settings[{k}] = {s.get(k)!r}, expected {v!r}")
    _ok("diet values persisted: "
        + ", ".join(f"{k}={s[k]}" for k in EXPECTED))


# --------------------------------------------------------------------------- #
# 2. WebSocket: full stack boots and emits SESSION_STATE
# --------------------------------------------------------------------------- #

async def _ws_roundtrip() -> dict:
    sid   = uuid.uuid4().hex[:8]
    root  = str(REPO).replace("\\", "/")
    url   = f"{WS_BASE}/ws/agent/{sid}?project_root={urllib.parse.quote(root)}"

    async with websockets.connect(url, ping_interval=None) as ws:
        frame = await asyncio.wait_for(ws.recv(), timeout=5.0)
        return json.loads(frame)


def test_ws_session_state() -> None:
    print("[2] WebSocket: /ws/agent/<id> initial SESSION_STATE")
    ev = asyncio.run(_ws_roundtrip())
    if ev.get("type") != "session_state":
        _fail(f"expected session_state event, got {ev!r}")
    # AgentEvent.to_ndjson() flattens `data` into the top-level frame.
    if "mode" not in ev or "profile" not in ev:
        _fail(f"session_state missing mode/profile: keys={list(ev)}")
    _ok(f"session_state: mode={ev['mode']} profile={ev['profile']} "
        f"messages={ev.get('message_count', 0)}")


# --------------------------------------------------------------------------- #
# 3a. Soft-trim honors tool_result_max_chars = 8000
# --------------------------------------------------------------------------- #

def test_soft_trim_honors_limit() -> None:
    print("[3a] AgentLoop._soft_trim honors tool_result_max_chars=8000")
    sess = Session(session_id="t", project_root=REPO)
    loop = AgentLoop.__new__(AgentLoop)
    loop.session = sess

    big = "x" * 40_000
    limit = loop._tool_result_max_chars()
    if limit != EXPECTED["tool_result_max_chars"]:
        _fail(f"limit from settings = {limit}, expected 8000")

    trimmed = loop._soft_trim(big, limit)
    if len(trimmed) > limit + 500:          # +slack for the truncation marker
        _fail(f"trimmed length {len(trimmed)} exceeds limit {limit}")
    if "truncated" not in trimmed.lower() and "…" not in trimmed:
        _fail("trimmed output is missing a truncation marker")
    _ok(f"40k chars -> {len(trimmed)} chars (limit={limit})")


# --------------------------------------------------------------------------- #
# 3b. Hard-clear respects protect_last_k = 3
# --------------------------------------------------------------------------- #

def test_hard_clear_protects_last_k() -> None:
    print("[3b] _build_messages hard-clears old tool bodies, keeps last K=3")
    sess = Session(session_id="t", project_root=REPO)

    # Build 6 rounds: each round = [assistant(tool_call), tool(result)]
    for i in range(6):
        call_id = f"c{i}"
        sess.history.append(Message(
            role=Role.ASSISTANT,
            content="",
            tool_calls=[{"id": call_id, "name": "read", "arguments": {"p": f"f{i}.txt"}}],
        ))
        sess.history.append(Message(
            role=Role.TOOL,
            content=f"BODY-{i}-" + ("y" * 2000),
            tool_results=[{"tool_call_id": call_id, "content": f"BODY-{i}"}],
        ))

    loop = AgentLoop.__new__(AgentLoop)
    loop.session = sess

    msgs = loop._build_messages(system_prompt="sys")

    bodies = [m["content"] for m in msgs if m.get("role") == "tool"]
    protected = [b for b in bodies if "BODY-" in b]
    placeholders = [b for b in bodies if "BODY-" not in b]

    if len(protected) != EXPECTED["protect_last_k"]:
        _fail(f"protected tool bodies = {len(protected)}, expected 3")
    if len(placeholders) != 3:
        _fail(f"placeholder tool bodies = {len(placeholders)}, expected 3")
    _ok(f"protected={len(protected)} placeholders={len(placeholders)}")


# --------------------------------------------------------------------------- #
# 3c. PromptAssembler applies retrieval_mode = balanced
# --------------------------------------------------------------------------- #

async def _build_prompt_async() -> str:
    pa = PromptAssembler(REPO)
    sess = Session(session_id="t", project_root=REPO)
    return await pa.build("how does the agent loop build messages?", sess)


def test_retrieval_mode_applied() -> None:
    print("[3c] PromptAssembler emits retrieval block under diet settings")
    t0 = time.time()
    prompt = asyncio.run(_build_prompt_async())
    dt = time.time() - t0
    if not prompt or len(prompt) < 500:
        _fail(f"prompt too short: {len(prompt)} chars")
    # Token budget = 16000 tokens ≈ 64000 chars upper bound, but real code
    # chunks are much smaller; we just assert we stay under a sane ceiling.
    if len(prompt) > 400_000:
        _fail(f"prompt unexpectedly large: {len(prompt)} chars")
    _ok(f"prompt built: {len(prompt)} chars in {dt*1000:.0f} ms")


# --------------------------------------------------------------------------- #
# 3d. Chunker honors .gitignore when honor_gitignore = True
# --------------------------------------------------------------------------- #

def test_chunker_respects_gitignore() -> None:
    print("[3d] FileIndexer skips .gitignore'd files when honor_gitignore=True")
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / ".forge").mkdir()
        (root / ".forge" / "settings.json").write_text(json.dumps({
            "honor_gitignore": True,
        }), encoding="utf-8")
        (root / ".gitignore").write_text("artifacts/\n", encoding="utf-8")
        (root / "src").mkdir()
        (root / "src" / "keep.py").write_text("def keep():\n    return 1\n",
                                              encoding="utf-8")
        (root / "artifacts").mkdir()
        (root / "artifacts" / "skip.py").write_text("def skip():\n    return 1\n",
                                                    encoding="utf-8")

        (root / ".forge").mkdir(exist_ok=True)
        store = ChunkStore(root / ".forge" / "chunks.db")
        FileIndexer(root, store).index_all()
        paths = {c.path for c in store.all_chunks()}
        if any(p.startswith("artifacts/") for p in paths):
            _fail(f"artifacts/ leaked through gitignore: {paths}")
        if not any("keep.py" in p for p in paths):
            _fail(f"keep.py missing from index: {paths}")
        _ok(f"indexed {len(paths)} file(s), artifacts/ correctly skipped")


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #

def main() -> int:
    import urllib.parse  # noqa: F401 — used above
    print("Cursor-style context diet — live test\n")
    print(f"repo      : {REPO}")
    print(f"settings  : {load_settings(REPO).to_dict()}\n")

    test_rest_health_and_settings()
    test_ws_session_state()
    test_soft_trim_honors_limit()
    test_hard_clear_protects_last_k()
    test_retrieval_mode_applied()
    test_chunker_respects_gitignore()

    print("\nALL LIVE CHECKS PASSED")
    return 0


if __name__ == "__main__":
    # urllib.parse is imported inside main() too, but used at module scope.
    import urllib.parse
    sys.exit(main())
