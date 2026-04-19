"""api/patch_router.py — revert endpoint consumed by the live diff UI."""
from __future__ import annotations
from pathlib import Path
from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter(prefix="/api/patches", tags=["patches"])


class RevertRequest(BaseModel):
    patch_id: str


@router.post("/revert")
def revert_patch(body: RevertRequest):
    from tools.edit_tool import get_patch_store
    store = get_patch_store()
    patch = store.revert(body.patch_id)
    if patch is None:
        return {"ok": False, "error": f"Patch {body.patch_id} not found"}
    try:
        Path(patch.path).write_text(patch.old_text, encoding="utf-8")
        return {"ok": True, "patch_id": body.patch_id, "path": patch.path}
    except Exception as e:
        return {"ok": False, "error": str(e)}


@router.get("/session/{session_id}")
def list_patches(session_id: str):
    from tools.edit_tool import get_patch_store
    patches = get_patch_store().for_session(session_id)
    return [
        {
            "patch_id":   p.patch_id,
            "path":       p.path,
            "created_at": p.created_at,
            "old_preview": p.old_text[:120],
            "new_preview": p.new_text[:120],
        }
        for p in patches
    ]


@router.get("/{patch_id}")
def get_patch(patch_id: str):
    """Return the full old/new text for a single patch (used by the diff viewer)."""
    from tools.edit_tool import get_patch_store
    store = get_patch_store()
    for p in store._patches:
        if p.patch_id == patch_id:
            return {
                "patch_id":   p.patch_id,
                "path":       p.path,
                "old_text":   p.old_text,
                "new_text":   p.new_text,
                "created_at": p.created_at,
            }
    return {"error": "Patch not found"}
