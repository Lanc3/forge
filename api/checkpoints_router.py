"""api/checkpoints_router.py — checkpoint (group-of-patches) endpoint."""
from __future__ import annotations

from pathlib import Path
from fastapi import APIRouter


router = APIRouter(prefix="/api/checkpoints", tags=["checkpoints"])


@router.get("/session/{session_id}")
def list_checkpoints(session_id: str):
    """Each turn's patches form a logical checkpoint."""
    from tools.edit_tool import get_patch_store
    patches = get_patch_store().for_session(session_id)
    # Group by 60-second window
    buckets: list[dict] = []
    current: dict | None = None
    for p in patches:
        t_bucket = int(p.created_at) // 60
        if current and current["bucket"] == t_bucket:
            current["patches"].append(p.patch_id)
            current["paths"].add(p.path)
        else:
            if current is not None:
                current["paths"] = sorted(current["paths"])
                buckets.append(current)
            current = {
                "bucket":     t_bucket,
                "created_at": p.created_at,
                "patches":    [p.patch_id],
                "paths":      {p.path},
            }
    if current is not None:
        current["paths"] = sorted(current["paths"])
        buckets.append(current)
    return buckets


@router.post("/revert-all/{session_id}")
def revert_all(session_id: str):
    from tools.edit_tool import get_patch_store
    store = get_patch_store()
    patches = list(reversed(store.for_session(session_id)))
    reverted: list[str] = []
    errors:   list[str] = []
    for p in patches:
        try:
            Path(p.path).write_text(p.old_text, encoding="utf-8")
            reverted.append(p.patch_id)
        except Exception as e:
            errors.append(f"{p.patch_id}: {e}")
    return {"reverted": reverted, "errors": errors}
