"""
api/config.py — runtime configuration for the Forge backend.
Reads from environment variables or a .forge.env file.

Fallback behaviour:
  - If FORGE_BACKEND_ROOT is missing or doesn't contain app/llm/worker.py,
    we fall back to the bundled gemma4_backend/ folder that ships with Forge.
  - FORGE_PROJECT_ROOT may be empty at startup; the UI will pass a project
    root via the WebSocket query param on connect.
"""
from __future__ import annotations
import os
from dataclasses import dataclass, field
from pathlib import Path
from dotenv import load_dotenv

# Look for .forge.env next to this file (works regardless of cwd)
_HERE = Path(__file__).resolve().parent.parent
_ENV_CANDIDATES = (
    _HERE / ".forge.env",
    Path.cwd() / ".forge.env",
)
for _env in _ENV_CANDIDATES:
    if _env.exists():
        load_dotenv(_env, override=False)
        break


def _resolve_backend_root() -> str:
    """Return the worker/runtime source directory.

    Forge's bundled gemma4_backend/ implements the streaming NDJSON worker
    protocol that our agent loop depends on. The user's external Gemma4
    backend predates that protocol, so we PREFER the bundled copy even when
    FORGE_BACKEND_ROOT is set. The user's backend is still used for the
    Python interpreter (FORGE_PYTHON_EXE) which has llama-cpp-python
    installed — we just don't use its worker.py source any more.
    """
    bundled = _HERE / "gemma4_backend"
    if (bundled / "app" / "llm" / "worker.py").exists():
        return str(bundled)

    user_path = os.environ.get("FORGE_BACKEND_ROOT", "")
    if user_path:
        worker = Path(user_path) / "app" / "llm" / "worker.py"
        if worker.exists():
            return user_path
    return user_path


@dataclass
class ForgeConfig:
    model_path:   str = field(default_factory=lambda: os.environ.get("FORGE_MODEL_PATH", ""))
    python_exe:   str = field(default_factory=lambda: os.environ.get("FORGE_PYTHON_EXE", "python"))
    backend_root: str = field(default_factory=_resolve_backend_root)
    project_root: str = field(default_factory=lambda: os.environ.get("FORGE_PROJECT_ROOT", ""))
    n_ctx:        int = field(default_factory=lambda: int(os.environ.get("FORGE_N_CTX", "65536")))
    host:         str = field(default_factory=lambda: os.environ.get("FORGE_HOST", "127.0.0.1"))
    port:         int = field(default_factory=lambda: int(os.environ.get("FORGE_PORT", "8790")))


_cfg: ForgeConfig | None = None


def get_config() -> ForgeConfig:
    global _cfg
    if _cfg is None:
        _cfg = ForgeConfig()
    return _cfg
