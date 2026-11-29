# 在目标机器（如 248）安装「每分钟推送本机指标」计划任务
# 需要管理员权限；由 install-push-task.bat 调用，也可直接运行：
#   pwsh -NoProfile -ExecutionPolicy Bypass -File install-push-task.ps1
param([string]$Server = "")

if (-not $Server) {
  $Server = Read-Host "值班台地址（直接回车用默认 http://172.16.20.249:8893）"
  if (-not $Server) { $Server = "http://172.16.20.249:8893" }
}

$scriptDir = $PSScriptRoot
$taskName  = "OpsCenter-PushMetrics"
# 计划任务执行器：优先 pwsh(7)，回退 powershell(5.1)
$psExe = if (Get-Command pwsh -ErrorAction SilentlyContinue) { "pwsh" } else { "powershell" }

Write-Host "安装计划任务：$taskName"
Write-Host "推送目标　　：$Server"
Write-Host "执行器　　　：$psExe"
Write-Host "脚本位置　　：$scriptDir\push-metrics.ps1"

$action = "$psExe -NoProfile -ExecutionPolicy Bypass -File `"$scriptDir\push-metrics.ps1`" -Server $Server"
schtasks /Create /F /TN "$taskName" /SC MINUTE /MO 1 /TR "$action"

if ($LASTEXITCODE -eq 0) {
  Write-Host ""
  Write-Host "安装成功。立即执行一次测试："
  & $psExe -NoProfile -ExecutionPolicy Bypass -File "$scriptDir\push-metrics.ps1" -Server $Server
  Write-Host ""
  Write-Host "计划任务已运行。可在值班台「主机监控」页查看本机指标。"
  Write-Host "卸载命令：schtasks /Delete /TN $taskName /F"
} else {
  Write-Host ""
  Write-Host "安装失败，请确认以管理员身份运行。"
}
Read-Host "按回车关闭窗口"
