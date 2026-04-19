"""POST /api/bash/kill — stop in-flight bash from the Electron UI."""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from tools import bash_registry as bash_reg

router = APIRouter(prefix="/api/bash", tags=["bash"])


class KillBody(BaseModel):
    session_id: str
    tool_call_id: str | None = None


@router.post("/kill")
def kill_shell(body: KillBody):
    killed = bash_reg.request_kill(body.session_id.strip(), body.tool_call_id)
    return {"ok": True, "killed": killed}
