"""api/files_router.py — directory listing for the file tree."""
from __future__ import annotations
from pathlib import Path
from fastapi import APIRouter

router = APIRouter(prefix="/api/files", tags=["files"])

# Directories to always hide in the file tree
_HIDDEN_DIRS = {
    ".git", "node_modules", "__pycache__", ".mypy_cache", ".pytest_cache",
    "venv", ".venv", "dist", "build", ".next", ".nuxt", ".forge",
}


@router.get("/list")
def list_dir(root: str, path: str = ""):
    """
    Returns immediate children of (root/path).
    Flat one-level list — the UI lazy-loads subtrees.
    """
    try:
        root_p = Path(root).resolve()
        target = (root_p / path).resolve() if path else root_p

        # Guard against path traversal
        if root_p not in target.parents and target != root_p:
            return []

        if not target.exists() or not target.is_dir():
            return []

        entries = []
        for e in sorted(target.iterdir(), key=lambda p: (p.is_file(), p.name.lower())):
            if e.name.startswith(".") and e.name not in (".env.example",):
                continue
            if e.is_dir() and e.name in _HIDDEN_DIRS:
                continue
            try:
                rel = str(e.relative_to(root_p)).replace("\\", "/")
            except ValueError:
                continue
            entries.append({
                "name":   e.name,
                "path":   rel,
                "is_dir": e.is_dir(),
            })
        return entries
    except Exception:
        return []


@router.get("/search")
def search_files(root: str, q: str = "", limit: int = 20):
    """Fast name-substring search used by @ file mentions in chat."""
    try:
        root_p = Path(root).resolve()
        if not root_p.is_dir():
            return []

        needle = (q or "").lower()
        results: list[dict] = []

        def walk(d: Path, depth: int) -> None:
            if len(results) >= limit or depth > 8:
                return
            try:
                entries = list(d.iterdir())
            except OSError:
                return
            for e in entries:
                if len(results) >= limit:
                    return
                if e.name.startswith("."):
                    continue
                if e.is_dir() and e.name in _HIDDEN_DIRS:
                    continue
                name_lower = e.name.lower()
                if not needle or needle in name_lower:
                    try:
                        rel = str(e.relative_to(root_p)).replace("\\", "/")
                    except ValueError:
                        continue
                    results.append({
                        "name":   e.name,
                        "path":   rel,
                        "is_dir": e.is_dir(),
                    })
                if e.is_dir():
                    walk(e, depth + 1)

        walk(root_p, 0)
        results.sort(key=lambda x: (
            0 if x["name"].lower().startswith(needle) else 1,
            len(x["path"]),
            x["path"],
        ))
        return results[:limit]
    except Exception:
        return []
