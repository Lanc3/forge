"""Regression tests for the tool-call extractor in agent/llm_bridge.py.

These cover the failure mode that motivated the rewrite: Gemma-4 Q4
occasionally emits its own half-remembered tool-call format
("<|tool_call>call:NAME{...}<tool_call|>" with "<|"|>" as string
delimiters) instead of the canonical <tool_call>{...}</tool_call> we
ask for in the system prompt. The old parser silently dropped those
attempts, so writes/edits never fired.
"""

from __future__ import annotations

import pytest

from agent.llm_bridge import (
    _extract_tool_calls,
    _looks_like_failed_tool_call,
    _ToolCallTokenFilter,
)


# ----------------------------------------------------------------------
# _extract_tool_calls
# ----------------------------------------------------------------------

def test_canonical_single_call():
    content = (
        '<tool_call>\n'
        '{"name":"write","id":"w1","input":{"path":"a.html","content":"hi"}}\n'
        '</tool_call>'
    )
    calls, clean = _extract_tool_calls(content)
    assert len(calls) == 1
    assert calls[0]["name"] == "write"
    assert calls[0]["id"]   == "w1"
    assert calls[0]["input"] == {"path": "a.html", "content": "hi"}
    assert clean == ""


def test_canonical_with_surrounding_prose():
    content = (
        "Sure, creating the file now.\n"
        '<tool_call>{"name":"write","id":"w1","input":{"path":"x.txt","content":"a"}}</tool_call>\n'
        "Done."
    )
    calls, clean = _extract_tool_calls(content)
    assert len(calls) == 1
    assert "Sure, creating the file now." in clean
    assert "Done." in clean
    assert "<tool_call>" not in clean


def test_multiple_canonical_calls():
    content = (
        '<tool_call>{"name":"write","id":"1","input":{"path":"a","content":"x"}}</tool_call>'
        '<tool_call>{"name":"write","id":"2","input":{"path":"b","content":"y"}}</tool_call>'
    )
    calls, _clean = _extract_tool_calls(content)
    assert [c["id"] for c in calls] == ["1", "2"]


def test_nested_json_content_field():
    """Regression: non-greedy `.*?` + nested braces made the old regex
    bail on realistic content containing objects or arrays."""
    inner = '{"path":"conf.json","content":"{\\"x\\": [1, 2, 3]}"}'
    content = f'<tool_call>{{"name":"write","id":"n","input":{inner}}}</tool_call>'
    calls, _clean = _extract_tool_calls(content)
    assert len(calls) == 1
    assert calls[0]["input"]["path"] == "conf.json"
    assert calls[0]["input"]["content"] == '{"x": [1, 2, 3]}'


def test_gemma_variant_pipe_markers():
    content = (
        '<|tool_call>'
        '{"name":"write","id":"w1","input":{"path":"a.html","content":"hi"}}'
        '<tool_call|>'
    )
    calls, clean = _extract_tool_calls(content)
    assert len(calls) == 1
    assert calls[0]["name"] == "write"
    assert clean == ""


def test_gemma_call_shorthand_with_pseudo_quotes():
    """The exact shape observed in the user's bug report."""
    content = (
        '<|tool_call>call:write{'
        '"path": "index.html",'
        '"content": <|"|>hello world<|"|>'
        '}<tool_call|>'
    )
    calls, _clean = _extract_tool_calls(content)
    assert len(calls) == 1
    assert calls[0]["name"] == "write"
    assert calls[0]["input"] == {"path": "index.html", "content": "hello world"}


def test_gemma_call_shorthand_double_open_brace():
    """Q4 sometimes emits ``call:edit{{`` instead of ``call:edit{``."""
    content = (
        '<|tool_call>call:edit{{ "path": "page.tsx", "old_str": "old", "new_str": "new" }}<tool_call|>'
    )
    calls, _clean = _extract_tool_calls(content)
    assert len(calls) == 1
    assert calls[0]["name"] == "edit"
    assert calls[0]["input"]["path"] == "page.tsx"
    assert calls[0]["input"]["old_str"] == "old"
    assert calls[0]["input"]["new_str"] == "new"


def test_call_shorthand_file_path_alias_maps_to_path():
    content = (
        '<|tool_call>call:edit{{ "file_path": "x.ts", "old_str": "a", "new_str": "b" }}<tool_call|>'
    )
    calls, _ = _extract_tool_calls(content)
    assert len(calls) == 1
    assert calls[0]["input"]["path"] == "x.ts"
    assert "file_path" not in calls[0]["input"]


