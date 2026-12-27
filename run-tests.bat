@echo off
cd /d "%~dp0"
set "PY=%~dp0runtime\python\python.exe"
if not exist "%PY%" (
  echo Missing runtime\python\python.exe
  pause
  exit /b 1
)
"%PY%" -m unittest discover -s tests -q
pause
