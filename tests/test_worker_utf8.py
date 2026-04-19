"""
tests/test_worker_utf8.py

Regression test for the Windows cp1252 UnicodeEncodeError that killed the
llama_cpp worker mid-stream whenever the model emitted an emoji (🎯, U+1F3AF).

This test spawns the actual worker subprocess with the same flags the
LlmBridge uses, then:

  * Forces the child's stdout to cp1252 *first* (to reproduce the crash
    pre-fix in a test that fails loudly if we ever regress).
  * Confirms the new worker-side reconfigure()/fallback path keeps NDJSON
    intact when the bridge-level PYTHONIOENCODING=utf-8 is also present.

We don't call llama_cpp — we just invoke the _emit() function the worker
uses to write NDJSON. That's the exact line that was crashing.

Run:
    python tests/test_worker_utf8.py
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

# The test itself prints emoji from inside PowerShell (cp1252). Reconfigure
# stdout so this harness prints cleanly on Windows — the fix we're testing
# in the worker is the same trick.
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:
        pass


REPO  = Path(__file__).resolve().parent.parent
BRIDGE_PYTHON = Path(
    r"C:\Users\aaron\Desktop\Code looper\Gemma4-e4b-local-cuda-vram-load-example"
    r"\backend\.venv\Scripts\python.exe"
)

# The emoji that was crashing the worker in production.
PAYLOAD = {"type": "token", "content": "🎯 plan: do the thing"}

# A one-liner that imports the worker module so its top-level
# sys.stdout.reconfigure() executes, then writes our payload via _emit().
# We put this in a file instead of -c so Python is happy with the Unicode.
HARNESS = (
    "import sys, json\n"
    "sys.path.insert(0, r'" + str(REPO / 'gemma4_backend') + "')\n"
    "from app.llm import worker\n"
    "worker._emit(" + repr(PAYLOAD) + ")\n"
)


def _run(env_extra: dict[str, str], force_cp1252: bool) -> tuple[int, str, str]:
    """
    Run HARNESS with env overlaid on top of os.environ. If force_cp1252,
    unset PYTHONIOENCODING / PYTHONUTF8 so the child falls back to the
    Windows ANSI code page (cp1252). That's the pre-fix crash scenario.
    """
    env = os.environ.copy()
    if force_cp1252:
        env.pop("PYTHONIOENCODING", None)
        env.pop("PYTHONUTF8", None)
    env.update(env_extra)

    proc = subprocess.run(
        [str(BRIDGE_PYTHON), "-c", HARNESS],
        capture_output=True,
        env=env,
        # Decode as UTF-8 so we can see what the child actually wrote. If
        # the child wrote raw cp1252 bytes from a JSON-escape sequence
        # (ensure_ascii=True), UTF-8 decode still works because \uXXXX is
        # ASCII.
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )
    return proc.returncode, proc.stdout, proc.stderr


def main() -> int:
    if not BRIDGE_PYTHON.exists():
        print(f"[SKIP] bridge python not found: {BRIDGE_PYTHON}")
        return 0

    print("Worker UTF-8 regression test\n")

    # --------------------------------------------------------------
    # 1. Bridge-injected env (PYTHONIOENCODING=utf-8) — happy path
    # --------------------------------------------------------------
    print("[1] With bridge env (PYTHONIOENCODING=utf-8, PYTHONUTF8=1)")
    rc, out, err = _run(
        env_extra={"PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"},
        force_cp1252=False,
    )
    if rc != 0:
        print(f"  [FAIL] exit={rc} stderr={err!r}")
        return 1
    try:
        frame = json.loads(out.strip().splitlines()[-1])
    except Exception as e:
        print(f"  [FAIL] could not parse NDJSON: {e} | raw={out!r}")
        return 1
    if frame.get("content") != PAYLOAD["content"]:
        print(f"  [FAIL] content mismatch: {frame!r}")
        return 1
    print(f"  [ok] emoji survived round-trip: {frame['content']!r}")

    # --------------------------------------------------------------
    # 2. Forced cp1252 — proves the in-worker reconfigure() still saves us
    #    even if something strips PYTHONIOENCODING. This is the exact
    #    failure mode the user hit.
    # --------------------------------------------------------------
    print("[2] Without bridge env (stdout defaults to cp1252)")
    rc, out, err = _run(env_extra={}, force_cp1252=True)
    if rc != 0:
        print(f"  [FAIL] worker crashed again: exit={rc}")
        print(f"  stderr: {err}")
        return 1
    # Either the reconfigure() path succeeded (UTF-8 bytes) or the
    # ensure_ascii=True fallback ran (\ud83c\udfaf). Both count as "did
    # not crash"; we just need valid JSON + the emoji content.
    last = out.strip().splitlines()[-1]
    frame = json.loads(last)
    if "🎯" not in frame["content"] and "\\ud83c" not in last:
        print(f"  [FAIL] emoji missing from output: {last!r}")
        return 1
    print(f"  [ok] worker survived; content={frame['content']!r}")

    print("\nWORKER UTF-8 REGRESSION TEST: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
