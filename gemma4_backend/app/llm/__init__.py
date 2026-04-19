"""Gemma4-style `app.llm` package.

Bundled Forge ships the streaming NDJSON `worker` only (no legacy `runner`).
`python -m app.llm.worker` loads this package first; keep imports minimal so the
worker subprocess can start without optional modules.
"""

__all__: list[str] = []
