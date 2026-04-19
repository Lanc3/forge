# Forge

Local agentic coding harness. Cursor-style UI, Gemma 4 running natively on
your GPU, no network calls. Built on the patterns from the `opencode`,
`claudelike`, and `gemma4_example` learning resources, extended with two
original differentiators: **context chunking** and **MemPalace** codebase
memory.

## Quick start (Windows)

**One-time, one-click:**

1. Extract this zip anywhere
2. Double-click `setup-and-run.bat`

That's it. The script will:
- Install Python dependencies into your existing Gemma4 `.venv`
- Install Node dependencies into `electron/node_modules` (first run only)
- Start the FastAPI backend at `http://127.0.0.1:8790`
- Launch the Electron UI
- Open the welcome screen so you can pick a project directory

**Prerequisites:**
- Node.js installed (for the Electron UI)
- Your existing Gemma4 example at
  `C:\Users\aaron\Desktop\Code looper\Gemma4-e4b-local-cuda-vram-load-example\`
  with its `.venv` and the downloaded GGUF model

If your Gemma4 folder is somewhere else, edit `.forge.env` first and point
`FORGE_PYTHON_EXE`, `FORGE_MODEL_PATH`, and `FORGE_BACKEND_ROOT` at the
right places.

## What's included

```
forge/
├── setup-and-run.bat      ← Windows: double-click this
├── run.sh                 ← macOS/Linux
├── .forge.env             ← pre-filled with your paths
├── README.md
├── requirements.txt
│
├── agent/                 Core agent engine
│   ├── agent_loop.py         infinite tool-call loop, cancel, permission blocking
│   ├── llm_bridge.py         subprocess bridge + tool-call extraction
│   └── inference_profiles.py
│
├── tools/                 Tools the agent can call
│   ├── tool_registry.py      central dispatch, BaseTool protocol
│   ├── permission_gate.py    bash blocks for approval, writes auto-apply
│   ├── bash_tool.py          shell execution
│   ├── view_tool.py          read files with line ranges
│   ├── edit_tool.py          surgical str_replace editing + PatchStore
│   ├── write_tool.py         create/overwrite files
│   ├── glob_grep_tool.py     file search
│   └── sub_agent_tool.py     spawn child agents for bounded tasks
│
├── chunker/               Context chunking (our differentiator #1)
│   ├── chunker.py            semantic splitter + SQLite ChunkStore
│   ├── relevance_scorer.py   TF-IDF scoring, no embedding model needed
│   └── prompt_assembler.py   stitches everything within token budget
│
├── memory/                MemPalace (our differentiator #2)
│   ├── memory_store.py       SQLite key→value fact store
│   └── memory_tools.py       memory_write / memory_read tools
│
├── summarizer/            History compression
│   └── summarizer.py
│
├── api/                   FastAPI + WebSocket layer
│   ├── main.py
│   ├── ws_router.py          streaming NDJSON events
│   ├── session_store.py
│   ├── session_router.py
│   ├── permission_router.py
│   ├── patch_router.py       revert endpoint for the diff viewer
│   ├── files_router.py       file tree listing
│   └── config.py
│
├── gemma4_backend/        Bundled fallback of your Gemma4 example
│   └── app/
│       ├── llm/worker.py     (used by Forge's subprocess bridge)
│       └── llama_env.py
│
├── electron/              Electron + React + TypeScript UI
│   └── src/
│       ├── App.tsx              three-pane Cursor layout
│       └── components/...
│
└── tests/
    └── smoke_test.py      end-to-end test of tools/chunker/memory
```

## Architecture

```
┌─ Electron + React UI ─────────────────────────────────────────┐
│   FileTree · DiffViewer · ChatPanel · ActivityFeed · TokenBar │
└───────────────────────────────▲───────────────────────────────┘
                                │ WebSocket (NDJSON events)
┌───────────────────────────────▼───────────────────────────────┐
│   FastAPI backend                                             │
│   ┌─────────────────┐  ┌──────────────────┐  ┌─────────────┐  │
│   │   AgentLoop     │  │ PromptAssembler  │  │ Summarizer  │  │
│   │   (tool-call)   │  │ (chunker +       │  │ (compresses │  │
│   │                 │  │  MemPalace)      │  │  history)   │  │
│   └─────────▲───────┘  └──────▲───────────┘  └─────▲───────┘  │
│             │                 │                     │         │
│   ┌─────────┴─────────────────┴─────────────────────┴──────┐  │
│   │   LlmBridge → llama_cpp subprocess worker             │  │
│   └────────────────────────▲──────────────────────────────┘  │
└───────────────────────────────┼──────────────────────────────┘
                                │
                   gemma-4-E4B-it-Q4_K_M.gguf
```

## Token budget

Default split across the 65 536-token Gemma 4 context window. Every slot is
now measured directly against the actual bytes we hand to `llama.cpp` (not
estimated blind) — the `chars/token` ratio self-calibrates from `usage.prompt_tokens`
after every turn, so the numbers you see in `TokenBar` are what the model
really sees.

| Slot              | Tokens | Managed by                                                              |
|-------------------|-------:|-------------------------------------------------------------------------|
| System + memories |  8 000 | `PromptAssembler`                                                       |
| Retrieved chunks  | 32 000 | `RelevanceScorer` + assembler (tunable per-project via `retrieval_mode` & `chunk_budget_tokens`) |
| Conversation      | 24 000 | `AgentLoop` (auto-summarises at 18k, protects last K turns)             |
| Margin            |  1 536 | left over                                                               |

Hover the `hist` meter in the status bar to see the live per-component
breakdown (`system`, `retrieval`, `history`, `tool results`).

## Context engineering

A high-quality agent loop is as much about what you leave out as what you
fit in. Forge implements the same cascade used by Cursor / Claude Code /
Aider, ordered least to most destructive:

1. **Soft-trim tool output on arrival** — when a `view`/`grep`/`bash` result
   exceeds `tool_result_max_chars`, the middle is replaced with a
   "truncated N chars; re-run with narrower args" marker. Head and tail
   stay intact so the model retains the shape of the output. Controlled
   per-project in Settings. Default off to preserve legacy behavior.
2. **Hard-clear old tool results** — once a call is `protect_last_k` rounds
   old, its body is replaced with a one-line placeholder ("tool=grep
   input={...}; re-run if needed"). The call record stays; only the
   re-fetchable payload is discarded. This is the single highest-leverage
   compaction step in long coding sessions.
3. **Protect-recent summarize** — `/compact` (and auto-compact above
   18k tokens) now summarize only the *prefix* of history and keep the
   last `protect_last_k` turns verbatim. The `/compact preserve <text>`
   form accepts a free-text hint passed to the summarizer's system prompt.
4. **Retrieval modes** — `retrieval_mode = off | minimal | balanced | full`.
   `minimal` and `balanced` are path-first: when you say "read `src/auth.py`",
   chunks from that file fill a sub-budget before any global TF-IDF is added.

### Settings & env vars

Every knob is per-project (`<root>/.forge/settings.json`) and honored by
corresponding `FORGE_*` env vars for headless runs:

| Setting                   | Env var                        | Default | Notes                                 |
|---------------------------|--------------------------------|--------:|---------------------------------------|
| `retrieval_mode`          | `FORGE_RETRIEVAL_MODE`         | `full`  | `off` / `minimal` / `balanced` / `full` |
| `chunk_budget_tokens`     | `FORGE_CHUNK_BUDGET_TOKENS`    |     `0` | `0` ⇒ use class default (32 000)      |
| `tool_result_max_chars`   | `FORGE_TOOL_RESULT_MAX_CHARS`  |     `0` | `0` ⇒ disabled (no soft-trim)         |
| `protect_last_k`          | `FORGE_PROTECT_LAST_K`         |     `0` | `0` ⇒ legacy replace-all summarize    |
| `auto_compact`            | `FORGE_AUTO_COMPACT`           |  `true` | Runs summarizer above threshold       |
| `honor_gitignore`         | `FORGE_HONOR_GITIGNORE`        | `false` | Applies `.gitignore`/`.forgeignore` to chunker + glob/grep |

### Session persistence

Session history, summary, todos, mode, profile, and calibration are stored
in `<root>/.forge/sessions.db` (SQLite). Restarting the backend or reloading
the window preserves the full transcript, so `/clear` is a safe "I really
mean it" operation rather than the only way to recover from desync.

## Usage

1. Launch via `setup-and-run.bat`
2. In the welcome screen, click **open project directory** and pick the
   repo you want Forge to work on
3. The harness indexes that project's files into `.forge/chunks.db` and
   `.forge/memory.db` inside the project (both git-ignorable)
4. Type a request in the chat panel — tool activity streams in-line
5. When the agent runs bash, you get a permission modal — press Enter to
   approve, Esc to deny
6. File edits apply immediately; they show up in the middle pane with a
   revert button

## Key design decisions

**Subprocess isolation for the model.** Every inference call spawns a
fresh worker subprocess (reusing `app/llm/worker.py` from your Gemma4
example), so CUDA driver crashes never take down the harness.

**Tool-call protocol via structured prompts.** Gemma 4 doesn't expose
native function calling in `llama_cpp`. We inject tool definitions into
the system prompt and parse `<tool_call>{...}</tool_call>` blocks from the
model's raw output. See `agent/llm_bridge.py`.

**TF-IDF over embeddings.** The relevance scorer uses cosine TF-IDF
instead of vector embeddings. No extra model to load, no GPU competition
with Gemma, and good enough for top-K code retrieval.

**Split permission model.** Bash blocks the agent loop and waits for
approval. File edits don't block — they go through, log to `PatchStore`,
and show a one-click revert in the UI. Same trade-off Cursor makes.

**Sub-agents stay stateless.** When the main agent needs to search the
codebase, it can spawn a sub-agent with read-only tools (view, glob,
grep). The sub-agent runs autonomously and returns a single summary
string. The main agent's context never sees the raw tool output.

## Smoke test

To verify the harness works before connecting the model:

```
python tests/smoke_test.py
```

Runs all tools, chunker, memory, and relevance scorer against a fake
project in /tmp. Uses no model.

## Troubleshooting

**"Python interpreter not found"** — edit `.forge.env` and fix
`FORGE_PYTHON_EXE` to point at the `python.exe` in your Gemma4 `.venv\Scripts\`.

**"Model file not found"** — your `google_gemma-4-E4B-it-Q4_K_M.gguf`
lives in a different place. Find it and update `FORGE_MODEL_PATH`.

**The UI connects but nothing happens when I send a message** — check the
backend window for errors. Most likely the llama_cpp subprocess couldn't
find CUDA or the model. Those errors will surface as NDJSON `error`
events in the UI too.

**"npm install failed"** — Node.js isn't installed or isn't on PATH.
Install from https://nodejs.org and re-run.

## Credits

Patterns studied and adapted from:
- `opencode-ai/opencode` — agent loop, tool interface, summarizer flow
- `claude-code` / `claudelike` — bridge/session pattern, tool verb mapping
- `gemma4_example` — subprocess model worker, CUDA env setup, inference profiles
