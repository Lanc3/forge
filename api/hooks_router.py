"""api/hooks_router.py — inspect and manually fire lifecycle hooks."""
from __future__ import annotations

import json
from pathlib import Path
from fastapi import APIRouter
from pydantic import BaseModel

from agent.hooks import run_hook, HOOKS_CONFIG_CANDIDATES


router = APIRouter(prefix="/api/hooks", tags=["hooks"])


@router.get("/config")
def get_config(root: str):
    """Return the currently active hooks.json contents, if any."""
    rp = Path(root)
    for rel in HOOKS_CONFIG_CANDIDATES:
        p = rp / rel
        if p.is_file():
            try:
                return {
                    "path":    str(p),
                    "source":  rel,
                    "content": json.loads(p.read_text(encoding="utf-8")),
                }
            except Exception as e:
                return {"path": str(p), "source": rel, "error": str(e)}
    return {"path": None, "source": None, "content": None}


class RunBody(BaseModel):
    root:    str
    event:   str
    context: dict | None = None


@router.post("/run")
def run(body: RunBody):
    """Fire a lifecycle event manually (for testing / UI test buttons)."""
    rp = Path(body.root)
    results = run_hook(rp, body.event, body.context or {})
    return [
        {
            "event":     r.event,
            "command":   r.command,
            "exit":      r.exit,
            "stdout":    r.stdout,
            "stderr":    r.stderr,
            "timed_out": r.timed_out,
        }
        for r in results
    ]
