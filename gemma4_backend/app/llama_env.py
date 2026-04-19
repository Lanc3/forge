from __future__ import annotations

import os
import subprocess
import sys
from functools import lru_cache
from pathlib import Path


def llama_cpp_lib_dir(managed_python: Path) -> Path:
    if os.name == "nt":
        return managed_python.parent.parent / "Lib" / "site-packages" / "llama_cpp" / "lib"
    return managed_python.parent.parent / "lib" / "python3.11" / "site-packages" / "llama_cpp" / "lib"


def _has_cudart(directory: Path) -> bool:
    if os.name == "nt":
        return any(directory.glob("cudart64_*.dll"))
    return (directory / "libcudart.so").exists() or any(directory.glob("libcudart.so.*"))


def _discover_cuda_path() -> str | None:
    for var in ("CUDA_PATH", "CUDAToolkit_ROOT"):
        value = os.environ.get(var)
        if value and Path(value).is_dir():
            if "13.2" in value.replace("\\", "/"):
                continue
            return value

    base = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "NVIDIA GPU Computing Toolkit" / "CUDA"
    if not base.is_dir():
        return None

    preferred: list[Path] = []
    rest: list[Path] = []
    for version_dir in sorted(base.iterdir(), reverse=True):
        if not (version_dir / "bin" / "nvcc.exe").exists():
            continue
        name = version_dir.name.lower()
        if name.startswith("v13.1") or name == "v13.1":
            preferred.append(version_dir)
        elif "13.2" in name:
            rest.append(version_dir)
        else:
            rest.append(version_dir)

    for v in preferred + rest:
        return str(v)
    return None


def candidate_cuda_runtime_dirs() -> list[Path]:
    candidates: list[Path] = []
    cuda_path = _discover_cuda_path()
    if cuda_path:
        p = Path(cuda_path)
        bin_x64 = p / "bin" / "x64"
        if bin_x64.is_dir():
            candidates.append(bin_x64)
        candidates.append(p / "bin")

    local_app_data = Path(os.environ.get("LOCALAPPDATA", ""))
    if local_app_data:
        candidates.append(local_app_data / "Programs" / "Ollama" / "lib" / "ollama" / "cuda_v12")

    return [c for c in candidates if c.exists() and _has_cudart(c)]


def runtime_library_dirs(managed_python: Path) -> list[Path]:
    dirs = [llama_cpp_lib_dir(managed_python), *candidate_cuda_runtime_dirs()]
    return [path for path in dirs if path.exists()]


def build_llama_env(managed_python: Path) -> dict[str, str]:
    env = os.environ.copy()
    if "CUDA_PATH" not in env:
        cuda_path = _discover_cuda_path()
        if cuda_path:
            env["CUDA_PATH"] = cuda_path
    runtime_dirs = [str(path) for path in runtime_library_dirs(managed_python)]
    existing_path = env.get("PATH", "")
    env["PATH"] = os.pathsep.join([*runtime_dirs, existing_path]) if runtime_dirs else existing_path
    return env


def windows_dll_directory_setup_source(managed_python: Path) -> str:
    """Python source to execute before `import llama_cpp` on Windows (CUDA + llama DLL dirs)."""
    if os.name != "nt":
        return ""
    dirs = runtime_library_dirs(managed_python)
    if not dirs:
        return ""
    lines = [
        "import os, sys",
        "if sys.platform == 'win32' and hasattr(os, 'add_dll_directory'):",
    ]
    for d in dirs:
        lines.append(f"    os.add_dll_directory({str(d.resolve())!r})")
    return "\n".join(lines) + "\n"


class LlamaPythonNotFoundError(RuntimeError):
    """No probed interpreter could ``import llama_cpp``."""


def _managed_venv_python(runtime_root: Path) -> Path:
    if os.name == "nt":
        return runtime_root / "venv" / "Scripts" / "python.exe"
    return runtime_root / "venv" / "bin" / "python"


def _backend_venv_python() -> Path | None:
    """``backend/.venv`` next to this package (repo layout: backend/app/…)."""
    backend_dir = Path(__file__).resolve().parents[1]
    if os.name == "nt":
        p = backend_dir / ".venv" / "Scripts" / "python.exe"
    else:
        p = backend_dir / ".venv" / "bin" / "python"
    return p if p.exists() else None


def _llama_subprocess_python_candidates(runtime_root: Path) -> list[Path]:
    """Ordered interpreters that might have llama-cpp-python (deduped)."""
    forced = os.environ.get("SYPHER_LLAMA_PYTHON", "").strip()
    if forced:
        p = Path(forced)
        if p.exists():
            return [p.resolve()]

    out: list[Path] = []
    seen: set[Path] = set()

    def add(path: Path) -> None:
        if not path.exists():
            return
        r = path.resolve()
        if r not in seen:
            seen.add(r)
            out.append(r)

    # Prefer backend/.venv when the API was started with a global Python (e.g. 3.14)
    # that does not have llama-cpp-python while dependencies live in backend/.venv.
    be = _backend_venv_python()
    if be is not None:
        add(be)
    add(Path(sys.executable))
    add(_managed_venv_python(runtime_root))
    py_env = os.environ.get("PYTHON", "").strip()
    if py_env:
        add(Path(py_env))
    return out


@lru_cache(maxsize=32)
def _cached_python_with_llama(runtime_root_s: str, forced_s: str) -> tuple[str, str]:
    """Return (executable string, resolved path string) for first candidate that can import llama_cpp."""
    runtime_root = Path(runtime_root_s)
    candidates = _llama_subprocess_python_candidates(runtime_root)
    if not candidates:
        raise LlamaPythonNotFoundError(
            "No Python candidates found. Create backend/.venv with llama-cpp-python or set "
            "SYPHER_LLAMA_PYTHON to a python.exe that has it."
        )
    tried: list[str] = []
    for cand in candidates:
        tried.append(str(cand.resolve()))
        env = build_llama_env(cand)
        try:
            r = subprocess.run(
                [str(cand), "-c", "import llama_cpp"],
                capture_output=True,
                text=True,
                timeout=90,
                env=env,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if r.returncode == 0:
            return (str(cand), str(cand.resolve()))
    raise LlamaPythonNotFoundError(
        "Could not import llama_cpp in any candidate Python. Tried:\n  "
        + "\n  ".join(tried)
        + "\nInstall llama-cpp-python in backend/.venv (see README) or set SYPHER_LLAMA_PYTHON."
    )


def resolve_python_for_llama_subprocess(runtime_root: Path) -> tuple[str, Path]:
    """Pick an interpreter that can ``import llama_cpp`` (same env as :func:`build_llama_env`).

    Probes ``backend/.venv`` before :func:`sys.executable` so dev setups work when Uvicorn
    is started with a system Python that does not ship llama-cpp-python.
    """
    forced = os.environ.get("SYPHER_LLAMA_PYTHON", "").strip()
    exe_s, path_s = _cached_python_with_llama(str(runtime_root.resolve()), forced)
    return exe_s, Path(path_s)


def clear_llama_python_cache() -> None:
    """Tests or installers may change venv contents; clear before re-probing."""
    _cached_python_with_llama.cache_clear()
