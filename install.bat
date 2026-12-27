@echo off
setlocal EnableDelayedExpansion
cd /d "%~dp0"
title Local Bot Studio - Install

set "NO_PAUSE=0"
if /I "%~1"=="--no-pause" set "NO_PAUSE=1"

echo.
echo  Local Bot Studio by Launch Tavern - Install
echo  ------------------------------------------
echo.

set "PY="
set "PY_ARGS="

rem Prefer the Windows py launcher if it points to Python 3.10+
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
if not errorlevel 1 (
  set "PY=py"
  set "PY_ARGS=-3"
)

rem Otherwise scan PATH for a real python.exe (skip WindowsApps Store stubs)
if not defined PY (
  for /f "delims=" %%I in ('where python 2^>nul') do (
    if not defined PY (
      echo "%%I" | find /I "WindowsApps" >nul
      if errorlevel 1 (
        "%%I" -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
        if not errorlevel 1 set "PY=%%I"
      )
    )
  )
)

if not defined PY (
  echo  Python 3.10 or newer was not found.
  echo  Please install Python 3.10 or newer from https://www.python.org/downloads/
  echo  and tick "Add python.exe to PATH" during setup. Then run install.bat again.
  echo.
  if "%NO_PAUSE%"=="0" pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo  Creating the .venv folder...
  if defined PY_ARGS (
    "%PY%" %PY_ARGS% -m venv ".venv"
  ) else (
    "%PY%" -m venv ".venv"
  )
  if errorlevel 1 (
    echo  Could not create .venv.
    if "%NO_PAUSE%"=="0" pause
    exit /b 1
  )
)

echo  Installing requirements...
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul 2>nul
".venv\Scripts\python.exe" -m pip install -r "requirements.txt"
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

if "%NO_PAUSE%"=="0" (
  echo.
  echo  Done! Double-click start.bat to open Local Bot Studio.
  echo.
  pause
)
exit /b 0
