"""
Smoke test — exercises everything that doesn't need llama_cpp.
Runs the full chunker → scorer → prompt assembler pipeline against
a fake mini project, plus every tool, plus MemPalace.

Also covers the persistent-worker transport (LlmSupervisor +
LlmBridge) using a fake stdin/stdout worker so the real protocol
is exercised without requiring llama-cpp-python.
"""
import shutil
import sys
import tempfile
import textwrap
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _build_fake_project(root: Path) -> None:
    (root / "src").mkdir()
    (root / "src" / "auth.py").write_text('''"""Authentication module."""
class AuthService:
    def __init__(self, db):
        self.db = db
    def login(self, username, password):
        user = self.db.find_user(username)
        if user and user.check_password(password):
            return self._issue_token(user)
        return None
    def _issue_token(self, user):
        return f"token_{user.id}"
''')
    (root / "src" / "db.py").write_text('''"""Database helpers."""
class Database:
    def find_user(self, username):
        return None
''')
    (root / "README.md").write_text("# Project\nA test project for forge.\n")
    (root / "tests").mkdir()
    (root / "tests" / "test_auth.py").write_text('''def test_login():
    assert True
''')


def test_tools(project_root):
    print("\n[tools]")
    from tools.tool_registry import ToolRegistry, ToolCall

    reg = ToolRegistry.with_default_tools(project_root)
    tools = [t["name"] for t in reg.all_infos()]
    assert "bash" in tools and "view" in tools and "edit" in tools
    print(f"  registered: {tools}")

    # view
    result = reg.run(ToolCall(id="1", name="view", input={"path": "src/auth.py"}))
    assert not result.is_error and "AuthService" in result.content
    print(f"  view ok ({len(result.content)} chars)")

    # glob
    result = reg.run(ToolCall(id="2", name="glob", input={"pattern": "**/*.py"}))
    assert not result.is_error and "auth.py" in result.content
    print(f"  glob ok ({result.metadata.get('count')} matches)")

    # grep
    result = reg.run(ToolCall(id="3", name="grep", input={"pattern": "AuthService"}))
    assert not result.is_error and "auth.py" in result.content
    print(f"  grep ok ({result.metadata.get('count')} matches)")

    # edit
    result = reg.run(ToolCall(id="4", name="edit", input={
        "path": "src/auth.py",
        "old_str": 'return f"token_{user.id}"',
        "new_str": 'return f"jwt_{user.id}_{int(time.time())}"',
        "session_id": "smoke",
    }))
    assert not result.is_error
    patch_id = result.metadata["patch_id"]
    print(f"  edit ok (patch {patch_id})")

    # verify edit was applied
    after = (project_root / "src" / "auth.py").read_text()
    assert 'jwt_{user.id}' in after
    print(f"  edit applied correctly")

    # write
    result = reg.run(ToolCall(id="5", name="write", input={
        "path": "src/new_file.py",
        "content": "print('created')\n",
        "session_id": "smoke",
    }))
    assert not result.is_error and (project_root / "src" / "new_file.py").exists()
    print(f"  write ok")

    # permission denied case — unknown tool name
    result = reg.run(ToolCall(id="6", name="unknown", input={}))
    assert result.is_error
    print(f"  unknown tool properly errors")


def test_permission_gate():
    print("\n[permission gate]")
    from tools.permission_gate import PermissionGate, PermissionDecision
    from tools.tool_registry import ToolCall

    g = PermissionGate()
    assert g.check(ToolCall("1", "bash",  {"command": "ls"})) == PermissionDecision.PROMPT
    assert g.check(ToolCall("2", "view",  {"path": "x"}))     == PermissionDecision.ALLOW
    assert g.check(ToolCall("3", "edit",  {"path": "x"}))     == PermissionDecision.ALLOW
    assert g.check(ToolCall("4", "write", {"path": "x"}))     == PermissionDecision.ALLOW
    assert g.check(ToolCall("5", "glob",  {"pattern": "*"}))  == PermissionDecision.ALLOW
    assert g.check(ToolCall("6", "grep",  {"pattern": "x"}))  == PermissionDecision.ALLOW
    print(f"  all 6 gate rules correct")


