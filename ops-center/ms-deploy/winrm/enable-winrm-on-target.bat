@echo off
chcp 65001 >nul
echo ============================================
echo  在目标机器（如 172.16.20.248）上执行本脚本
echo  需要管理员权限（右键 -> 以管理员身份运行）
echo ============================================
echo.

echo [1/4] 启动 WinRM 服务...
net start winrm 2>nul
sc config winrm start= auto >nul

echo [2/4] 启用 PowerShell 远程管理...
powershell -NoProfile -Command "Enable-PSRemoting -Force -SkipNetworkProfileCheck"

echo [3/4] 放行 WinRM 防火墙（HTTP 5985）...
netsh advfirewall firewall add rule name="WinRM-HTTP-In-TCP" dir=in action=allow protocol=TCP localport=5985 profile=any >nul 2>&1

echo [4/4] 允许来自任意主机的远程管理（工作组环境需要 TrustedHosts）...
powershell -NoProfile -Command "Set-Item WSMan:\localhost\Service\AllowUnencrypted -Value $true -Force; Set-Item WSMan:\localhost\Service\Auth\Basic -Value $true -Force"

echo.
echo WinRM 已开启（HTTP 5985）。
echo 注意：工作组环境下，值班台所在机器还需把本机 IP 加入它的 TrustedHosts，
echo       参见目标机同目录下的 add-trustedhost.bat。
echo.
pause
