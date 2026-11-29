# 运维值班台 · 全能工作台 (Ops Center) 启动脚本
# 由 StartOpsCenter.bat / 启动运维工作台.bat 调用；也可直接运行：
#   pwsh -NoProfile -ExecutionPolicy Bypass -File start-opscenter.ps1
# - 监听 0.0.0.0:8893，局域网其它机器可推送指标
# - DB 连接配置读取同目录 .env（已在 .gitignore，不入版本库）
param([switch]$NoBrowser)

$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

$port = 8893
$py = "C:\Python313\python.exe"
if (-not (Test-Path -LiteralPath $py)) { $py = "python" }

Write-Host "============================================"
Write-Host "  运维值班台 · 全能工作台 (Ops Center)"
Write-Host "============================================"
Write-Host "Python : $py"
Write-Host "Shell  : PowerShell $($PSVersionTable.PSVersion)"
Write-Host "地址   : http://127.0.0.1:$port  (局域网 0.0.0.0:$port)"
Write-Host "关闭本窗口即可停止值班台。"
Write-Host ""

if (-not $NoBrowser) { Start-Process "http://127.0.0.1:$port/" }

& $py ops_center.py serve --host 0.0.0.0 --port $port

Write-Host ""
Read-Host "服务已退出，按回车关闭窗口"