def test_memory(project_root):
    print("\n[memory]")
    from memory.memory_store import MemoryStore
    from memory.memory_tools import MemoryWriteTool, MemoryReadTool
    from tools.tool_registry import ToolCall

    # Direct store
    store = MemoryStore(project_root / ".forge" / "memory.db")
    store.upsert("AuthService", "Lives in src/auth.py. Handles login via db.find_user.", "file_location")
    store.upsert("test_command", "pytest tests/", "build_command")
    all_facts = store.all_facts()
    assert len(all_facts) == 2
    print(f"  stored {len(all_facts)} facts directly")

    # Write tool
    wt = MemoryWriteTool(project_root)
    result = wt.run(ToolCall(id="w1", name="memory_write", input={
        "key": "DatabaseClass",
        "value": "src/db.py — find_user() returns None (placeholder)",
        "category": "file_location",
    }))
    assert not result.is_error
    print(f"  wrote via tool: {result.content}")

    # Read tool — by key
    rt = MemoryReadTool(project_root)
    result = rt.run(ToolCall(id="r1", name="memory_read", input={"key": "AuthService"}))
    assert "AuthService" in result.content
    print(f"  read by key ok")

    # Read tool — search
    result = rt.run(ToolCall(id="r2", name="memory_read", input={"search": "src/"}))
    assert result.metadata.get("count", 0) >= 2
    print(f"  search ok ({result.metadata['count']} results)")


def test_chunker(project_root):
    print("\n[chunker]")
    from chunker.chunker import ChunkStore, FileIndexer

    store = ChunkStore(project_root / ".forge" / "chunks.db")
    indexer = FileIndexer(project_root, store)
    count = indexer.index_all()
    assert count > 0
    print(f"  indexed {count} chunks")

    chunks = store.all_chunks()
    paths = {c.path for c in chunks}
    assert "src/auth.py" in paths
    print(f"  unique paths: {len(paths)}")


def test_relevance(project_root):
    print("\n[relevance scorer]")
    from chunker.chunker import ChunkStore
    from chunker.relevance_scorer import RelevanceScorer

    store = ChunkStore(project_root / ".forge" / "chunks.db")
    scorer = RelevanceScorer(store)
    scorer.rebuild()

    # Query that should surface auth.py
    results = scorer.score("how does the AuthService login work", token_budget=5000)
    assert len(results) > 0
    top = results[0]
    assert "auth" in top.chunk.path.lower()
    print(f"  top result for 'AuthService login' = {top.chunk.path} (score {top.score:.3f})")

    # Query that should surface db.py
    results = scorer.score("find_user database lookup", token_budget=5000)
    assert len(results) > 0
    top_paths = [r.chunk.path for r in results[:3]]
    assert any("db" in p or "auth" in p for p in top_paths)
    print(f"  top results for 'find_user database' = {top_paths}")

    # Budget enforcement
    results = scorer.score("AuthService", token_budget=100)
    total = sum(r.chunk.token_count for r in results)
    assert total <= 100
    print(f"  budget of 100 tokens held: {total} used")


def test_summarizer_format():
    """Validates the summarizer messages format without calling llama_cpp."""
    print("\n[summarizer format]")
    from summarizer.summarizer import Summarizer, SUMMARIZER_SYSTEM_PROMPT, SUMMARIZER_USER_PROMPT
    assert "coding assistant" in SUMMARIZER_SYSTEM_PROMPT.lower()
    assert "continue" in SUMMARIZER_USER_PROMPT.lower()
    print(f"  prompts look reasonable")


def test_tool_call_parsing():
    print("\n[tool-call parsing]")
    from agent.llm_bridge import _extract_tool_calls, _inject_tool_definitions

    raw = """Let me look at that file.
<tool_call>
{"name": "view", "id": "tc_1", "input": {"path": "src/auth.py"}}
</tool_call>"""
    calls, clean = _extract_tool_calls(raw)
    assert len(calls) == 1 and calls[0]["name"] == "view"
    assert "<tool_call>" not in clean
    print(f"  extracted {len(calls)} call(s) cleanly")

    # Multiple calls
    raw2 = """<tool_call>{"name":"glob","id":"1","input":{"pattern":"*.py"}}</tool_call>
<tool_call>{"name":"grep","id":"2","input":{"pattern":"foo"}}</tool_call>"""
    calls, _ = _extract_tool_calls(raw2)
    assert len(calls) == 2
    print(f"  two parallel calls extracted ok")

    # Injection
    messages = [{"role": "system", "content": "base"}]
    tools = [{"name": "view", "description": "read"}]
    injected = _inject_tool_definitions(messages, tools)
    assert "Available tools" in injected[0]["content"]
    print(f"  tool definitions injected into system prompt")


