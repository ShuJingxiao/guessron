@echo off
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\install-tailscale.ps1"
if errorlevel 1 (
  echo Tailscale installation was cancelled or failed.
  pause
  exit /b 1
)
echo Tailscale installed. Sign in from the Tailscale tray icon.
pause