def test_bare_call_shorthand_without_tags():
    content = 'Let me do this. call:write{"path":"a.txt","content":"hi"}'
    calls, _clean = _extract_tool_calls(content)
    assert len(calls) == 1
    assert calls[0]["name"] == "write"
    assert calls[0]["input"] == {"path": "a.txt", "content": "hi"}


def test_single_quoted_keys_are_relaxed():
    content = (
        "<tool_call>"
        "{'name':'write','input':{'path':'a','content':'x'}}"
        "</tool_call>"
    )
    calls, _clean = _extract_tool_calls(content)
    assert len(calls) == 1
    assert calls[0]["input"] == {"path": "a", "content": "x"}


def test_trailing_comma_is_relaxed():
    content = (
        '<tool_call>'
        '{"name":"write","input":{"path":"a","content":"x",},}'
        '</tool_call>'
    )
    calls, _clean = _extract_tool_calls(content)
    assert len(calls) == 1
    assert calls[0]["name"] == "write"


def test_unescaped_newlines_in_content_are_parsed():
    """The #1 write failure mode: model emits real newlines inside
    string values instead of \\n. Strict json.loads rejects that; our
    lenient parser must tolerate it."""
    content = (
        '<tool_call>\n'
        '{"name":"write","id":"w1","input":{"path":"index.html","content":"<!DOCTYPE html>\n'
        '<html>\n'
        '  <body>hi</body>\n'
        '</html>"}}\n'
        '</tool_call>'
    )
    calls, _clean = _extract_tool_calls(content)
    assert len(calls) == 1
    assert calls[0]["name"] == "write"
    assert calls[0]["input"]["path"] == "index.html"
    body = calls[0]["input"]["content"]
    assert "<!DOCTYPE html>" in body
    assert "<body>hi</body>" in body
    assert body.count("\n") >= 3


def test_unescaped_tabs_and_crs_in_strings_are_parsed():
    content = (
        '<tool_call>'
        '{"name":"write","input":{"path":"a.txt","content":"col1\tcol2\r\nrow1"}}'
        '</tool_call>'
    )
    calls, _clean = _extract_tool_calls(content)
    assert len(calls) == 1
    assert calls[0]["input"]["content"] == "col1\tcol2\r\nrow1"


def test_pseudo_quote_pair_with_embedded_double_quotes():
    """The model uses <|"|>...<|"|> as a raw-string delimiter so it can
    embed unescaped `"` inside (e.g. className="..."). Naive replacement
    with `"` produces broken JSON; we must treat it as a quote PAIR and
    json.dumps the inner content."""
    content = (
        '<|tool_call>call:write{'
        'path:<|"|>app/page.tsx<|"|>,'
        'content:<|"|>'
        'import React from \'react\';\n'
        'export default function Home() {\n'
        '  return (\n'
        '    <div className="min-h-screen bg-gray-950">\n'
        '      <h1 className="text-6xl">hi</h1>\n'
        '    </div>\n'
        '  );\n'
        '}\n'
        '<|"|>'
        '}<tool_call|>'
    )
    calls, _clean = _extract_tool_calls(content)
    assert len(calls) == 1, f"expected 1 call, got {len(calls)}"
    tc = calls[0]
    assert tc["name"] == "write"
    assert tc["input"]["path"] == "app/page.tsx"
    body = tc["input"]["content"]
    assert 'className="min-h-screen bg-gray-950"' in body
    assert 'className="text-6xl"' in body
    assert "import React from 'react'" in body


def test_truncated_tool_call_is_recovered():
    """When the model hits max_tokens mid-write there's no closing
    marker, no closing brace, and no closing pseudo-quote. We must at
    least return *something* rather than silently dropping the call."""
    content = (
        '<|tool_call>call:write{'
        'path:<|"|>app/page.tsx<|"|>,'
        'content:<|"|>import React from \'react\';\n'
        'const Page = () => {\n'
        '  return <div className="bg-green-400">'
        # ← truncation happens here; no <|"|>, no }, no <tool_call|>
    )
    calls, _clean = _extract_tool_calls(content)
    assert len(calls) == 1, f"truncated call should recover, got {len(calls)}"
    tc = calls[0]
    assert tc["name"] == "write"
    assert tc["input"]["path"] == "app/page.tsx"
    assert "import React from 'react'" in tc["input"]["content"]


def test_unquoted_keys_after_pseudo_quote_normalization():
    content = (
        '<tool_call>'
        '{name:"write",input:{path:"a.txt",content:"hi"}}'
        '</tool_call>'
    )
    calls, _clean = _extract_tool_calls(content)
    assert len(calls) == 1
    assert calls[0]["name"] == "write"
    assert calls[0]["input"] == {"path": "a.txt", "content": "hi"}


