@echo off
setlocal
cd /d "%~dp0"
title Local Bot Studio

if not exist ".venv\Scripts\python.exe" (
  echo  First run: setting up Local Bot Studio...
  call install.bat
)
if not exist ".venv\Scripts\python.exe" (
  echo  Setup did not finish. Please run install.bat and try again.
  pause
  exit /b 1
)

call ".venv\Scripts\activate.bat"
if not defined BOT_STUDIO_PORT set "BOT_STUDIO_PORT=8765"

echo  Starting Local Bot Studio on http://127.0.0.1:%BOT_STUDIO_PORT%
start "" "http://127.0.0.1:%BOT_STUDIO_PORT%"
python server.py

echo.
echo  Local Bot Studio has stopped.
pause
