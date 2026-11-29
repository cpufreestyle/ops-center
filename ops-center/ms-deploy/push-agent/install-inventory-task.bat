@echo off
REM Install OpsCenter real-inventory daily refresh task (thin ASCII launcher)
REM Logic lives in install-inventory-task.ps1 (UTF-8 BOM). Requires admin.
setlocal
where pwsh >nul 2>nul
if %errorlevel%==0 (
  pwsh -NoProfile -ExecutionPolicy Bypass -File "%~dp0install-inventory-task.ps1"
) else (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install-inventory-task.ps1"
)
endlocal
