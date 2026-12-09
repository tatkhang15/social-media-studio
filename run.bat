@echo off
chcp 65001 >nul
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo Dang tao moi truong Python...
    python -m venv --system-site-packages .venv
    ".venv\Scripts\pip.exe" install -r requirements.txt
)

echo Dang khoi dong YouTube Downloader tai http://127.0.0.1:8000 ...
start "" http://127.0.0.1:8000
".venv\Scripts\python.exe" app.py
pause
