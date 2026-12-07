@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Create the project environment and install requirements.txt first.
    echo See README.md for setup steps.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -m assetflow web
if errorlevel 1 pause