def test_fenced_tool_call_block_is_parsed():
    content = (
        "Here you go:\n"
        "```tool_call\n"
        '{"name":"write","id":"w1","input":{"path":"a.txt","content":"hi"}}\n'
        "```\n"
    )
    calls, clean = _extract_tool_calls(content)
    assert len(calls) == 1
    assert calls[0]["name"] == "write"
    assert "```tool_call" not in clean
    assert "```" not in clean.strip() or clean.strip().startswith("Here")


def test_arguments_key_accepted_as_alias_for_input():
    content = (
        '<tool_call>'
        '{"name":"bash","arguments":{"cmd":"ls"}}'
        '</tool_call>'
    )
    calls, _clean = _extract_tool_calls(content)
    assert len(calls) == 1
    assert calls[0]["input"] == {"cmd": "ls"}


def test_hallucinated_tool_response_is_stripped():
    """The model sometimes narrates fake tool responses instead of really
    calling a tool. We must remove those blocks from stored content and
    NOT treat them as real calls."""
    content = (
        "Sure, running now.\n"
        '<|tool_response>response:bash{value:<|"|>Creating project...<|"|>}<tool_call|>'
        '<|tool_response>response:glob{files:[<|"|>app/<|"|>,<|"|>package.json<|"|>]}<tool_call|>'
        "\nAll done."
    )
    calls, clean = _extract_tool_calls(content)
    assert calls == []
    assert "<|tool_response>" not in clean
    assert "<tool_call|>" not in clean
    assert "response:bash" not in clean
    assert "Sure, running now." in clean
    assert "All done." in clean


def test_hallucinated_tool_response_flagged_as_failed():
    content = (
        '<|tool_response>response:bash{value:<|"|>ok<|"|>}<tool_call|>'
    )
    assert _looks_like_failed_tool_call(content)


def test_streaming_filter_hides_hallucinated_responses():
    text = (
        'before '
        '<|tool_response>response:view{content:<|"|>hi<|"|>}<tool_call|>'
        ' after'
    )
    got = _drive_filter(list(text))
    assert got == "before  after"


def test_tool_calls_recovered_from_thinking_stream():
    """Regression: if the model keeps <think> open across tool_call blocks
    (observed on harmony-style channels: "...<channel|><tool_call>..."),
    the streaming parser routes the whole payload to `thinking` and the
    tool calls never fire. LlmBridge.complete() must scan BOTH streams so
    the loop never stalls. Here we simulate the bridge's fallback directly."""
    thinking = (
        "I'll gather context.<channel|>"
        '<tool_call>{"name":"view","id":"v1","input":{"path":"README.md"}}</tool_call>'
        '<tool_call>{"name":"glob","id":"g1","input":{"pattern":"src/**/*.py"}}</tool_call>'
    )
    content = ""

    calls, clean_content = _extract_tool_calls(content)
    assert calls == []

    if not calls and thinking:
        promoted, clean_thinking = _extract_tool_calls(thinking)
        if promoted:
            calls = promoted
            thinking = clean_thinking

    assert [c["name"] for c in calls] == ["view", "glob"]
    assert "<tool_call>" not in thinking
    assert "I'll gather context." in thinking


def test_plain_text_has_no_tool_calls():
    content = "Here is a plan:\n1. do thing\n2. do other thing"
    calls, clean = _extract_tool_calls(content)
    assert calls == []
    assert clean == content.strip()


def test_looks_like_failed_tool_call_positive():
    assert _looks_like_failed_tool_call(
        "I will call:write now but produce broken json"
    )
    assert _looks_like_failed_tool_call(
        "<tool_call>{this is not json</tool_call>"
    )
    assert _looks_like_failed_tool_call(
        "<|tool_call>garbled<tool_call|>"
    )


def test_looks_like_failed_tool_call_negative():
    assert not _looks_like_failed_tool_call("Just a normal chat reply.")
    assert not _looks_like_failed_tool_call("")


# ----------------------------------------------------------------------
# Regression: mixed-marker <tool_call>...<tool_call|> block + hallucinated
# tool_response interleaved with a broken shorthand grep call. This is
# the exact raw-output the /start skill produced on gemma-4 Q4. Before
# the fix both calls were silently dropped and the turn errored with
# "could not be parsed" — after the fix the well-formed ask_question
# block parses and fires.
# ----------------------------------------------------------------------

