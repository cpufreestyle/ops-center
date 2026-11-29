# 推送本机监控指标到运维值班台（无需任何密码/认证）
# 在目标 Windows 机器上运行，把本机 CPU / 内存 / 磁盘 / 运行时长推送到值班台接收接口。
# 用法（优先 PowerShell 7，5.1 也可用）：
#   pwsh -NoProfile -ExecutionPolicy Bypass -File push-metrics.ps1 -Server http://172.16.20.249:8893
# 建议配合计划任务每分钟执行一次（见同目录 install-push-task.bat）。

param(
  [string]$Server = "http://172.16.20.249:8893"
)

$ErrorActionPreference = "Stop"

# ---- 采集本机指标 ----
$os = Get-CimInstance Win32_OperatingSystem
$cpu = (Get-CimInstance Win32_Processor | Measure-Object -Property LoadPercentage -Average).Average
$memTotalGB = [math]::Round($os.TotalVisibleMemorySize / 1MB, 2)
$memFreeGB = [math]::Round($os.FreePhysicalMemory / 1MB, 2)
$memUsedPct = [math]::Round(($memTotalGB - $memFreeGB) / $memTotalGB * 100, 1)
$uptimeH = [math]::Round(((Get-Date) - $os.LastBootUpTime).TotalHours, 1)

$disks = Get-CimInstance Win32_LogicalDisk -Filter "DriveType=3" | ForEach-Object {
  $pct = if ($_.Size) { [math]::Round(($_.Size - $_.FreeSpace) / $_.Size * 100, 1) } else { $null }
  [pscustomobject]@{
    device   = $_.DeviceID
    used_pct = $pct
    free_gb  = [math]::Round($_.FreeSpace / 1GB, 1)
  }
}

$payload = [pscustomobject]@{
  host         = $env:COMPUTERNAME
  ip           = (Get-NetIPAddress -AddressFamily IPv4 |
                  Where-Object { $_.IPAddress -notlike '169.*' -and $_.IPAddress -ne '127.0.0.1' } |
                  Select-Object -First 1).IPAddress
  cpu_pct      = [double]$cpu
  mem_used_pct = [double]$memUsedPct
  mem_total_gb = [double]$memTotalGB
  mem_free_gb  = [double]$memFreeGB
  uptime_hours = [double]$uptimeH
  disks        = $disks
} | ConvertTo-Json -Depth 4 -Compress

# ---- 推送到值班台接收接口 ----
# 注意：Windows PowerShell 5.1 的 Invoke-RestMethod 传字符串 body 时会忽略
# charset 头，按系统本地编码（中文系统为 GBK）发送，导致中文主机名入库乱码。
# 这里显式把 JSON 转成 UTF-8 字节数组再发送，保证任意主机名正确入库。
$bytes = [System.Text.Encoding]::UTF8.GetBytes($payload)
try {
  Invoke-RestMethod -Uri "$Server/api/metrics/push" -Method Post `
    -ContentType "application/json; charset=utf-8" -Body $bytes | Out-Null
  Write-Output "[$(Get-Date -Format 'HH:mm:ss')] pushed OK -> $Server"
} catch {
  Write-Output "[$(Get-Date -Format 'HH:mm:ss')] push FAILED: $($_.Exception.Message)"
}
