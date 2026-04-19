"""api/permission_router.py — REST endpoint for permission responses (fallback to WebSocket)."""
from __future__ import annotations
from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter(prefix="/api/permissions", tags=["permissions"])


class PermissionResponse(BaseModel):
    session_id: str
    request_id: str
    granted:    bool


@router.post("/respond")
async def respond(body: PermissionResponse):
    """
    Fallback REST endpoint for permission decisions.
    Prefer the WebSocket permission_response message for lower latency.
    """
    from api.ws_router import _active_loops
    loop = _active_loops.get(body.session_id)
    if loop is None:
        return {"ok": False, "error": "No active session"}
    await loop.resolve_permission(body.request_id, body.granted)
    return {"ok": True}
