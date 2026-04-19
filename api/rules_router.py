"""api/rules_router.py — list project rules and toggle them."""
from __future__ import annotations

from pathlib import Path
from fastapi import APIRouter
from pydantic import BaseModel

from agent.rules_loader import load_rules
from api.settings_store import load_settings, save_settings


router = APIRouter(prefix="/api/rules", tags=["rules"])


@router.get("/list")
def list_rules(root: str):
    rp = Path(root)
    rules = load_rules(rp)
    settings = load_settings(rp)
    return [
        {
            **r.to_dict(),
            "enabled": settings.rule_toggles.get(r.path, True),
        }
        for r in rules.rules
    ]


class ToggleBody(BaseModel):
    root: str
    path: str
    enabled: bool


@router.post("/toggle")
def toggle_rule(body: ToggleBody):
    rp = Path(body.root)
    settings = load_settings(rp)
    settings.rule_toggles[body.path] = body.enabled
    save_settings(rp, settings)
    return {"ok": True}
