"""api/session_router.py — REST endpoints for session management."""
from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import APIRouter, Query

from api.session_store import get_session_store

router = APIRouter(prefix="/api/sessions", tags=["sessions"])


@router.get("/")
def list_sessions(project_root: str = Query("", description="Project root to scope the listing to")):
    """
    List sessions. When `project_root` is provided we read from that
    project's SQLite DB (so the history picker can show sessions that
    survived a backend restart); without it we fall back to the in-memory
    cache of sessions touched during this process.
    """
    store = get_session_store()
    root = Path(project_root) if project_root else None
    return store.list_sessions(root)


@router.post("/new")
def new_session():
    session_id = str(uuid.uuid4())
    return {"session_id": session_id}


@router.delete("/{session_id}")
def delete_session(session_id: str, project_root: str = Query("", description="Project root to route the delete to")):
    store = get_session_store()
    root = Path(project_root) if project_root else None
    ok = store.delete(session_id, root)
    if ok:
        return {"ok": True}
    return {"ok": False, "error": "Session not found"}
