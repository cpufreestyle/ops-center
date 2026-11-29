@echo off
rem Ops Center launcher (ASCII-only shell; logic lives in start-opscenter.ps1)
setlocal
cd /d "%~dp0"
where pwsh >nul 2>nul
if %errorlevel%==0 (
  pwsh -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-opscenter.ps1"
) else (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-opscenter.ps1"
)
endlocal
