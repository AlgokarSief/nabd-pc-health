@echo off
setlocal
cd /d "%~dp0"
title Nabd PC Health

set "PY="
where py >nul 2>nul && set "PY=py"
if not defined PY (where python >nul 2>nul && set "PY=python")
if not defined PY (
  echo.
  echo   Python is not installed on this PC.
  echo   Download it from https://www.python.org/downloads/
  echo   During setup, tick "Add python.exe to PATH", then run this file again.
  echo.
  pause
  exit /b 1
)

%PY% -c "import psutil, PySide6" >nul 2>nul
if errorlevel 1 (
  echo.
  echo   First run only: installing what the app needs ^(~260 MB, one time^).
  echo   This can take a few minutes.
  echo.
  %PY% -m pip install --upgrade pip >nul 2>nul
  %PY% -m pip install -r requirements.txt
  if errorlevel 1 (
    echo.
    echo   Install failed. Check the internet connection and run this file again.
    echo.
    pause
    exit /b 1
  )
)

set "PYW=pythonw"
if /i "%PY%"=="py" set "PYW=pyw"
where %PYW% >nul 2>nul
if not errorlevel 1 (
  start "" %PYW% nabd.py
  exit /b 0
)
%PY% nabd.py
if errorlevel 1 pause