def test_tool_call_stream_filter():
    """Tool-call XML must not leak into streamed content tokens."""
    print("\n[tool-call stream filter]")
    from agent.llm_bridge import _ToolCallTokenFilter

    f = _ToolCallTokenFilter()
    parts: list[str] = []
    for ch in "hi<tool_call>{\"x\":1}</tool_call>bye":
        parts.extend(f.feed(ch))
    parts.extend(f.flush())
    joined = "".join(parts)
    assert "<tool_call>" not in joined and "</tool_call>" not in joined
    assert joined == "hibye"

    f2 = _ToolCallTokenFilter()
    chunks = ["pre ", "<tool_", "call>", '{"n":1}', "</tool_call>", " tail"]
    out2: list[str] = []
    for c in chunks:
        out2.extend(f2.feed(c))
    out2.extend(f2.flush())
    assert "".join(out2) == "pre  tail"
    print("  split-tag filtering ok")


def test_modes():
    print("\n[modes]")
    from agent.modes import Mode, system_prompt_for, allowed_tools
    assert "autonomous" in system_prompt_for(Mode.AGENT).lower() or "agent" in system_prompt_for(Mode.AGENT).lower()
    assert "plan" in system_prompt_for(Mode.PLAN).lower()
    assert "read-only" in system_prompt_for(Mode.ASK).lower()
    all_tools = ["bash", "view", "edit", "write", "glob", "grep", "todo_write"]
    assert "bash"  in allowed_tools(Mode.AGENT, all_tools)
    assert "bash"  not in allowed_tools(Mode.PLAN, all_tools)
    assert "edit"  not in allowed_tools(Mode.ASK, all_tools)
    assert "view"  in allowed_tools(Mode.PLAN, all_tools)
    print("  agent / plan / ask filter tool sets correctly")


def test_permission_gate_modes():
    print("\n[permission gate modes]")
    from tools.permission_gate import PermissionGate, PermissionDecision
    from tools.tool_registry import ToolCall
    from agent.modes import Mode

    g_agent = PermissionGate(mode=Mode.AGENT)
    g_plan  = PermissionGate(mode=Mode.PLAN)
    g_ask   = PermissionGate(mode=Mode.ASK)

    write_call = ToolCall("1", "write", {"path": "x"})
    bash_call  = ToolCall("2", "bash",  {"command": "ls"})
    view_call  = ToolCall("3", "view",  {"path": "x"})

    assert g_agent.check(write_call) == PermissionDecision.ALLOW
    assert g_plan.check(write_call)  == PermissionDecision.DENY
    assert g_ask.check(write_call)   == PermissionDecision.DENY
    assert g_agent.check(bash_call)  == PermissionDecision.PROMPT
    assert g_plan.check(bash_call)   == PermissionDecision.DENY
    assert g_ask.check(bash_call)    == PermissionDecision.DENY
    assert g_plan.check(view_call)   == PermissionDecision.ALLOW
    assert g_ask.check(view_call)    == PermissionDecision.ALLOW
    print("  mode-aware gate correct for agent/plan/ask")


def test_thinking_parser():
    print("\n[thinking parser]")
    from agent.llm_bridge import _ThinkStreamParser
    p = _ThinkStreamParser()
    out = []
    out += p.feed("Hello <thi")
    out += p.feed("nk>secret ")
    out += p.feed("reasoning</think> world")
    out += p.flush()
    kinds = [(k, t) for (k, t) in out if t]
    joined_content  = "".join(t for (k, t) in kinds if k == "content")
    joined_thinking = "".join(t for (k, t) in kinds if k == "thinking")
    assert "Hello " in joined_content
    assert "world" in joined_content
    assert "secret reasoning" in joined_thinking
    print("  <think>...</think> across chunk boundaries split correctly")


def test_rules_loader(project_root):
    print("\n[rules loader]")
    (project_root / "AGENTS.md").write_text("# Agents\nNever touch foo.py.\n", encoding="utf-8")
    rules_dir = project_root / ".cursor" / "rules"
    rules_dir.mkdir(parents=True, exist_ok=True)
    (rules_dir / "typescript.md").write_text("Use React 18 features only.", encoding="utf-8")

    from agent.rules_loader import load_rules
    rs = load_rules(project_root)
    names = [r.name for r in rs.rules]
    assert any("AGENTS.md" in n for n in names)
    assert any("typescript.md" in n for n in names)
    text = rs.active_text()
    assert "Never touch foo.py" in text
    assert "React 18" in text
    print(f"  loaded {len(rs.rules)} rule files")