def test_mixed_marker_canonical_open_harmony_close_is_recovered():
    content = (
        '<tool_call>\n'
        '{"name":"ask_question","id":"aq1","input":{"questions":['
        '{"id":"q1","prompt":"Where are you at?","options":['
        '{"id":"A","label":"No idea"},{"id":"B","label":"Vague"}'
        ']}]}}\n'
        '<tool_call|>'
    )
    calls, clean = _extract_tool_calls(content)
    assert [c["name"] for c in calls] == ["ask_question"]
    assert calls[0]["id"] == "aq1"
    assert "<tool_call" not in clean


def test_start_skill_raw_output_recovers_ask_question():
    """The verbatim raw output reported by the user. It packs three
    blocks: a shorthand grep with an invalid JSON escape (`\\.md$`),
    a hallucinated tool_response the model narrates to itself, and a
    well-formed ask_question JSON block wrapped in mixed markers."""
    raw = (
        '<|tool_call>call:grep{pattern: "\\.md$", include_pattern: "design/gdd/*.md"}'
        '<tool_call|>'
        '<|tool_response>response:grep{value:<|"|>No matches found.<|"|>}'
        '<tool_call|>'
        '<tool_call>\n'
        '{"name": "ask_question", "id": "aq1", "input": {"questions": ['
        '{"id":"q1","prompt":"Welcome! Where are you at?",'
        '"options":[{"id":"A","label":"No idea yet"},'
        '{"id":"B","label":"Vague idea"},'
        '{"id":"C","label":"Clear concept"},'
        '{"id":"D","label":"Existing work"}]}]}}\n'
        '<tool_call|>'
    )
    calls, clean = _extract_tool_calls(raw)

    # Must find at least the ask_question call; the grep block may or
    # may not recover depending on how far the lenient parser gets, but
    # the well-formed JSON tool call is non-negotiable.
    names = [c["name"] for c in calls]
    assert "ask_question" in names
    ask_calls = [c for c in calls if c["name"] == "ask_question"]
    assert ask_calls[0]["input"]["questions"][0]["id"] == "q1"
    assert len(ask_calls[0]["input"]["questions"][0]["options"]) == 4

    # Hallucinated tool_response must be stripped so it doesn't leak
    # back into history and confuse later turns.
    assert "tool_response" not in clean.lower()
    assert "No matches found." not in clean


def test_invalid_backslash_in_json_string_is_recovered():
    """Strict JSON rejects ``\\.`` as an unknown escape, but Q4 gemma-4
    writes regex patterns directly into tool args. The lenient parser
    must double the backslash instead of dropping the whole call."""
    content = (
        '<tool_call>'
        '{"name":"grep","id":"g1","input":{"pattern":"\\.md$"}}'
        '</tool_call>'
    )
    calls, _ = _extract_tool_calls(content)
    assert len(calls) == 1
    assert calls[0]["name"] == "grep"
    # The doubled backslash is the model's intent preserved — grep will
    # see the literal "\.md$" which is what its regex engine expects.
    assert calls[0]["input"]["pattern"] == "\\.md$"


def test_shorthand_grep_with_invalid_backslash_regex():
    content = (
        '<|tool_call>'
        'call:grep{pattern: "\\.md$", path: "design/gdd/"}'
        '<tool_call|>'
    )
    calls, _ = _extract_tool_calls(content)
    assert len(calls) == 1
    assert calls[0]["name"] == "grep"
    assert calls[0]["input"]["pattern"] == "\\.md$"


# ----------------------------------------------------------------------
# Regression: structurally broken array (`[{…}], {…}, {…}]`) recovery
# ----------------------------------------------------------------------

def test_early_array_close_recovery_on_ask_question_options():
    """Exact raw output observed with gemma-4 Q4 on /start.

    The model wraps the shorthand call in doubled braces, then closes
    the `options` array after the first item, then keeps appending two
    more items before the real close. All three tokens are malformed:

      <|tool_call>call:ask_question{{…"options": [{…}], {…}, {…}]…}}<tool_call|>

    After the fix, the parser should recover every option."""
    content = (
        '<|tool_call>'
        'call:ask_question{{"questions": [{"id": "review_mode", '
        '"prompt": "How much review?", "options": ['
        '{"id": "Full", "label": "Full"}], '
        '{"id": "Lean (recommended)", "label": "Lean (recommended)"}, '
        '{"id": "Solo", "label": "Solo"}], '
        '"allow_multiple": false}]}}'
        '<tool_call|>'
    )
    calls, _ = _extract_tool_calls(content)
    assert [c["name"] for c in calls] == ["ask_question"]
    qs = calls[0]["input"]["questions"]
    assert len(qs) == 1
    assert qs[0]["id"] == "review_mode"
    opts = qs[0]["options"]
    assert len(opts) == 3
    assert [o["id"] for o in opts] == ["Full", "Lean (recommended)", "Solo"]
    assert qs[0]["allow_multiple"] is False


