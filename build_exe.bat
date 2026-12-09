@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo Dang dong goi SocialMediaStudio.exe ...
".venv\Scripts\python.exe" -m PyInstaller ^
  --noconfirm ^
  --clean ^
  --onefile ^
  --noconsole ^
  --name "SocialMediaStudio" ^
  --icon "assets\app.ico" ^
  --add-data "static;static" ^
  --collect-data webview ^
  --collect-data clr_loader ^
  --collect-data pythonnet ^
  --collect-data certifi ^
  --collect-submodules uvicorn ^
  --hidden-import yt_dlp ^
  --hidden-import segno ^
  --hidden-import socks ^
  --hidden-import clr ^
  --exclude-module PySide6 ^
  --exclude-module shiboken6 ^
  --exclude-module playwright ^
  --exclude-module frida ^
  --exclude-module sympy ^
  --exclude-module sqlalchemy ^
  --exclude-module pytest ^
  --exclude-module tkinter ^
  --exclude-module reportlab ^
  --exclude-module openpyxl ^
  --exclude-module docx ^
  desktop_app.py

echo.
if exist "dist\SocialMediaStudio.exe" (
    copy /Y "dist\SocialMediaStudio.exe" "SocialMediaStudio.exe" >nul
    echo Thanh cong! File EXE nam tai: SocialMediaStudio.exe
) else (
    echo Dong goi that bai!
)
pause
