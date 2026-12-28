@echo off
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\allow-lan-firewall.ps1"
if errorlevel 1 (
  echo Failed. Please approve the Windows UAC prompt or check Windows Firewall.
  pause
  exit /b 1
)
echo Done. Create a room and ask the other PC on the same LAN to connect.
pause
