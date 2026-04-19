"""
test_context.py — validates every claim made by the "Agentic context control"
plan, phase by phase. Each function corresponds to one plan success criterion.

Design notes:
  - No llama.cpp dependency: we fabricate Session/Message objects directly and
    drive AgentLoop helpers that are pure-Python.
  - Temp project trees use tempfile, same pattern as tests/smoke_test.py.
  - Calls print as they go so running via the smoke harness surfaces progress.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


# ---------------------------------------------------------------------------
# Phase A — token accounting + metering
# ---------------------------------------------------------------------------

def _make_loop(project_root: Path):
    """
    Build a minimal AgentLoop for pure-Python helper tests. We pass placeholder
    objects into the slots that aren't exercised by the helpers under test.
    """
    from agent.agent_loop import AgentLoop, Session
    from agent.modes import Mode
    from tools.tool_registry import ToolRegistry
    from tools.permission_gate import PermissionGate

    session = Session(session_id="test", project_root=project_root, mode=Mode.AGENT)
    registry = ToolRegistry()                    # empty is fine — we don't call tools
    gate     = PermissionGate(mode=Mode.AGENT)
    loop     = AgentLoop(session, registry, gate, llm=None)  # llm unused by helpers
    return loop, session


def test_history_tokens_counts_tool_results(project_root):
    """
    Regression test for the single biggest correctness bug the plan addresses:
    TOOL messages store their payload in `tool_results[*].content`, with the
    outer `content` field empty. The old _history_tokens() missed that slice
    entirely. This asserts that a 10k-char tool result actually shows up.
    """
    print("\n[phase A] _history_tokens() counts tool_results")
    from agent.agent_loop import Message, Role

    loop, session = _make_loop(project_root)

    # Baseline: a single short user message.
    session.history.append(Message(role=Role.USER, content="hi"))
    baseline = loop._history_tokens()
    assert baseline < 50, f"baseline should be tiny, got {baseline}"

    # Add an assistant turn with a real tool call, then a TOOL message whose
    # payload ONLY lives in tool_results (the bug scenario).
    big = "x" * 10_000
    session.history.append(Message(
        role=Role.ASSISTANT, content="",
        tool_calls=[{"id": "c1", "name": "grep", "input": {"pattern": "foo"}}],
    ))
    session.history.append(Message(
        role=Role.TOOL, content="",
        tool_results=[{"tool_call_id": "c1", "content": big, "is_error": False}],
    ))

    after = loop._history_tokens()
    assert after - baseline >= 2_000, \
        f"expected ~2500 tokens from 10k-char tool result, got delta {after - baseline}"
    print(f"  baseline={baseline} after_tool_result={after} delta={after - baseline}")

    br = loop._history_char_breakdown()
    assert br["tool_result_chars"] == 10_000
    assert br["tool_call_chars"] > 0, "serialized tool_calls should contribute"
    print(f"  breakdown chars: {br}")


def test_prompt_component_sizes_splits_on_marker(project_root):
    """
    The _prompt_component_sizes helper must peel RAG chunks (under the
    '## Retrieved code context' marker) out of the system prompt so the UI
    can show where context is going.
    """
    print("\n[phase A] _prompt_component_sizes splits system vs rag")
    from agent.agent_loop import Message, Role

    loop, session = _make_loop(project_root)
    session.history.append(Message(role=Role.USER, content="hello"))
    session.history.append(Message(
        role=Role.TOOL, content="",
        tool_results=[{"tool_call_id": "c1", "content": "z" * 400, "is_error": False}],
    ))

    sys_pre = "You are Forge.\n\n## Rules\nBe careful.\n"
    rag_pre = "\n\n## Retrieved code context\n" + ("# chunk body\n" * 200)
    comp = loop._prompt_component_sizes(sys_pre + rag_pre)

    assert comp["system"] > 0 and comp["rag"] > 0
    assert comp["rag"] > comp["system"], "this fixture has a big rag block"
    assert comp["tool_results"] > 0, "tool_results slice must reflect the TOOL message"
    assert comp["history"] > 0
    # All four components should sum roughly to `total` (they do by construction).
    assert abs(comp["system"] + comp["rag"] + comp["history"] + comp["tool_results"] - comp["total"]) <= 1
    print(f"  components: {comp}")


def test_calibration_moves_chars_per_token(project_root):
    """
    _update_calibration must EMA-move toward observed chars/token and stay
    clamped inside the plausible band [2.5, 6.0].
    """
    print("\n[phase A] calibration EMA updates chars_per_token")
    loop, session = _make_loop(project_root)
    assert session.calib_chars_per_token == 4.0

    # Observation: 3000 chars produced 1000 tokens → 3.0 chars/token.
    loop._update_calibration(messages_chars=3000, prompt_tokens=1000)
    assert 3.0 < session.calib_chars_per_token < 4.0, \
        f"should move toward 3.0, got {session.calib_chars_per_token}"

    # A pathological observation (0.5 chars/token) must be ignored.
    prev = session.calib_chars_per_token
    loop._update_calibration(messages_chars=500, prompt_tokens=1000)
    assert session.calib_chars_per_token == prev, "out-of-band observation must be ignored"

    print(f"  calibrated chars_per_token={session.calib_chars_per_token:.3f}")


# ---------------------------------------------------------------------------
# Phase B — settings knobs
# ---------------------------------------------------------------------------

def test_settings_defaults_and_roundtrip(project_root):
    """
    Brand-new projects must load with the full backward-compatible defaults
    (retrieval_mode=full, etc.) so Phase A/B changes are zero-risk rollouts.
    Persisted settings must round-trip every new field.
    """
    print("\n[phase B] ForgeSettings defaults + round-trip")
    from api.settings_store import ForgeSettings, load_settings, save_settings

    fresh = load_settings(project_root)
    assert fresh.retrieval_mode == "full"
    assert fresh.chunk_budget_tokens == 0
    assert fresh.tool_result_max_chars == 0
    assert fresh.protect_last_k == 0
    assert fresh.auto_compact is True
    assert fresh.honor_gitignore is False

    fresh.retrieval_mode = "balanced"
    fresh.chunk_budget_tokens = 16_000
    fresh.tool_result_max_chars = 8_000
    fresh.protect_last_k = 3
    fresh.honor_gitignore = True
    save_settings(project_root, fresh)

    reloaded = load_settings(project_root)
    assert reloaded.retrieval_mode == "balanced"
    assert reloaded.chunk_budget_tokens == 16_000
    assert reloaded.tool_result_max_chars == 8_000
    assert reloaded.protect_last_k == 3
    assert reloaded.honor_gitignore is True
    print("  round-trip ok")


def test_settings_env_overrides(project_root):
    """FORGE_* env vars must override persisted values."""
    print("\n[phase B] ForgeSettings env overrides")
    import os
    from api.settings_store import load_settings

    os.environ["FORGE_RETRIEVAL_MODE"] = "minimal"
    os.environ["FORGE_CHUNK_BUDGET_TOKENS"] = "9000"
    os.environ["FORGE_TOOL_RESULT_MAX_CHARS"] = "5000"
    os.environ["FORGE_PROTECT_LAST_K"] = "2"
    os.environ["FORGE_AUTO_COMPACT"] = "false"
    os.environ["FORGE_HONOR_GITIGNORE"] = "true"
    try:
        s = load_settings(project_root)
        assert s.retrieval_mode == "minimal"
        assert s.chunk_budget_tokens == 9000
        assert s.tool_result_max_chars == 5000
        assert s.protect_last_k == 2
        assert s.auto_compact is False
        assert s.honor_gitignore is True
    finally:
        for k in (
            "FORGE_RETRIEVAL_MODE", "FORGE_CHUNK_BUDGET_TOKENS",
            "FORGE_TOOL_RESULT_MAX_CHARS", "FORGE_PROTECT_LAST_K",
            "FORGE_AUTO_COMPACT", "FORGE_HONOR_GITIGNORE",
        ):
            os.environ.pop(k, None)
    print("  env overrides applied")


def test_skill_load_uses_extra_skill_roots(project_root):
    """skill_load must discover the same skills as the system prompt (incl. extra roots)."""
    print("\n[skills] SkillLoadTool respects extra_skill_roots")
    from pathlib import Path

    from api.settings_store import load_settings, save_settings
    from tools.skill_tool import SkillLoadTool
    from tools.tool_registry import ToolCall

    ext = Path(project_root) / ".test_extra_skill_pack"
    ext.mkdir(exist_ok=True)
    pack = ext / "extra-pack"
    pack.mkdir(exist_ok=True)
    (pack / "SKILL.md").write_text(
        "---\ndescription: Loaded via extra_skill_roots.\n---\n\n# Extra pack\nHello from extra root.\n",
        encoding="utf-8",
    )

    s = load_settings(project_root)
    s.extra_skill_roots = [str(ext)]
    save_settings(project_root, s)

    tool = SkillLoadTool(project_root)
    result = tool.run(ToolCall(id="t1", name="skill_load", input={"name": "extra-pack"}))
    assert not result.is_error, result.content
    assert "Hello from extra root." in result.content
    print("  extra_skill_roots ok")


def test_tool_registry_redirects_skill_name_to_skill_load(project_root):
    """When the model hallucinates a tool named after a known skill
    (e.g. it sees ``/brainstorm`` in chat and emits ``{name:"brainstorm"}``)
    the registry should redirect into ``skill_load(name="brainstorm")``
    instead of failing with "Tool not found". Also covers common
    decorations like ``/brainstorm`` and ``brainstorm_skill``."""
    print("\n[skills] ToolRegistry redirects skill name -> skill_load")
    from pathlib import Path

    from api.settings_store import load_settings, save_settings
    from tools.tool_registry import ToolRegistry, ToolCall

    ext = Path(project_root) / ".test_redirect_skill_pack"
    ext.mkdir(exist_ok=True)
    pack = ext / "brainstorm-demo"
    pack.mkdir(exist_ok=True)
    (pack / "SKILL.md").write_text(
        "---\ndescription: Redirect target.\n---\n\n"
        "# Brainstorm demo\nRedirect target body.\n",
        encoding="utf-8",
    )

    s = load_settings(project_root)
    s.extra_skill_roots = list(set(s.extra_skill_roots) | {str(ext)})
    save_settings(project_root, s)

    registry = ToolRegistry.with_default_tools(project_root)

    # Exact skill name, no decoration
    r = registry.run(ToolCall(id="r1", name="brainstorm-demo", input={}))
    assert not r.is_error, r.content
    assert "Redirect target body." in r.content
    assert "[note]" in r.content, "user-facing redirect note should be present"
    assert r.metadata.get("redirected_from") == "brainstorm-demo"
    print("  exact name redirected ok")

    # Slash prefix — the shape users actually type in chat
    r = registry.run(ToolCall(id="r2", name="/brainstorm-demo", input={}))
    assert not r.is_error, r.content
    assert "Redirect target body." in r.content
    print("  /slash-prefix redirected ok")

    # ``skill:`` prefix and ``_skill`` suffix variants
    r = registry.run(ToolCall(id="r3", name="skill:brainstorm-demo", input={}))
    assert not r.is_error, r.content
    assert "Redirect target body." in r.content
    print("  skill: prefix redirected ok")

    r = registry.run(ToolCall(id="r4", name="brainstorm_demo_skill", input={}))
    assert not r.is_error, r.content
    assert "Redirect target body." in r.content
    print("  _skill suffix + underscore alias redirected ok")

    # Unknown name that matches no skill must still error cleanly
    r = registry.run(ToolCall(id="r5", name="not_a_real_thing_xyz", input={}))
    assert r.is_error
    assert "Tool not found" in r.content
    print("  unknown name still errors ok")


# ---------------------------------------------------------------------------
# Phase C — path-aware retrieval + mode gating
# ---------------------------------------------------------------------------

def _mini_project(root: Path) -> None:
    (root / "src").mkdir()
    (root / "src" / "auth.py").write_text(
        "class AuthService:\n"
        "    def __init__(self, db):\n"
        "        self.db = db\n"
        "    def login(self, username, password):\n"
        "        return self.db.find_user(username)\n",
        encoding="utf-8",
    )
    (root / "src" / "db.py").write_text(
        "class Database:\n"
        "    def find_user(self, username):\n"
        "        return None\n",
        encoding="utf-8",
    )
    (root / "src" / "payments.py").write_text(
        "def charge(amount):\n"
        "    return 'charged ' + str(amount)\n",
        encoding="utf-8",
    )
    (root / "README.md").write_text("# mini project\n", encoding="utf-8")


class _FakeSettings:
    def __init__(self, retrieval_mode="full", chunk_budget_tokens=0,
                 repo_map_tokens=0, tool_result_max_chars=0,
                 protect_last_k=0, auto_compact=True, honor_gitignore=False,
                 extra_skill_roots=(), rule_toggles=None, skill_toggles=None):
        self.retrieval_mode = retrieval_mode
        self.chunk_budget_tokens = chunk_budget_tokens
        self.repo_map_tokens = repo_map_tokens
        self.tool_result_max_chars = tool_result_max_chars
        self.protect_last_k = protect_last_k
        self.auto_compact = auto_compact
        self.honor_gitignore = honor_gitignore
        self.extra_skill_roots = list(extra_skill_roots)
        self.rule_toggles = rule_toggles or {}
        self.skill_toggles = skill_toggles or {}


def _assembler_with_mode(project_root: Path, mode: str, budget: int = 0):
    """
    Build a PromptAssembler that uses a fake settings object — we bypass the
    real load_settings() so the mode under test is authoritative regardless
    of any .forge/settings.json or env vars.
    """
    import asyncio
    from chunker.prompt_assembler import PromptAssembler

    asm = PromptAssembler(project_root)

    fake = _FakeSettings(retrieval_mode=mode, chunk_budget_tokens=budget)

    # Monkeypatch the module-level load_settings used inside asm.build.
    import chunker.prompt_assembler as pa_mod
    orig = pa_mod.load_settings
    pa_mod.load_settings = lambda _root: fake

    class _FakeSession:
        mode = None

    async def _run(msg):
        return await asm.build(msg, _FakeSession())

    try:
        return asyncio.run(_run("please read src/auth.py and describe it"))
    finally:
        pa_mod.load_settings = orig


def test_retrieval_mode_off_skips_chunks(project_root):
    """retrieval_mode=off → no '## Retrieved code context' block at all."""
    print("\n[phase C] retrieval_mode=off produces no chunks")
    _mini_project(project_root)
    sp = _assembler_with_mode(project_root, "off")
    assert "## Retrieved code context" not in sp, "off mode must skip retrieval"
    print(f"  system prompt size: {len(sp)} chars, no retrieved section")


def test_retrieval_mode_minimal_is_path_scoped(project_root):
    """minimal mode: only chunks from the explicitly-named file."""
    print("\n[phase C] retrieval_mode=minimal only includes named path")
    sp = _assembler_with_mode(project_root, "minimal")
    assert "## Retrieved code context" in sp
    assert "src/auth.py" in sp
    assert "src/db.py" not in sp, "minimal mode must not pull in other files"
    assert "src/payments.py" not in sp
    print("  only auth.py chunks present")


def test_retrieval_mode_balanced_mixes_path_then_global(project_root):
    """
    balanced mode: the explicitly-named file's chunks appear (path-first),
    and the TF-IDF scorer may pull in additional chunks up to the budget.
    """
    print("\n[phase C] retrieval_mode=balanced is path-first")
    sp = _assembler_with_mode(project_root, "balanced")
    assert "src/auth.py" in sp, "balanced must include path-scoped chunks"
    # Confirm the path-first ordering: auth.py's '###' heading appears before
    # any other file's heading in the retrieved section.
    retrieved = sp.split("## Retrieved code context", 1)[1]
    auth_idx = retrieved.find("### src/auth.py")
    other_indices = [retrieved.find(f"### src/{p}")
                     for p in ("db.py", "payments.py")
                     if f"### src/{p}" in retrieved]
    for o in other_indices:
        assert auth_idx < o, "auth.py chunks must come before other files"
    print("  path-first ordering verified")


def test_retrieval_mode_full_is_largest(project_root):
    """full mode should produce at least as much retrieved content as minimal."""
    print("\n[phase C] retrieval_mode=full is comprehensive")
    sp_min  = _assembler_with_mode(project_root, "minimal")
    sp_full = _assembler_with_mode(project_root, "full")
    retrieved_min  = sp_min.split("## Retrieved code context", 1)[1] if "## Retrieved code context" in sp_min else ""
    retrieved_full = sp_full.split("## Retrieved code context", 1)[1] if "## Retrieved code context" in sp_full else ""
    assert len(retrieved_full) >= len(retrieved_min), \
        f"full retrieval {len(retrieved_full)} < minimal {len(retrieved_min)}"
    print(f"  minimal retrieval={len(retrieved_min)} chars, full={len(retrieved_full)} chars")


def test_retrieval_budget_override_caps_output(project_root):
    """chunk_budget_tokens override must shrink the 'full' output accordingly."""
    print("\n[phase C] chunk_budget_tokens override caps retrieval")
    sp_big   = _assembler_with_mode(project_root, "full", budget=32_000)
    sp_small = _assembler_with_mode(project_root, "full", budget=50)
    def _ret(s): return s.split("## Retrieved code context", 1)[1] if "## Retrieved code context" in s else ""
    big = _ret(sp_big)
    small = _ret(sp_small)
    assert len(small) <= len(big), f"tiny budget should produce <= big budget, got {len(small)} vs {len(big)}"
    print(f"  big_budget={len(big)} chars, 50-token budget={len(small)} chars")


# ---------------------------------------------------------------------------
# Phase B — pruning cascade (soft-trim + hard-clear)
# ---------------------------------------------------------------------------

def test_soft_trim_preserves_head_and_tail(project_root):
    """soft_trim keeps both edges and flags dropped bytes in the middle."""
    print("\n[phase B] _soft_trim preserves head + tail")
    from agent.agent_loop import AgentLoop

    text = "HEAD" + ("x" * 5_000) + "TAIL"
    out = AgentLoop._soft_trim(text, max_chars=2_000)

    assert out.startswith("HEAD")
    assert out.rstrip().endswith("TAIL")
    assert "truncated" in out
    assert len(out) < len(text)
    assert len(out) <= 2_000 + 200  # marker adds a constant
    # max_chars <= 0 → passthrough
    assert AgentLoop._soft_trim("hello", 0) == "hello"
    print(f"  original={len(text)} trimmed={len(out)} (includes marker)")


def test_soft_trim_applied_on_tool_result_append(project_root):
    """Appended tool_results get trimmed when tool_result_max_chars > 0."""
    print("\n[phase B] tool_result soft-trim on append")
    from api.settings_store import ForgeSettings, save_settings

    loop, session = _make_loop(project_root)

    s = ForgeSettings()
    s.tool_result_max_chars = 2_000
    save_settings(project_root, s)

    big = "x" * 10_000
    tool_results = [{"tool_call_id": "c1", "content": big, "is_error": False}]
    loop._apply_soft_trim_to_tool_results(tool_results)

    c = tool_results[0]["content"]
    assert len(c) < len(big)
    assert "truncated" in c
    assert tool_results[0].get("_soft_trimmed") is True
    print(f"  10k-char result trimmed to {len(c)} chars")


def test_hard_clear_drops_old_tool_bodies(project_root):
    """
    With protect_last_k=1 and multiple tool rounds, only the most recent tool
    body survives verbatim; older ones are replaced with a placeholder that
    still records the call (tool=name, input=...).
    """
    print("\n[phase B] hard-clear drops old tool bodies, keeps call record")
    from agent.agent_loop import Message, Role
    from api.settings_store import ForgeSettings, save_settings

    loop, session = _make_loop(project_root)
    s = ForgeSettings()
    s.protect_last_k = 1
    save_settings(project_root, s)

    # Round 1: old — should be cleared
    session.history.append(Message(
        role=Role.ASSISTANT, content="",
        tool_calls=[{"id": "c1", "name": "grep", "input": {"pattern": "OLD"}}],
    ))
    session.history.append(Message(
        role=Role.TOOL, content="",
        tool_results=[{"tool_call_id": "c1", "content": "OLD_GREP_BODY", "is_error": False}],
    ))
    # Round 2: recent — protected
    session.history.append(Message(
        role=Role.ASSISTANT, content="",
        tool_calls=[{"id": "c2", "name": "view", "input": {"path": "src/x.py"}}],
    ))
    session.history.append(Message(
        role=Role.TOOL, content="",
        tool_results=[{"tool_call_id": "c2", "content": "RECENT_VIEW_BODY", "is_error": False}],
    ))

    msgs = loop._build_messages(system_prompt="SYS")
    tool_msgs = [m for m in msgs if m["role"] == "tool"]
    assert len(tool_msgs) == 2
    assert "OLD_GREP_BODY" not in tool_msgs[0]["content"], "old body should be cleared"
    assert "cleared to save context" in tool_msgs[0]["content"]
    assert "tool=grep" in tool_msgs[0]["content"], "placeholder keeps tool name"
    assert "RECENT_VIEW_BODY" in tool_msgs[1]["content"], "recent body must be intact"
    print("  old round cleared, recent round preserved")


def test_split_history_protects_recent_turns(project_root):
    """
    AgentLoop._split_history_for_summarize must keep the last K user-turn
    groups verbatim and hand everything older to the summarizer.
    """
    print("\n[phase B] _split_history_for_summarize respects protect_last_k")
    from agent.agent_loop import Message, Role
    from api.settings_store import ForgeSettings, save_settings

    loop, session = _make_loop(project_root)
    s = ForgeSettings()
    s.protect_last_k = 2
    save_settings(project_root, s)

    # 4 user turns, each followed by an assistant reply
    hist = []
    for i in range(4):
        hist.append(Message(role=Role.USER,      content=f"U{i}"))
        hist.append(Message(role=Role.ASSISTANT, content=f"A{i}"))
    session.history = hist

    to_summarize, to_preserve = loop._split_history_for_summarize(session.history)
    assert len(to_summarize) == 4, "first 2 user turns (+replies) should summarize"
    assert [m.content for m in to_preserve] == ["U2", "A2", "U3", "A3"]
    print(f"  split {len(to_summarize)} summarize / {len(to_preserve)} preserve")


def test_split_history_k_zero_is_replace_all(project_root):
    """protect_last_k=0 must reproduce the old replace-all behavior."""
    print("\n[phase B] _split_history_for_summarize with k=0 keeps legacy behavior")
    from agent.agent_loop import Message, Role
    from api.settings_store import ForgeSettings, save_settings

    loop, session = _make_loop(project_root)
    s = ForgeSettings()
    s.protect_last_k = 0
    save_settings(project_root, s)
    session.history = [
        Message(role=Role.USER, content="hi"),
        Message(role=Role.ASSISTANT, content="hey"),
    ]
    to_summarize, to_preserve = loop._split_history_for_summarize(session.history)
    assert len(to_summarize) == 2
    assert to_preserve == []
    print("  k=0 -> replace-all")


def test_summarizer_accepts_preserve_hint(project_root):
    """Summarizer.summarize(preserve=...) must inject the hint into its system prompt."""
    print("\n[phase B] Summarizer preserve hint is appended to system prompt")
    from summarizer.summarizer import Summarizer

    class _FakeLlm:
        seen: list[dict] = []

        def complete(self, messages, profile):
            _FakeLlm.seen = messages
            return {"content": "FAKE SUMMARY", "usage": {}}

    class _FakeMsg:
        def __init__(self, role, content="", tool_calls=None, tool_results=None):
            from agent.agent_loop import Role
            self.role = role
            self.content = content
            self.tool_calls = tool_calls or []
            self.tool_results = tool_results or []

    from agent.agent_loop import Role
    history = [
        _FakeMsg(Role.USER, "root goal: build auth"),
        _FakeMsg(Role.ASSISTANT, "sure, reading files..."),
    ]

    summ = Summarizer(_FakeLlm())
    out = summ.summarize(history, preserve="remember: DO NOT TOUCH payments.py")
    assert "FAKE SUMMARY" in out
    system_msg = _FakeLlm.seen[0]["content"]
    assert "DO NOT TOUCH payments.py" in system_msg
    assert "PRESERVATION INSTRUCTIONS" in system_msg
    print("  preserve hint injected into summarizer system prompt")


def test_protect_last_k_zero_is_no_op(project_root):
    """When protect_last_k=0 (default), hard-clear is disabled."""
    print("\n[phase B] protect_last_k=0 preserves legacy behavior")
    from agent.agent_loop import Message, Role
    from api.settings_store import ForgeSettings, save_settings

    loop, session = _make_loop(project_root)
    s = ForgeSettings()
    s.protect_last_k = 0
    save_settings(project_root, s)

    for i in range(3):
        session.history.append(Message(
            role=Role.ASSISTANT, content="",
            tool_calls=[{"id": f"c{i}", "name": "grep", "input": {}}],
        ))
        session.history.append(Message(
            role=Role.TOOL, content="",
            tool_results=[{"tool_call_id": f"c{i}", "content": f"BODY_{i}", "is_error": False}],
        ))

    msgs = loop._build_messages(system_prompt="SYS")
    tool_msgs = [m for m in msgs if m["role"] == "tool"]
    assert all("cleared to save context" not in m["content"] for m in tool_msgs)
    assert all(f"BODY_{i}" in tool_msgs[i]["content"] for i in range(3))
    print("  all 3 rounds preserved")


# ---------------------------------------------------------------------------
# Phase D — .gitignore / .forgeignore awareness
# ---------------------------------------------------------------------------

def test_ignore_matcher_basic(project_root):
    """The pure-Python matcher must handle the common gitignore subset."""
    print("\n[phase D] IgnoreSet handles common gitignore syntax")
    from chunker.ignore import IgnoreSet

    ig = IgnoreSet([
        "build/",          # trailing /: dir-only
        "*.log",           # simple wildcard, unanchored
        "/dist",           # anchored to root
        "!dist/keep.txt",  # negation (no effect here — pattern below wins)
        "**/generated/**", # deep wildcard
        "node_modules/",
    ])
    assert ig.is_ignored("build", is_dir=True)
    assert not ig.is_ignored("build", is_dir=False)     # dir-only
    assert ig.is_ignored("src/app.log")
    assert ig.is_ignored("dist/index.js")               # anchored
    assert ig.is_ignored("some/deep/generated/out.js")  # **
    assert ig.is_ignored("node_modules/foo/index.js", is_dir=False)  # nested
    assert not ig.is_ignored("src/main.py")
    print("  all common patterns match correctly")


def test_chunker_respects_gitignore(project_root):
    """
    FileIndexer._walk must skip paths matched by .gitignore when the user
    has opted into honor_gitignore=True.
    """
    print("\n[phase D] chunker walk skips .gitignore-matched files")
    from api.settings_store import ForgeSettings, save_settings
    from chunker.chunker import ChunkStore, FileIndexer

    # Project layout: src/app.py (indexable), artifacts/out.js (ignored via
    # .gitignore). We use "artifacts/" not "build/" because "build" is
    # already in the chunker's hard-coded _SKIP_DIRS; we need a directory
    # name that only the .gitignore excludes so the test distinguishes the
    # two code paths.
    (project_root / "src").mkdir()
    (project_root / "src" / "app.py").write_text(
        "def hello(): return 1\n", encoding="utf-8")
    (project_root / "artifacts").mkdir()
    (project_root / "artifacts" / "out.js").write_text(
        "export const X = 1;\n", encoding="utf-8")
    (project_root / ".gitignore").write_text("artifacts/\n", encoding="utf-8")

    # First: gitignore disabled (default) → artifacts/ IS indexed
    s = ForgeSettings()
    s.honor_gitignore = False
    save_settings(project_root, s)
    store_off = ChunkStore(project_root / ".forge" / "chunks_off.db")
    FileIndexer(project_root, store_off).index_all()
    paths_off = {c.path for c in store_off.all_chunks()}
    assert any(p.startswith("artifacts/") for p in paths_off), \
        f"default behavior must NOT ignore gitignore files, got {paths_off}"

    # Now enable gitignore honoring → artifacts/ is skipped
    s.honor_gitignore = True
    save_settings(project_root, s)
    store_on = ChunkStore(project_root / ".forge" / "chunks_on.db")
    FileIndexer(project_root, store_on).index_all()
    paths_on = {c.path for c in store_on.all_chunks()}
    assert not any(p.startswith("artifacts/") for p in paths_on), \
        f"gitignored artifacts/ must be skipped, got {paths_on}"
    assert any("src/app.py" in p for p in paths_on), \
        "non-ignored files must still be indexed"
    print(f"  off: {len(paths_off)} chunks (incl. artifacts/);  on: {len(paths_on)} chunks (excl. artifacts/)")


def test_glob_tool_respects_gitignore(project_root):
    """GlobTool must skip .gitignore-matched files when honor_gitignore=True."""
    print("\n[phase D] glob tool skips .gitignore-matched files")
    from api.settings_store import ForgeSettings, save_settings
    from tools.glob_grep_tool import GlobTool
    from tools.tool_registry import ToolCall

    (project_root / "src").mkdir()
    (project_root / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (project_root / "artifacts").mkdir()
    (project_root / "artifacts" / "b.py").write_text("y = 2\n", encoding="utf-8")
    (project_root / ".gitignore").write_text("artifacts/\n", encoding="utf-8")

    s = ForgeSettings()
    s.honor_gitignore = True
    save_settings(project_root, s)

    tool = GlobTool(project_root)
    res = tool.run(ToolCall("g1", "glob", {"pattern": "**/*.py"}))
    assert not res.is_error
    # Normalize for Windows backslashes
    listed = res.content.replace("\\", "/")
    assert "src/a.py" in listed
    assert "artifacts/b.py" not in listed, f"glob should skip artifacts/, got:\n{listed}"
    print("  glob skipped artifacts/")


# ---------------------------------------------------------------------------
# Phase E — persistent session store (SQLite)
# ---------------------------------------------------------------------------

def test_session_store_roundtrip(project_root):
    """
    Persist a session with messages, todos, and a summary, simulate a backend
    restart by constructing a fresh SessionStore, and verify everything
    round-trips faithfully.
    """
    print("\n[phase E] SessionStore roundtrips session through SQLite")
    from agent.agent_loop import (
        Message, Role, Session, TodoItem,
    )
    from agent.modes import Mode
    from api.session_store import SessionStore

    s = Session(
        session_id="sess-roundtrip",
        project_root=project_root,
        mode=Mode.PLAN,
        profile_name="gemma4_coder",
        title="build auth",
        total_input_tokens=1234,
        total_output_tokens=567,
        calib_chars_per_token=3.25,
    )
    s.history = [
        Message(role=Role.USER, content="help me fix auth.py"),
        Message(
            role=Role.ASSISTANT, content="",
            tool_calls=[{"id": "c1", "name": "view", "input": {"path": "src/auth.py"}}],
        ),
        Message(
            role=Role.TOOL, content="",
            tool_results=[{"tool_call_id": "c1", "content": "FILE BODY", "is_error": False}],
        ),
        Message(role=Role.ASSISTANT, content="found the bug on line 42"),
    ]
    s.summary_message_id = s.history[0].message_id
    s.todos = [
        TodoItem(id="1", content="fix login", status="in_progress"),
        TodoItem(id="2", content="add test",  status="pending"),
    ]

    store = SessionStore()
    store.save(s)

    # Simulate a full backend restart — fresh SessionStore, empty cache.
    fresh = SessionStore()
    loaded = fresh.get("sess-roundtrip", project_root)
    assert loaded is not None, "session must survive restart"
    assert loaded.title == "build auth"
    assert loaded.mode == Mode.PLAN
    assert loaded.profile_name == "gemma4_coder"
    assert loaded.total_input_tokens == 1234
    assert loaded.total_output_tokens == 567
    assert abs(loaded.calib_chars_per_token - 3.25) < 1e-6
    assert loaded.summary_message_id == s.history[0].message_id
    assert len(loaded.history) == 4
    assert loaded.history[0].role == Role.USER
    assert loaded.history[2].tool_results[0]["content"] == "FILE BODY"
    assert loaded.history[1].tool_calls[0]["name"] == "view"
    assert [(t.id, t.status) for t in loaded.todos] == [
        ("1", "in_progress"), ("2", "pending"),
    ]
    print(f"  {len(loaded.history)} messages + {len(loaded.todos)} todos restored")


def test_session_store_list_and_delete(project_root):
    """list_sessions(project_root) and delete() round-trip correctly."""
    print("\n[phase E] SessionStore list + delete scoped to project")
    from agent.agent_loop import Session
    from api.session_store import SessionStore

    store = SessionStore()
    for i in range(3):
        s = Session(session_id=f"s{i}", project_root=project_root, title=f"t{i}")
        store.save(s)

    listed = store.list_sessions(project_root)
    assert len(listed) == 3
    assert {x["session_id"] for x in listed} == {"s0", "s1", "s2"}

    assert store.delete("s1", project_root) is True
    listed2 = store.list_sessions(project_root)
    assert len(listed2) == 2
    assert "s1" not in {x["session_id"] for x in listed2}
    print(f"  list={len(listed)} -> delete('s1') -> list={len(listed2)}")


# ---------------------------------------------------------------------------
# Harness
# ---------------------------------------------------------------------------

def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        project_root = Path(td) / "ctx_test_proj"
        project_root.mkdir()

        # Phase A
        test_history_tokens_counts_tool_results(project_root)
        test_prompt_component_sizes_splits_on_marker(project_root)
        test_calibration_moves_chars_per_token(project_root)

        # Phase B
        test_settings_defaults_and_roundtrip(project_root)
        test_settings_env_overrides(project_root)
        test_skill_load_uses_extra_skill_roots(project_root)
        test_tool_registry_redirects_skill_name_to_skill_load(project_root)

        # Phase C — needs a populated mini project
        with tempfile.TemporaryDirectory() as td2:
            p2 = Path(td2) / "retrieval_proj"
            p2.mkdir()
            test_retrieval_mode_off_skips_chunks(p2)
            test_retrieval_mode_minimal_is_path_scoped(p2)
            test_retrieval_mode_balanced_mixes_path_then_global(p2)
            test_retrieval_mode_full_is_largest(p2)
            test_retrieval_budget_override_caps_output(p2)

        # Phase B pruning cascade — each in its own empty project so the
        # settings.json write doesn't interfere with other tests.
        phase_b = {
            "trim_proj":      test_soft_trim_preserves_head_and_tail,
            "softtrim_proj":  test_soft_trim_applied_on_tool_result_append,
            "hardclear_proj": test_hard_clear_drops_old_tool_bodies,
            "zero_k_proj":    test_protect_last_k_zero_is_no_op,
            "split_proj":     test_split_history_protects_recent_turns,
            "split0_proj":    test_split_history_k_zero_is_replace_all,
            "preserve_proj":  test_summarizer_accepts_preserve_hint,
        }
        for name, fn in phase_b.items():
            with tempfile.TemporaryDirectory() as td3:
                p = Path(td3) / name
                p.mkdir()
                fn(p)

        # Phase D .gitignore tests — each in its own project
        phase_d = {
            "ignore_matcher_proj": test_ignore_matcher_basic,
            "ignore_chunker_proj": test_chunker_respects_gitignore,
            "ignore_glob_proj":    test_glob_tool_respects_gitignore,
        }
        for name, fn in phase_d.items():
            with tempfile.TemporaryDirectory() as td4:
                p = Path(td4) / name
                p.mkdir()
                fn(p)

        # Phase E persistence tests
        phase_e = {
            "persist_rt_proj":     test_session_store_roundtrip,
            "persist_list_proj":   test_session_store_list_and_delete,
        }
        for name, fn in phase_e.items():
            with tempfile.TemporaryDirectory() as td5:
                p = Path(td5) / name
                p.mkdir()
                fn(p)

        print("\n[context tests] all phase A/B/C checks passed.")
        return 0


if __name__ == "__main__":
    sys.exit(main())
