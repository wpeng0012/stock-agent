@echo off
cd /d "%~dp0"
if exist ".venv313\Scripts\python.exe" (
    set "PROJECT_PYTHON=.venv313\Scripts\python.exe"
) else if exist ".venv\Scripts\python.exe" (
    set "PROJECT_PYTHON=.venv\Scripts\python.exe"
) else (
    echo Project Python not found
    exit /b 1
)
"%PROJECT_PYTHON%" -m uvicorn api.api_main:app --host 127.0.0.1 --port 8000 %*
