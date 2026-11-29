# 安装「每天上午 9 点刷新真实运维台账（服务/证书/备份）」计划任务
# 需要管理员权限；由 install-inventory-task.bat 调用，也可直接运行：
#   pwsh -NoProfile -ExecutionPolicy Bypass -File install-inventory-task.ps1
# 采集结果写入 PostgreSQL 的 assets/alerts/backups 表，值班台首页与 Agent 即时反映真实状态。

$scriptDir = $PSScriptRoot
$taskName  = "OpsCenter-CollectInventory"

# 计划任务执行器：优先 pwsh(7)，回退 powershell(5.1)
$psExe = if (Get-Command pwsh -ErrorAction SilentlyContinue) { "pwsh" } else { "powershell" }

# 定位采集脚本（与本脚本同目录的上一级，即 ms-deploy 根目录）
$collect = Join-Path (Split-Path $scriptDir -Parent) "collect_inventory.py"

# 优先用系统 Python 3.13（已装 psycopg2）
$py = "C:\Python313\python.exe"
if (-not (Test-Path $py)) { $py = "python" }

Write-Host "安装计划任务：$taskName"
Write-Host "执行器　　：$psExe"
Write-Host "采集脚本　：$collect"
Write-Host "Python　　：$py"
Write-Host "频率　　　：每天 09:00"

$action = "`"$py`" `"$collect`" --quiet"
schtasks /Create /F /TN "$taskName" /TR "$action" /SC DAILY /ST 09:00 /RL LIMITED

if ($LASTEXITCODE -eq 0) {
  Write-Host ""
  Write-Host "安装成功。立即执行一次测试："
  & $py $collect
  Write-Host ""
  Write-Host "计划任务已运行。可在值班台「资产/告警/备份」查看真实采集结果。"
  Write-Host "卸载命令：schtasks /Delete /TN $taskName /F"
} else {
  Write-Host ""
  Write-Host "安装失败，请确认以管理员身份运行。"
}
Read-Host "按回车关闭窗口"
