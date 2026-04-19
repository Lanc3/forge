@echo off
REM Expansion Agentic Harness — start backend and Electron UI on Windows
REM Assumes .forge.env exists and points at a valid Gemma 4 setup.

cd /d "%~dp0"

REM Load FORGE_PYTHON_EXE from .forge.env (paths may contain spaces; do not use nested cmd quotes for this).
for /f "usebackq tokens=1,* delims==" %%A in (".forge.env") do (
    if "%%A"=="FORGE_PYTHON_EXE" set "FORGE_PYTHON_EXE=%%B"
)

if not defined FORGE_PYTHON_EXE (
    echo [ERROR] FORGE_PYTHON_EXE not found in .forge.env
    pause
    exit /b 1
)

echo Starting Expansion Agentic Harness backend on http://127.0.0.1:8790 ...
start "eah-backend" cmd /k ""%~dp0start-backend-window.cmd""

timeout /t 3 /nobreak > nul

echo Starting Expansion Agentic Harness UI ...
cd electron
npm run dev
