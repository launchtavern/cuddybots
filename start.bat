@echo off
setlocal
cd /d "%~dp0"
title Local Bot Studio

if not exist ".venv\Scripts\python.exe" (
  echo  First run: setting up Local Bot Studio...
  call "%~dp0install.bat" --no-pause
)
if not exist ".venv\Scripts\python.exe" (
  echo  Setup did not finish. Please run install.bat and try again.
  pause
  exit /b 1
)

rem Make sure the PDF reader is present in an older .venv created before pypdf was included (short timeout for offline PCs).
".venv\Scripts\python.exe" -c "import pypdf" >nul 2>nul
if errorlevel 1 ".venv\Scripts\python.exe" -m pip install --retries 1 --timeout 3 -r "requirements.txt" >nul 2>nul

if not defined BOT_STUDIO_PORT set "BOT_STUDIO_PORT=8765"

echo  Starting Local Bot Studio on http://127.0.0.1:%BOT_STUDIO_PORT%
rem Only launch the browser helper if the port is not already serving another process.
".venv\Scripts\python.exe" -c "import os,socket,sys; s=socket.socket(); s.settimeout(0.3); r=s.connect_ex(('127.0.0.1',int(os.environ.get('BOT_STUDIO_PORT','8765')))); s.close(); sys.exit(0 if r!=0 else 1)" >nul 2>nul
if not errorlevel 1 (
  start /b "" ".venv\Scripts\python.exe" -c "import os,time,urllib.request,webbrowser; u='http://127.0.0.1:'+os.environ.get('BOT_STUDIO_PORT','8765'); time.sleep(0.4); exec('for _ in range(80):\n try:\n  r=urllib.request.urlopen(u+\'/api/health\',timeout=1)\n  if r.status==200 and b\'"version"\' in r.read(512): webbrowser.open(u); break\n except Exception: time.sleep(0.25)')" >nul 2>nul
)
".venv\Scripts\python.exe" "server.py"

echo.
echo  Local Bot Studio has stopped.
pause
