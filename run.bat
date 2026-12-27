@echo off
cd /d "%~dp0"
set "PY=%~dp0runtime\python\python.exe"
if not exist "%PY%" (
  echo Missing runtime\python\python.exe
  pause
  exit /b 1
)
"%PY%" "%~dp0main.py"
if errorlevel 1 pause
