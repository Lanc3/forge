@echo off
REM Launched in a new console by run.bat / setup-and-run.bat.
REM FORGE_PYTHON_EXE must be set (from .forge.env); paths may contain spaces.
cd /d "%~dp0"
if not defined FORGE_PYTHON_EXE (
  echo [ERROR] FORGE_PYTHON_EXE is not set. Configure .forge.env in this folder.
  pause
  exit /b 1
)
"%FORGE_PYTHON_EXE%" -m uvicorn api.main:app --host 127.0.0.1 --port 8790 --reload
