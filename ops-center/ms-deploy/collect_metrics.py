"""采集局域网 Windows 机器的主机指标（CPU / 内存 / 磁盘 / 运行时长），
写入 ops_center 库的 metrics 表，供运维值班台展示。

本机采集：默认通过 WMI（本机无需 WinRM）。
远程采集：通过 WinRM，目标机器需开启 WinRM 并配置凭据。

用法：
  python collect_metrics.py                # 采集本机
  python collect_metrics.py --host 172.30.192.50 --user admin --pwd xxx
  python collect_metrics.py --hosts targets.json   # 批量，见 targets.json 格式

环境变量：
  OPS_DB_DSN  数据库连接串（默认 postgresql://ops_ro:...@127.0.0.1:5432/ops_center，
              但采集需要写权限，建议用 postgres 或专用写账号）
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

CST = timezone(timedelta(hours=8))
BASE = Path(__file__).resolve().parent

# 本机采集用的 PowerShell 片段（WMI）
_LOCAL_PS = r"""
$cpu = (Get-CimInstance Win32_Processor | Measure-Object -Property LoadPercentage -Average).Average
$os = Get-CimInstance Win32_OperatingSystem
$memTotal = [math]::Round($os.TotalVisibleMemorySize/1MB,2)
$memFree  = [math]::Round($os.FreePhysicalMemory/1MB,2)
$memUsedPct = [math]::Round(($memTotal-$memFree)/$memTotal*100,1)
$disks = Get-CimInstance Win32_LogicalDisk -Filter "DriveType=3" | ForEach-Object {
  $pct = if($_.Size){ [math]::Round(($_.Size-$_.FreeSpace)/$_.Size*100,1) } else { $null }
  [pscustomobject]@{ device=$_.DeviceID; used_pct=$pct; free_gb=[math]::Round($_.FreeSpace/1GB,1) }
}
$uptime = (Get-Date) - $os.LastBootUpTime
[pscustomobject]@{
  computer=$env:COMPUTERNAME
  cpu_pct=$cpu
  mem_used_pct=$memUsedPct
  mem_total_gb=$memTotal
  mem_free_gb=$memFree
  uptime_hours=[math]::Round($uptime.TotalHours,1)
  disks=$disks
} | ConvertTo-Json -Compress
"""

# 远程采集（WinRM），同上但通过 -ComputerName
_REMOTE_PS = _LOCAL_PS  # 结构一致，只是执行目标不同


def _run_local() -> dict | None:
    """本机 WMI 采集。"""
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command", _LOCAL_PS],
            capture_output=True, timeout=40,
        )
        out = (r.stdout or b"").decode("utf-8", "replace").strip()
        if not out:
            return None
        return json.loads(out)
    except Exception as exc:
        print(f"[本机采集失败] {exc}", file=sys.stderr)
        return None


def _run_remote(host: str, user: str, pwd: str) -> dict | None:
    """远程 WinRM 采集。"""
    ps = (
        f"$sec = ConvertTo-SecureString '{pwd}' -AsPlainText -Force; "
        f"$cred = New-Object System.Management.Automation.PSCredential('{user}', $sec); "
        f"$r = Invoke-Command -ComputerName {host} -Credential $cred -ScriptBlock {{ {_REMOTE_PS} }}; "
        f"$r | ConvertTo-Json -Compress"
    )
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True, timeout=60,
        )
        out = (r.stdout or b"").decode("utf-8", "replace").strip()
        if not out:
            err = (r.stderr or b"").decode("gbk", "replace")
            print(f"[{host} 采集失败] {err[:200]}", file=sys.stderr)
            return None
        return json.loads(out)
    except Exception as exc:
        print(f"[{host} 采集异常] {exc}", file=sys.stderr)
        return None


def _db_connect():
    dsn = os.environ.get("OPS_DB_DSN", "").strip()
    if not dsn:
        print("[警告] 未设置 OPS_DB_DSN，跳过入库", file=sys.stderr)
        return None
    try:
        import psycopg2  # type: ignore
        return psycopg2.connect(dsn)
    except ImportError:
        try:
            import psycopg  # type: ignore
            return psycopg.connect(dsn)
        except ImportError:
            print("[错误] 未安装 psycopg，无法入库", file=sys.stderr)
            return None


def collect_local_once() -> bool:
    """采集一次本机指标并入库（复用 ops_center.ingest_metric，自动走写账号）。
    供服务端后台采集线程与命令行共用。"""
    import ops_center as oc
    raw = _run_local()
    if not raw:
        return False
    host = raw.get("computer") or "localhost"
    payload = dict(raw)
    payload["host"] = host
    payload["ip"] = "127.0.0.1"
    ok, _msg = oc.ingest_metric(payload)
    return ok


def _insert_metric(conn, host: str, ip: str, raw: dict) -> bool:
    """把采集结果插入 metrics 表。"""
    disks = raw.get("disks") or []
    if not isinstance(disks, list):
        disks = []
    sql = """
    INSERT INTO metrics
      (host, ip, collected_at, cpu_pct, mem_used_pct,
       mem_total_gb, mem_free_gb, uptime_hours, disks, raw)
    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
    """
    try:
        with conn.cursor() as cur:
            cur.execute(sql, (
                host,
                ip or None,
                datetime.now(CST),
                raw.get("cpu_pct"),
                raw.get("mem_used_pct"),
                raw.get("mem_total_gb"),
                raw.get("mem_free_gb"),
                raw.get("uptime_hours"),
                json.dumps(disks, ensure_ascii=False),
                json.dumps(raw, ensure_ascii=False),
            ))
        conn.commit()
        return True
    except Exception as exc:
        print(f"[入库失败 {host}] {exc}", file=sys.stderr)
        try:
            conn.rollback()
        except Exception:
            pass
        return False


def _load_targets() -> list[dict]:
    """读 targets.json（可选），格式：
    [{"host":"172.30.192.50","user":"admin","pwd":"xxx","ip":"172.30.192.50"}]
    """
    targets_file = BASE / "targets.json"
    if not targets_file.exists():
        return []
    try:
        return json.loads(targets_file.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"[读取 targets.json 失败] {exc}", file=sys.stderr)
        return []


def main() -> int:
    parser = argparse.ArgumentParser(description="采集局域网 Windows 主机指标")
    parser.add_argument("--host", help="远程主机名/IP（不传则采本机）")
    parser.add_argument("--user", help="远程登录账号")
    parser.add_argument("--pwd", help="远程登录密码")
    parser.add_argument("--ip", help="可选，记录 IP（默认用 host）")
    parser.add_argument("--hosts", help="批量目标 JSON 文件路径")
    args = parser.parse_args()

    conn = _db_connect()
    if conn is None:
        return 1

    results = []

    # 本机
    if not args.host and not args.hosts:
        raw = _run_local()
        if raw:
            host = raw.get("computer") or "localhost"
            ip = args.ip or "127.0.0.1"
            ok = _insert_metric(conn, host, ip, raw)
            results.append((host, ok))
            print(f"[本机] {host} ({ip}): CPU={raw.get('cpu_pct')}% MEM={raw.get('mem_used_pct')}% 入库={'OK' if ok else 'FAIL'}")

    # 单台远程
    if args.host:
        if not args.user or not args.pwd:
            print("[错误] 远程采集需要 --user 和 --pwd", file=sys.stderr)
            return 1
        raw = _run_remote(args.host, args.user, args.pwd)
        if raw:
            host = raw.get("computer") or args.host
            ip = args.ip or args.host
            ok = _insert_metric(conn, host, ip, raw)
            results.append((host, ok))
            print(f"[远程] {host} ({ip}): CPU={raw.get('cpu_pct')}% MEM={raw.get('mem_used_pct')}% 入库={'OK' if ok else 'FAIL'}")

    # 批量
    if args.hosts:
        targets = _load_targets() if args.hosts == "targets.json" else json.loads(Path(args.hosts).read_text(encoding="utf-8"))
        for t in targets:
            host = t.get("host")
            user = t.get("user")
            pwd = t.get("pwd")
            ip = t.get("ip") or host
            if not host or not user or not pwd:
                print(f"[跳过] 目标配置不完整: {t}", file=sys.stderr)
                continue
            raw = _run_remote(host, user, pwd)
            if raw:
                name = raw.get("computer") or host
                ok = _insert_metric(conn, name, ip, raw)
                results.append((name, ok))
                print(f"[远程] {name} ({ip}): CPU={raw.get('cpu_pct')}% MEM={raw.get('mem_used_pct')}% 入库={'OK' if ok else 'FAIL'}")

    conn.close()
    ok_count = sum(1 for _, ok in results if ok)
    print(f"\n完成：{ok_count}/{len(results)} 台机器入库成功")
    return 0 if ok_count > 0 else 1


if __name__ == "__main__":
    sys.exit(main())
