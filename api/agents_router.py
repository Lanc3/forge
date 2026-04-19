"""api/agents_router.py — list/read/toggle named sub-agent personas."""
from __future__ import annotations

from pathlib import Path
from fastapi import APIRouter
from pydantic import BaseModel

from agent.agents_loader import discover_agents
from api.settings_store import load_settings, save_settings


router = APIRouter(prefix="/api/agents", tags=["agents"])


@router.get("/list")
def list_agents(root: str):
    rp = Path(root)
    settings = load_settings(rp)
    toggles = getattr(settings, "agent_toggles", {}) or {}
    agents = discover_agents(project_root=rp, toggles=toggles)
    return [a.to_dict() for a in agents.agents]


@router.get("/body")
def agent_body(root: str, name: str):
    rp = Path(root)
    agents = discover_agents(project_root=rp)
    agent = agents.get(name)
    if not agent:
        return {"error": f"Agent '{name}' not found"}
    return {
        "name":        agent.name,
        "description": agent.description,
        "meta":        agent.meta,
        "body":        agent.body,
    }


class ToggleBody(BaseModel):
    root:    str
    name:    str
    enabled: bool


@router.post("/toggle")
def toggle_agent(body: ToggleBody):
    rp = Path(body.root)
    settings = load_settings(rp)
    if not hasattr(settings, "agent_toggles") or settings.agent_toggles is None:
        settings.agent_toggles = {}
    settings.agent_toggles[body.name] = body.enabled
    save_settings(rp, settings)
    return {"ok": True}
