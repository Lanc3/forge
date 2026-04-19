"""api/mcp_router.py — MCP server config + runtime status."""
from __future__ import annotations

from pathlib import Path
from fastapi import APIRouter
from pydantic import BaseModel

from forge_mcp.manager import get_mcp_manager, McpServerConfig


router = APIRouter(prefix="/api/mcp", tags=["mcp"])


@router.get("/list")
def list_servers(root: str):
    mgr = get_mcp_manager(Path(root))
    return mgr.summary()


class UpsertBody(BaseModel):
    root:    str
    name:    str
    command: str
    args:    list[str] = []
    env:     dict[str, str] = {}
    enabled: bool = True


@router.post("/upsert")
def upsert_server(body: UpsertBody):
    mgr = get_mcp_manager(Path(body.root))
    configs = mgr.load_config()
    configs[body.name] = McpServerConfig(
        name=body.name,
        command=body.command,
        args=body.args,
        env=body.env,
        enabled=body.enabled,
    )
    mgr.save_config(configs)
    return {"ok": True}


class NameBody(BaseModel):
    root: str
    name: str


@router.post("/remove")
def remove_server(body: NameBody):
    mgr = get_mcp_manager(Path(body.root))
    configs = mgr.load_config()
    if body.name in configs:
        configs.pop(body.name)
        mgr.save_config(configs)
    if body.name in mgr.servers:
        try:
            mgr.servers[body.name].stop()
        except Exception:
            pass
        mgr.servers.pop(body.name, None)
    return {"ok": True}


@router.post("/restart")
def restart_server(body: NameBody):
    mgr = get_mcp_manager(Path(body.root))
    if body.name in mgr.servers:
        try:
            mgr.servers[body.name].stop()
        except Exception:
            pass
        mgr.servers.pop(body.name, None)
    mgr.start_enabled()
    return {"ok": True, "summary": mgr.summary()}


@router.post("/start-all")
def start_all(root: str):
    mgr = get_mcp_manager(Path(root))
    return {"started": mgr.start_enabled(), "summary": mgr.summary()}


@router.post("/stop-all")
def stop_all(root: str):
    mgr = get_mcp_manager(Path(root))
    mgr.stop_all()
    return {"ok": True}
