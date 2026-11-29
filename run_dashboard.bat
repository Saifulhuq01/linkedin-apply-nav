@echo off
REM ─────────────────────────────────────────────────────────
REM Apply-Nav — Start script (Windows)
REM First run installs everything; later runs start in seconds.
REM ─────────────────────────────────────────────────────────
cd /d "%~dp0"
echo Apply-Nav — LinkedIn Job Application Dashboard
echo ==============================================

where uv >nul 2>nul
if errorlevel 1 (
    echo.
    echo 'uv' is not installed. It sets up Python and all packages for you.
    echo Install it with:  winget install --id=astral-sh.uv -e
    echo Then run run_dashboard.bat again.
    pause
    exit /b 1
)

if not exist config.local.yaml (
    copy config.yaml config.local.yaml >nul
    echo Created config.local.yaml ^(your private settings - never committed^)
)
if not exist data\resumes mkdir data\resumes

set UV_PYTHON_DOWNLOADS=automatic
echo Checking Python packages...
uv sync --quiet || (pause & exit /b 1)

if not exist data\.browser-installed (
    echo Downloading the automation browser ^(one time only^)...
    uv run --quiet python -m patchright install chromium
    type nul > data\.browser-installed
)

start "" http://localhost:8000
echo Starting dashboard at http://localhost:8000  (close this window to stop)
uv run --quiet python job_applier_dashboard.py
pause
