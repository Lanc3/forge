"""api/skills_router.py — list/toggle skills and add/remove skill roots."""
from __future__ import annotations

from pathlib import Path
from fastapi import APIRouter
from pydantic import BaseModel

from agent.skills import discover_skills, load_skill_body
from api.settings_store import load_settings, save_settings


router = APIRouter(prefix="/api/skills", tags=["skills"])


@router.get("/list")
def list_skills(root: str):
    rp = Path(root)
    settings = load_settings(rp)
    skills = discover_skills(
        project_root=rp,
        extra_roots=[Path(p) for p in settings.extra_skill_roots],
        user_toggles=settings.skill_toggles,
    )
    return [s.to_dict() for s in skills.skills]


@router.get("/diag")
def diagnose(root: str):
    """
    Diagnostic endpoint — returns which roots were searched, which ones
    exist on disk, and how many skills came from each. Useful when the UI
    shows fewer skills than expected.
    """
    rp = Path(root)
    settings = load_settings(rp)
    from agent.skills import _DEFAULT_ROOTS  # type: ignore

    roots = [
        ("project/skills",        rp / "skills"),
        ("project/.forge/skills", rp / ".forge" / "skills"),
        ("project/.cursor/skills", rp / ".cursor" / "skills"),
    ]
    for d in _DEFAULT_ROOTS:
        roots.append((f"default:{d}", Path(d)))
    for extra in settings.extra_skill_roots:
        roots.append((f"extra:{extra}", Path(extra)))

    out = []
    for label, p in roots:
        if not p.is_dir():
            out.append({"label": label, "path": str(p), "exists": False, "count": 0})
            continue
        count = sum(1 for _ in p.glob("*/SKILL.md")) + sum(1 for _ in p.glob("*/*/SKILL.md"))
        out.append({"label": label, "path": str(p), "exists": True, "count": count})

    skills = discover_skills(
        project_root=rp,
        extra_roots=[Path(p) for p in settings.extra_skill_roots],
        user_toggles=settings.skill_toggles,
    )
    return {
        "project_root":   str(rp),
        "resolved_root":  str(rp.resolve()) if rp.exists() else None,
        "roots":          out,
        "total_skills":   len(skills.skills),
        "skill_names":    [s.name for s in skills.skills],
        "backend_module": __file__,
    }


class ToggleBody(BaseModel):
    root: str
    name: str
    enabled: bool


@router.post("/toggle")
def toggle_skill(body: ToggleBody):
    rp = Path(body.root)
    settings = load_settings(rp)
    settings.skill_toggles[body.name] = body.enabled
    save_settings(rp, settings)
    return {"ok": True}


class AddRootBody(BaseModel):
    root: str
    path: str


@router.post("/add-root")
def add_root(body: AddRootBody):
    rp = Path(body.root)
    settings = load_settings(rp)
    if body.path not in settings.extra_skill_roots:
        settings.extra_skill_roots.append(body.path)
    save_settings(rp, settings)
    return {"ok": True, "extra_skill_roots": settings.extra_skill_roots}


@router.post("/remove-root")
def remove_root(body: AddRootBody):
    rp = Path(body.root)
    settings = load_settings(rp)
    settings.extra_skill_roots = [
        p for p in settings.extra_skill_roots if p != body.path
    ]
    save_settings(rp, settings)
    return {"ok": True, "extra_skill_roots": settings.extra_skill_roots}


@router.get("/body")
def skill_body(root: str, name: str):
    rp = Path(root)
    settings = load_settings(rp)
    skills = discover_skills(
        project_root=rp,
        extra_roots=[Path(p) for p in settings.extra_skill_roots],
        user_toggles=settings.skill_toggles,
    )
    skill = skills.get(name)
    if not skill:
        return {"error": f"Skill '{name}' not found"}
    return {"name": skill.name, "body": load_skill_body(skill)}
