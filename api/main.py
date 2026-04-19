"""
Forge — agentic coding harness backend.
FastAPI app: WebSocket stream + REST endpoints for session management.
"""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from api.ws_router          import router as ws_router
from api.session_router     import router as session_router
from api.permission_router  import router as permission_router
from api.patch_router       import router as patch_router
from api.files_router       import router as files_router
from api.rules_router       import router as rules_router
from api.skills_router      import router as skills_router
from api.agents_router      import router as agents_router
from api.hooks_router       import router as hooks_router
from api.mcp_router         import router as mcp_router
from api.settings_router    import router as settings_router
from api.checkpoints_router import router as checkpoints_router
from api.bash_router       import router as bash_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    from api.session_store import SessionStore
    from api.config import get_config
    from agent.llm_bridge import get_supervisor, shutdown_supervisor
    from pathlib import Path as _Path

    app.state.store = SessionStore()

    # Pre-spawn the llama.cpp worker so the model starts loading while the
    # Electron UI is still booting. By the time the user's first message
    # lands we're usually already past `MODEL_READY`. This is the whole
    # point of the persistent worker vs. per-call-subprocess design.
    cfg = get_config()
    try:
        sup = get_supervisor(
            model_path   = _Path(cfg.model_path)   if cfg.model_path   else _Path("."),
            python_exe   = _Path(cfg.python_exe)   if cfg.python_exe   else _Path("python"),
            backend_root = _Path(cfg.backend_root) if cfg.backend_root else _Path("."),
            n_ctx        = cfg.n_ctx,
            n_gpu_layers = -1,
        )
        # start() is non-blocking; readiness is awaited lazily on the first
        # complete() call or when an explicit listener wants to know.
        sup.start()
        app.state.llm_supervisor = sup
    except Exception as e:
        # Don't take the backend down if the model can't start yet -- the
        # UI will surface the crashed state via the MODEL_CRASHED event.
        print(f"[forge] llm supervisor failed to start: {e}")
        app.state.llm_supervisor = None

    try:
        yield
    finally:
        try:
            shutdown_supervisor(timeout=5.0)
        except Exception:
            pass


app = FastAPI(
    title="Forge — Agentic Harness",
    version="0.2.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(ws_router)
app.include_router(session_router)
app.include_router(permission_router)
app.include_router(patch_router)
app.include_router(files_router)
app.include_router(rules_router)
app.include_router(skills_router)
app.include_router(agents_router)
app.include_router(hooks_router)
app.include_router(mcp_router)
app.include_router(settings_router)
app.include_router(checkpoints_router)
app.include_router(bash_router)


@app.get("/api/health")
def health():
    return {"status": "ok", "version": "0.2.0"}