def test_skills_discovery():
    print("\n[skills]")
    from agent.skills import discover_skills
    s = discover_skills()
    names = [sk.name for sk in s.skills]
    print(f"  discovered {len(names)} default skills: {names[:5]}{'...' if len(names)>5 else ''}")
    assert isinstance(s.system_addendum(), str)


def test_todo_tool():
    print("\n[todo tool]")
    from tools.todo_tool import TodoWriteTool
    from tools.tool_registry import ToolCall
    received = []
    tool = TodoWriteTool(session_id="s1", on_change=lambda p: received.append(p))
    result = tool.run(ToolCall("t1", "todo_write", {
        "todos": [
            {"id": "1", "content": "read file", "status": "completed"},
            {"id": "2", "content": "edit file", "status": "in_progress"},
        ],
    }))
    assert not result.is_error
    assert received and len(received[0]["items"]) == 2
    print("  todo_write fires on_change callback and returns summary")


# ---------------------------------------------------------------------------
# Persistent-worker protocol tests
#
# These spin up a fake worker subprocess that speaks the same NDJSON
# protocol the real gemma4_backend/app/llm/worker.py does, so the
# LlmSupervisor + LlmBridge plumbing is exercised end-to-end without
# needing llama_cpp or a GPU. The fake worker is a standalone script we
# drop into a temp backend_root that looks like:
#   backend_root/
#     app/
#       __init__.py
#       llm/
#         __init__.py
#         worker.py   <-- the fake
# ---------------------------------------------------------------------------

_FAKE_WORKER_BASIC = r'''
import json, sys, threading, time

_OUT_LOCK = threading.Lock()
def emit(o):
    line = json.dumps(o) + "\n"
    with _OUT_LOCK:
        sys.stdout.write(line); sys.stdout.flush()

emit({"type": "ready", "load_time_ms": 1, "n_ctx": 1024, "n_gpu_layers": 0})

cancel_flags = set()
lock = threading.Lock()
STREAM_MODE = "short"  # overridden by env below

import os
STREAM_MODE = os.environ.get("FAKE_WORKER_STREAM", "short")

def do_complete(msg):
    rid = msg["request_id"]
    emit({"type": "start", "request_id": rid, "ts": time.time()})
    if STREAM_MODE == "long":
        tokens = ["tok%d " % i for i in range(50)]
        delay = 0.02
    else:
        tokens = ["hello", " ", "world"]
        delay = 0.005
    content = ""
    for tok in tokens:
        with lock:
            if rid in cancel_flags:
                break
        emit({"type": "token", "request_id": rid, "content": tok})
        content += tok
        time.sleep(delay)
    emit({
        "type": "done", "request_id": rid, "content": content,
        "cancelled": rid in cancel_flags,
        "usage": {"prompt_tokens": 5, "completion_tokens": len(tokens), "total_tokens": 5 + len(tokens)},
    })

for line in sys.stdin:
    line = line.strip()
    if not line: continue
    try:
        msg = json.loads(line)
    except Exception:
        continue
    t = msg.get("type")
    if t == "shutdown":
        break
    if t == "cancel":
        with lock:
            cancel_flags.add(msg.get("request_id", ""))
        continue
    if t == "complete":
        threading.Thread(target=do_complete, args=(msg,), daemon=True).start()
'''

_FAKE_WORKER_CRASHY = r'''
import os, sys, json, time
marker = os.path.join(os.path.dirname(__file__), "..", "crashed_once.flag")
if not os.path.exists(marker):
    open(marker, "w").close()
    sys.exit(7)
sys.stdout.write(json.dumps({"type":"ready","load_time_ms":1,"n_ctx":1024})+"\n")
sys.stdout.flush()
for line in sys.stdin:
    if not line.strip(): continue
    try: msg = json.loads(line)
    except: continue
    if msg.get("type") == "shutdown": break
'''


def _install_fake_worker(backend_root: Path, script: str) -> None:
    (backend_root / "app").mkdir(parents=True, exist_ok=True)
    (backend_root / "app" / "__init__.py").write_text("", encoding="utf-8")
    (backend_root / "app" / "llm").mkdir(parents=True, exist_ok=True)
    (backend_root / "app" / "llm" / "__init__.py").write_text("", encoding="utf-8")
    (backend_root / "app" / "llm" / "worker.py").write_text(script, encoding="utf-8")


def _reset_supervisor():
    """Module-level supervisor singleton has to be cleared between tests."""
    import agent.llm_bridge as lb
    try:
        if lb._SHARED_SUPERVISOR is not None:
            lb._SHARED_SUPERVISOR.shutdown(timeout=2.0)
    except Exception:
        pass
    lb._SHARED_SUPERVISOR = None


