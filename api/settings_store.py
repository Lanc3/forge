"""
Per-project persisted settings — stored at <project>/.forge/settings.json.

Fields:
  mode                  : default mode when the UI opens (agent|plan|ask)
  profile               : default inference profile name
  skill_toggles         : { skill_name: bool }
  rule_toggles          : { rule_path: bool }
  extra_skill_roots     : [ paths ]

  # Context engineering (Phase B/C/D of the agent-context-control plan).
  # Defaults preserve today's behavior; shipping defaults will flip after
  # the full test suite validates the new plumbing.
  retrieval_mode        : off | minimal | balanced | full  (default "full")
  chunk_budget_tokens   : override PromptAssembler.CHUNK_BUDGET_TOKENS
                          (0 = use assembler default, currently 32_000)
  repo_map_tokens       : token budget for the signature-only repo map
                          (0 = disabled; default 0 until Phase C lands fully)
  tool_result_max_chars : soft-trim tool results on append; 0 = disabled
  protect_last_k        : number of most-recent turns to keep verbatim when
                          summarizing / hard-clearing tool results; 0 = off
  auto_compact          : whether AgentLoop should run the summarizer when
                          history crosses SUMMARIZE_THRESHOLD
  honor_gitignore       : skip files matched by .gitignore / .forgeignore
                          in the chunker and glob/grep tools
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, asdict
from pathlib import Path


SETTINGS_FILENAME = "settings.json"

_VALID_RETRIEVAL_MODES = {"off", "minimal", "balanced", "full"}


@dataclass
class ForgeSettings:
    mode: str = "agent"
    profile: str = "gemma4_coder"
    skill_toggles: dict[str, bool] = field(default_factory=dict)
    rule_toggles: dict[str, bool] = field(default_factory=dict)
    agent_toggles: dict[str, bool] = field(default_factory=dict)
    extra_skill_roots: list[str] = field(default_factory=list)

    # --- context engineering knobs ------------------------------------
    retrieval_mode: str = "full"
    chunk_budget_tokens: int = 0       # 0 → assembler default
    repo_map_tokens: int = 0           # 0 → disabled
    tool_result_max_chars: int = 0     # 0 → no soft-trim
    protect_last_k: int = 0            # 0 → old replace-all behavior
    auto_compact: bool = True
    honor_gitignore: bool = False

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "ForgeSettings":
        rmode = str(d.get("retrieval_mode", "full")).lower()
        if rmode not in _VALID_RETRIEVAL_MODES:
            rmode = "full"
        return cls(
            mode=str(d.get("mode", "agent")),
            profile=str(d.get("profile", "gemma4_coder")),
            skill_toggles=dict(d.get("skill_toggles", {})),
            rule_toggles=dict(d.get("rule_toggles", {})),
            agent_toggles=dict(d.get("agent_toggles", {})),
            extra_skill_roots=list(d.get("extra_skill_roots", [])),
            retrieval_mode=rmode,
            chunk_budget_tokens=_coerce_int(d.get("chunk_budget_tokens", 0)),
            repo_map_tokens=_coerce_int(d.get("repo_map_tokens", 0)),
            tool_result_max_chars=_coerce_int(d.get("tool_result_max_chars", 0)),
            protect_last_k=_coerce_int(d.get("protect_last_k", 0)),
            auto_compact=bool(d.get("auto_compact", True)),
            honor_gitignore=bool(d.get("honor_gitignore", False)),
        )


def _coerce_int(v, default: int = 0) -> int:
    try:
        i = int(v)
        return i if i >= 0 else default
    except (TypeError, ValueError):
        return default


def _path(project_root: Path) -> Path:
    return Path(project_root) / ".forge" / SETTINGS_FILENAME


def _apply_env_overrides(s: ForgeSettings) -> ForgeSettings:
    """
    Honor FORGE_* env vars for the context-engineering knobs so headless runs
    and .forge.env files can override per-project settings.json without needing
    a UI round-trip. Mirrors the convention in api/config.py.

    Only the Phase B-D knobs are exposed here; the core mode/profile settings
    stay purely per-project since they're UI-driven.
    """
    rm = os.environ.get("FORGE_RETRIEVAL_MODE")
    if rm and rm.lower() in _VALID_RETRIEVAL_MODES:
        s.retrieval_mode = rm.lower()
    for attr, env_key in (
        ("chunk_budget_tokens",   "FORGE_CHUNK_BUDGET_TOKENS"),
        ("repo_map_tokens",       "FORGE_REPO_MAP_TOKENS"),
        ("tool_result_max_chars", "FORGE_TOOL_RESULT_MAX_CHARS"),
        ("protect_last_k",        "FORGE_PROTECT_LAST_K"),
    ):
        v = os.environ.get(env_key)
        if v is not None:
            setattr(s, attr, _coerce_int(v, getattr(s, attr)))
    for attr, env_key in (
        ("auto_compact",    "FORGE_AUTO_COMPACT"),
        ("honor_gitignore", "FORGE_HONOR_GITIGNORE"),
    ):
        v = os.environ.get(env_key)
        if v is not None:
            setattr(s, attr, v.strip().lower() in ("1", "true", "yes", "on"))
    return s


def load_settings(project_root: Path) -> ForgeSettings:
    p = _path(project_root)
    if not p.is_file():
        return _apply_env_overrides(ForgeSettings())
    try:
        s = ForgeSettings.from_dict(json.loads(p.read_text(encoding="utf-8")))
    except Exception:
        s = ForgeSettings()
    return _apply_env_overrides(s)


def save_settings(project_root: Path, settings: ForgeSettings) -> None:
    p = _path(project_root)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(settings.to_dict(), indent=2), encoding="utf-8")
