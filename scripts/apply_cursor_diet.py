"""
scripts/apply_cursor_diet.py

Turns on the Cursor-style context diet for a given project:
  retrieval_mode         = balanced
  chunk_budget_tokens    = 16000
  tool_result_max_chars  = 8000
  protect_last_k         = 3
  auto_compact           = True
  honor_gitignore        = True

Usage: python scripts/apply_cursor_diet.py <project_root>
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

# Allow running from repo root without installing.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from api.settings_store import load_settings, save_settings


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    root = Path(sys.argv[1]).resolve()
    if not root.is_dir():
        print(f"[ERROR] not a directory: {root}")
        return 1

    s = load_settings(root)
    s.retrieval_mode        = "balanced"
    s.chunk_budget_tokens   = 16_000
    s.tool_result_max_chars = 8_000
    s.protect_last_k        = 3
    s.auto_compact          = True
    s.honor_gitignore       = True
    save_settings(root, s)

    print(f"[ok] Cursor-style context diet applied to: {root}")
    print(json.dumps(s.to_dict(), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
