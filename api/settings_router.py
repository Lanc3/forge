"""api/settings_router.py — read/write per-project Forge settings."""
from __future__ import annotations

from pathlib import Path
from fastapi import APIRouter
from pydantic import BaseModel

from api.settings_store import ForgeSettings, load_settings, save_settings
from api.config import get_config


router = APIRouter(prefix="/api/settings", tags=["settings"])


@router.get("/get")
def get_settings(root: str):
    return load_settings(Path(root)).to_dict()


class SetBody(BaseModel):
    root: str
    settings: dict


@router.post("/set")
def set_settings(body: SetBody):
    rp = Path(body.root)
    merged = load_settings(rp).to_dict()
    merged.update(body.settings or {})
    s = ForgeSettings.from_dict(merged)
    save_settings(rp, s)
    return {"ok": True, "settings": s.to_dict()}


@router.get("/env")
def get_env():
    cfg = get_config()
    return {
        "model_path":   cfg.model_path,
        "python_exe":   cfg.python_exe,
        "backend_root": cfg.backend_root,
        "n_ctx":        cfg.n_ctx,
        "host":         cfg.host,
        "port":         cfg.port,
    }


@router.get("/profiles")
def get_profiles():
    return [
        {"name": "gemma4_coder",      "description": "coding (balanced)"},
        {"name": "gemma4_planner",    "description": "planning (lower temp)"},
        {"name": "gemma4_general",    "description": "general chat"},
        {"name": "gemma4_json_strict","description": "strict JSON output"},
        {"name": "gemma4_summarizer", "description": "summarization"},
    ]