def test_early_array_close_does_not_false_positive_on_valid_json():
    """The recovery must NOT damage legitimate `]` tokens followed by
    more object keys at a higher nesting level. Here `[1,2],` is a
    well-formed array value — removing the `]` would destroy the shape."""
    content = (
        '<tool_call>'
        '{"name":"write","id":"w1","input":{"numbers":[1,2], "path":"a.txt"}}'
        '</tool_call>'
    )
    calls, _ = _extract_tool_calls(content)
    assert len(calls) == 1
    assert calls[0]["input"]["numbers"] == [1, 2]
    assert calls[0]["input"]["path"] == "a.txt"


def test_relax_json_preserves_colons_inside_string_values():
    """Regression: ``_relax_json`` must be string-aware. When a JSON
    string value contains ``word:`` preceded by whitespace (e.g. an
    ask_question prompt like "One setup choice: how much..."), the old
    regex would misidentify ``choice`` as an unquoted key and rewrite
    the value to ``"One setup "choice": how..."`` which then broke the
    whole blob. All later fixers inherited that corruption and the turn
    failed with "could not be parsed"."""
    raw = (
        '<|tool_call>call:ask_question{{"questions": ['
        '{"id": "review_mode", '
        '"prompt": "One setup choice: how much design review would you want '
        'as you work through the workflow?", '
        '"options": ['
        '{"id": "Full", "label": "Full"}], '
        '{"id": "Lean (recommended)", "label": "Lean (recommended)"}, '
        '{"id": "Solo", "label": "Solo"}], '
        '"allow_multiple": false}]}}<tool_call|>'
    )
    calls, _ = _extract_tool_calls(raw)
    assert [c["name"] for c in calls] == ["ask_question"]
    q = calls[0]["input"]["questions"][0]
    # Prompt preserved verbatim, no quote corruption around "choice:"
    assert (
        q["prompt"]
        == "One setup choice: how much design review would you want "
           "as you work through the workflow?"
    )
    assert [o["id"] for o in q["options"]] == [
        "Full", "Lean (recommended)", "Solo",
    ]


def test_relax_json_does_not_rewrite_keys_inside_strings():
    """Unit-level guard for the string-aware split: a value that looks
    like ``"... path: foo ..."`` must not be rewritten into
    ``"... "path": foo ..."``."""
    from agent.llm_bridge import _relax_json
    src = '{"message": "see path: /tmp/x for details", answer: yes}'
    out = _relax_json(src)
    # The string value is untouched...
    assert '"see path: /tmp/x for details"' in out
    # ...but the real unquoted key `answer` IS still relaxed.
    assert '"answer"' in out


def test_early_array_close_preserves_strings_with_stray_brackets():
    """A `]` appearing inside a string literal is not a structural close
    and must never be touched by the recovery."""
    content = (
        '<tool_call>'
        '{"name":"write","id":"w1","input":{"path":"a.txt",'
        '"content":"closing] bracket, {fake object"}}'
        '</tool_call>'
    )
    calls, _ = _extract_tool_calls(content)
    assert len(calls) == 1
    assert calls[0]["input"]["content"] == "closing] bracket, {fake object"


# ----------------------------------------------------------------------
# _ToolCallTokenFilter (streaming content sanitizer)
# ----------------------------------------------------------------------

def _drive_filter(chunks: list[str]) -> str:
    f = _ToolCallTokenFilter()
    out: list[str] = []
    for c in chunks:
        out.extend(f.feed(c))
    out.extend(f.flush())
    return "".join(out)


def test_filter_hides_canonical_tool_call():
    text = 'prefix <tool_call>{"name":"x"}</tool_call> suffix'
    # Stream one char at a time to stress buffer logic
    got = _drive_filter(list(text))
    assert got == "prefix  suffix"


def test_filter_hides_gemma_variant():
    text = 'before <|tool_call>call:write{"x":1}<tool_call|> after'
    got = _drive_filter(list(text))
    assert got == "before  after"


def test_filter_drops_unterminated_tool_call():
    text = 'visible <tool_call>{"name":"x"} (never closed)'
    got = _drive_filter(list(text))
    assert got == "visible "


def test_filter_passes_normal_text_unchanged():
    text = "no tool calls here, just words."
    got = _drive_filter([text])
    assert got == text
