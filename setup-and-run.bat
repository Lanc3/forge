@echo off
REM ============================================================
REM  Expansion Agentic Harness - Setup and run (Windows)
REM  Double-click this to install dependencies (first time)
REM  and launch the backend + Electron UI.
REM ============================================================

cd /d "%~dp0"

echo.
echo ================================================
echo   Expansion Agentic Harness — setup and run
echo ================================================
echo.

REM ------------------------------------------------------------
REM  1. Verify .forge.env exists
REM ------------------------------------------------------------
if not exist ".forge.env" (
    echo [ERROR] .forge.env not found. It should ship with this folder.
    pause
    exit /b 1
)

REM ------------------------------------------------------------
REM  2. Read paths from .forge.env
REM     Using a simple for loop WITHOUT delayedexpansion to avoid
REM     any issues with "!" characters in paths.
REM ------------------------------------------------------------
for /f "usebackq tokens=1,* delims==" %%A in (".forge.env") do (
    if "%%A"=="FORGE_PYTHON_EXE" set "FORGE_PYTHON_EXE=%%B"
    if "%%A"=="FORGE_MODEL_PATH" set "FORGE_MODEL_PATH=%%B"
    if "%%A"=="FORGE_BACKEND_ROOT" set "FORGE_BACKEND_ROOT=%%B"
)

echo Python interpreter: %FORGE_PYTHON_EXE%
echo Model path:         %FORGE_MODEL_PATH%
echo Gemma4 backend:     %FORGE_BACKEND_ROOT%
echo.

REM ------------------------------------------------------------
REM  3. Sanity-check the Python interpreter
REM ------------------------------------------------------------
if not exist "%FORGE_PYTHON_EXE%" goto python_missing
goto python_ok

:python_missing
echo [ERROR] Python interpreter not found at:
echo         %FORGE_PYTHON_EXE%
echo.
echo Edit .forge.env and fix FORGE_PYTHON_EXE to point at a Python
echo that has llama-cpp-python installed. Usually this is the
echo .venv\Scripts\python.exe from your Gemma4 example.
pause
exit /b 1

:python_ok

REM ------------------------------------------------------------
REM  4. Warn if model is missing (non-fatal)
REM ------------------------------------------------------------
if not exist "%FORGE_MODEL_PATH%" goto model_missing
goto model_ok

:model_missing
echo [WARNING] Model file not found at:
echo           %FORGE_MODEL_PATH%
echo.
echo Continuing anyway in case you're just testing the UI.
echo Edit .forge.env to fix FORGE_MODEL_PATH before asking the agent anything.
echo.
timeout /t 3 /nobreak >nul

:model_ok

REM ------------------------------------------------------------
REM  5. Warn if Gemma4 backend is missing (non-fatal - fallback exists)
REM ------------------------------------------------------------
if not exist "%FORGE_BACKEND_ROOT%\app\llm\worker.py" goto backend_missing
goto backend_ok

:backend_missing
echo [WARNING] Gemma4 backend worker not found at:
echo           %FORGE_BACKEND_ROOT%\app\llm\worker.py
echo.
echo Falling back to the bundled copy in gemma4_backend\.
set "FORGE_BACKEND_ROOT=%cd%\gemma4_backend"
echo Now using: %FORGE_BACKEND_ROOT%
echo.

:backend_ok

REM ------------------------------------------------------------
REM  6. Install Python dependencies
REM ------------------------------------------------------------
echo [1/3] Installing Python dependencies...
"%FORGE_PYTHON_EXE%" -m pip install --quiet --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto pip_failed
echo       done.
echo.
goto pip_ok

:pip_failed
echo [ERROR] pip install failed. See output above.
pause
exit /b 1

:pip_ok

REM ------------------------------------------------------------
REM  7. Install Node dependencies if needed
REM ------------------------------------------------------------
if exist "electron\node_modules" goto npm_skip

echo [2/3] Installing Node dependencies (first run only, takes a minute)...
pushd electron
call npm install --silent
if errorlevel 1 goto npm_failed
popd
echo       done.
echo.
goto npm_ok

:npm_failed
popd
echo [ERROR] npm install failed. Is Node.js installed?
pause
exit /b 1

:npm_skip
echo [2/3] Node dependencies already installed, skipping.
echo.

:npm_ok

REM ------------------------------------------------------------
REM  8. Launch backend and UI in separate windows
REM ------------------------------------------------------------
echo [3/3] Starting Expansion Agentic Harness...
echo.
echo   Backend: http://127.0.0.1:8790
echo   UI will open in a separate Electron window.
echo.

REM Start the backend in a new titled window (helper avoids broken quoting when
REM FORGE_PYTHON_EXE contains spaces — see start-backend-window.cmd).
start "eah-backend" cmd /k ""%~dp0start-backend-window.cmd""

REM Give backend a moment to bind the port
timeout /t 4 /nobreak >nul

REM Start the UI in a new titled window
start "eah-ui" cmd /k ""%~dp0start-ui-window.cmd""

echo.
echo Both processes launched. You can close this window now.
timeout /t 5 /nobreak >nul
