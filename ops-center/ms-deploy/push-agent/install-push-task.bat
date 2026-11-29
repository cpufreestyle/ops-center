@echo off
rem Install per-minute metrics push task (ASCII-only shell; run as Administrator)
rem Logic lives in install-push-task.ps1
setlocal
cd /d "%~dp0"
where pwsh >nul 2>nul
if %errorlevel%==0 (
  pwsh -NoProfile -ExecutionPolicy Bypass -File "%~dp0install-push-task.ps1"
) else (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install-push-task.ps1"
)
endlocal