def test_persistent_worker_roundtrip():
    print("\n[persistent worker: happy-path roundtrip]")
    import agent.llm_bridge as lb
    _reset_supervisor()

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _install_fake_worker(root, _FAKE_WORKER_BASIC)
        model_file = root / "fake_model.bin"
        model_file.write_bytes(b"")   # presence check only
        sup = lb.get_supervisor(
            model_path=model_file,
            python_exe=Path(sys.executable),
            backend_root=root,
            n_ctx=1024,
            n_gpu_layers=0,
        )
        sup.start()
        assert sup.await_ready(timeout=15.0), "worker failed to report ready"
        assert sup.state() == lb.WorkerState.READY

        bridge = lb.LlmBridge(
            model_path=model_file, python_exe=Path(sys.executable),
            backend_root=root, n_ctx=1024, n_gpu_layers=0,
        )

        tokens = []
        from agent.inference_profiles import GEMMA4_GENERAL
        result = bridge.complete(
            [{"role": "user", "content": "hi"}],
            GEMMA4_GENERAL,
            on_token=lambda piece, kind: tokens.append((kind, piece)),
            session_id="sess-A",
        )
        assert result["content"] == "hello world", f"got {result['content']!r}"
        assert result["finish_reason"] == "end_turn"
        assert result["usage"]["completion_tokens"] == 3
        assert tokens and all(k == "content" for (k, _) in tokens)
        print(f"  roundtrip ok: {len(tokens)} tokens, content={result['content']!r}")

        _reset_supervisor()


def test_persistent_worker_cancel():
    print("\n[persistent worker: cancel stops mid-stream]")
    import agent.llm_bridge as lb
    import os as _os
    _reset_supervisor()

    # Make the fake worker emit many tokens slowly so the cancel has time
    # to race through stdin and interrupt mid-stream.
    _os.environ["FAKE_WORKER_STREAM"] = "long"
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _install_fake_worker(root, _FAKE_WORKER_BASIC)
        model_file = root / "fake_model.bin"; model_file.write_bytes(b"")
        sup = lb.get_supervisor(
            model_path=model_file, python_exe=Path(sys.executable),
            backend_root=root, n_ctx=1024, n_gpu_layers=0,
        )
        sup.start()
        assert sup.await_ready(timeout=15.0)

        bridge = lb.LlmBridge(
            model_path=model_file, python_exe=Path(sys.executable),
            backend_root=root, n_ctx=1024, n_gpu_layers=0,
        )

        # Cancel as soon as we see the first token.
        first_seen = threading.Event()
        def on_tok(piece, kind):
            first_seen.set()

        from agent.inference_profiles import GEMMA4_GENERAL
        def do_call():
            return bridge.complete(
                [{"role": "user", "content": "stream lots"}],
                GEMMA4_GENERAL,
                on_token=on_tok,
                session_id="sess-B",
            )

        result_box: dict = {}
        def runner():
            result_box["r"] = do_call()

        t = threading.Thread(target=runner); t.start()
        assert first_seen.wait(timeout=5.0), "never saw first token"
        bridge.cancel_current("sess-B")
        t.join(timeout=5.0)
        assert not t.is_alive(), "complete() did not return after cancel"
        r = result_box.get("r")
        assert r is not None
        # Fake worker in "long" mode emits 50 tokens at 20ms each (~1s total);
        # cancel should typically interrupt well before all 50 arrive.
        emitted = r["content"].count("tok")
        assert emitted < 50, f"cancel didn't interrupt: got {emitted} tokens"
        print(f"  cancel ok, interrupted after {emitted}/50 tokens")

        _reset_supervisor()
        _os.environ.pop("FAKE_WORKER_STREAM", None)


