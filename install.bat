@echo off
setlocal
cd /d "%~dp0"
title Local Bot Studio - Install
echo.
echo  Local Bot Studio by Launch Tavern - Install
echo  ------------------------------------------
echo.

set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY (
  where python >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo  Python was not found.
  echo  Please install Python 3.10 or newer from https://www.python.org/downloads/
  echo  and tick "Add python.exe to PATH" during setup. Then run install.bat again.
  echo.
  pause
  exit /b 1
)

%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)"
if errorlevel 1 (
  echo  Your Python is older than 3.10. Please install Python 3.10 or newer
  echo  from https://www.python.org/downloads/ and run install.bat again.
  echo.
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo  Creating the .venv folder...
  %PY% -m venv .venv
  if errorlevel 1 (
    echo  Could not create .venv.
    pause
    exit /b 1
  )
)

echo  Installing requirements...
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul 2>nul
".venv\Scripts\python.exe" -m pip install -r requirements.txt
".venv\Scripts\python.exe" -c "import pypdf" >nul 2>nul
if errorlevel 1 (
  echo  Retrying the PDF reader install...
  ".venv\Scripts\python.exe" -m pip install "pypdf>=4.0.0"
)
".venv\Scripts\python.exe" -c "import pypdf" >nul 2>nul
if errorlevel 1 (
  echo.
  echo  The PDF reader pypdf could not be installed. Local Bot Studio still runs,
  echo  but PDFs may not index until you run: .venv\Scripts\python.exe -m pip install pypdf
)

echo.
echo  Done! Double-click start.bat to open Local Bot Studio.
echo.
pause
exit /b 0
