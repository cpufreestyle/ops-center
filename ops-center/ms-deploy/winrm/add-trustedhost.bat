@echo off
chcp 65001 >nul
echo ============================================
echo  在值班台机器（本机）上执行：把目标机加入信任
echo  需要管理员权限（右键 -> 以管理员身份运行）
echo  用法：add-trustedhost.bat 172.16.20.248
echo ============================================
echo.
if "%1"=="" (
  echo 请传入目标机器 IP，例如：add-trustedhost.bat 172.16.20.248
  pause
  exit /b 1
)
echo 把 %1 加入 TrustedHosts（工作组环境跨机 WinRM 必需）...
powershell -NoProfile -Command "$cur=(Get-Item WSMan:\localhost\Client\TrustedHosts -Force).Value; if($cur){$new=$cur+','+'%1'}else{$new='%1'}; Set-Item WSMan:\localhost\Client\TrustedHosts -Value $new -Force; Write-Output ('TrustedHosts = ' + (Get-Item WSMan:\localhost\Client\TrustedHosts -Force).Value)"
echo.
echo 完成。现在可用 collect_metrics.py 远程采集 %1 了。
pause