def test_persistent_worker_restart_on_crash():
    print("\n[persistent worker: supervisor restarts on crash]")
    import agent.llm_bridge as lb
    _reset_supervisor()

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _install_fake_worker(root, _FAKE_WORKER_CRASHY)
        model_file = root / "fake_model.bin"; model_file.write_bytes(b"")

        # Tighten backoff so the test doesn't sit around.
        lb.LlmSupervisor.RESTART_BACKOFF = (0.05, 0.05, 0.05, 0.05, 0.05)
        sup = lb.get_supervisor(
            model_path=model_file, python_exe=Path(sys.executable),
            backend_root=root, n_ctx=1024, n_gpu_layers=0,
        )

        states: list[str] = []
        evt = threading.Event()
        def listener(state, data):
            states.append(state)
            if state == lb.WorkerState.READY:
                evt.set()
        sup.add_listener(listener)

        sup.start()
        # Wait up to 15s for the supervisor to respawn and reach READY.
        ok = evt.wait(timeout=15.0)
        assert ok, f"never reached READY; saw states = {states}"
        assert lb.WorkerState.CRASHED in states or lb.WorkerState.RESPAWNING in states, \
            f"no crash/respawn event seen; states = {states}"
        print(f"  state flow = {states}")

        _reset_supervisor()


# ---------------------------------------------------------------------------
# Sub-agent spawn test (mocked LLM, no subprocess at all)
# ---------------------------------------------------------------------------

class _FakeLlmBridge:
    """
    Minimal stand-in for LlmBridge that SubAgentTool can drive. Returns
    a scripted sequence of responses -- one tool call, then a final summary.
    """
    def __init__(self) -> None:
        self._call_count = 0

    def cancel_current(self, session_id: str) -> None:
        pass

    def complete(self, messages, profile, tools=None, on_token=None,
                 stream=True, session_id=None):
        self._call_count += 1
        if self._call_count == 1:
            # Child's first turn: ask to view a file via a tool call.
            tc = {
                "id": "sub_tc_1",
                "name": "view",
                "input": {"path": "src/auth.py"},
            }
            return {
                "content":       "",
                "thinking":      "",
                "tool_calls":    [tc],
                "finish_reason": "tool_use",
                "usage":         {"prompt_tokens": 20, "completion_tokens": 5, "total_tokens": 25},
            }
        # Second turn: produce final summary.
        text = "Found AuthService in src/auth.py with login() method."
        if on_token:
            for piece in text.split(" "):
                try: on_token(piece + " ", "content")
                except Exception: pass
        return {
            "content":       text,
            "thinking":      "",
            "tool_calls":    [],
            "finish_reason": "end_turn",
            "usage":         {"prompt_tokens": 40, "completion_tokens": 10, "total_tokens": 50},
        }


def test_sub_agent_spawn(project_root):
    print("\n[sub-agent spawn (mocked LLM)]")
    from tools.sub_agent_tool import SubAgentTool
    from tools.tool_registry import ToolCall

    events: list[tuple[str, dict]] = []
    def on_event(event_type, data):
        events.append((event_type, dict(data)))

    fake_llm = _FakeLlmBridge()
    tool = SubAgentTool(
        project_root=project_root,
        parent_llm=fake_llm,
        parent_session_id="parent-1",
        on_child_event=on_event,
    )

    info = tool.info()
    assert info.name == "sub_agent"
    assert "prompt" in info.parameters

    call = ToolCall(
        id="tc_sub_1", name="sub_agent",
        input={"prompt": "Find the AuthService login method."},
    )
    result = tool.run(call)
    assert not result.is_error, f"sub_agent errored: {result.content!r}"
    assert "AuthService" in result.content
    print(f"  summary returned: {result.content[:60]!r}...")

    event_types = [e[0] for e in events]
    assert "sub_agent_turn_start" in event_types
    assert "sub_agent_tool_start" in event_types
    assert "sub_agent_complete"   in event_types
    tool_started = [e for e in events if e[0] == "sub_agent_tool_start"]
    assert any(e[1].get("tool_name") == "view" for e in tool_started)
    print(f"  forwarded events: {event_types}")

    assert fake_llm._call_count == 2
    print("  child made exactly 2 model calls (tool_use then end_turn)")


def main():
    with tempfile.TemporaryDirectory() as td:
        project_root = Path(td) / "fake_project"
        project_root.mkdir()
        _build_fake_project(project_root)

        test_tools(project_root)
        test_permission_gate()
        test_memory(project_root)
        test_chunker(project_root)
        test_relevance(project_root)
        test_summarizer_format()
        test_tool_call_parsing()
        test_tool_call_stream_filter()
        test_modes()
        test_permission_gate_modes()
        test_thinking_parser()
        test_rules_loader(project_root)
        test_skills_discovery()
        test_todo_tool()

        # Persistent-worker + sub-agent integration
        test_persistent_worker_roundtrip()
        test_persistent_worker_cancel()
        test_persistent_worker_restart_on_crash()
        test_sub_agent_spawn(project_root)

    print("\nAll smoke tests passed.")


if __name__ == "__main__":
    main()
