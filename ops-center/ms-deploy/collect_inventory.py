# 真实运维数据采集器（Windows）
# 采集本机真实信息写入 ops_center 库的 assets / alerts / backups 表，
# 替换原先内置的合成演示数据（srv-app-01 / 244.7h / cert-portal 等）。
#
# 采集内容（全部来自真实系统查询，非合成）：
#   assets  : 本机服务器资产 + 自动启动服务（真实 Win32_Service）
#   alerts  : 已设为自动启动但当前已停止的关键服务（真实告警信号）
#   backups : 备份相关服务状态 + 系统还原点 / VSS 卷影副本（真实备份证据）
#
# 证书：真实读取 Cert:\CurrentUser\My 与 Cert:\LocalMachine\My 的到期时间，
#       写入 assets（type=certificate），临近到期会由值班台规则引擎自动生成发现项。
#
# 用法：
#   C:\Python313\python.exe collect_inventory.py            # 采集本机并入库（清空三表后重写）
#   C:\Python313\python.exe collect_inventory.py --dry-run  # 只打印，不入库
#
# 凭据经环境变量 OPS_DB_WRITE_DSN / OPS_DB_DSN 传入（自动加载同目录 .env）。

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


def _load_dotenv() -> None:
    env_file = BASE / ".env"
    if not env_file.exists():
        return
    try:
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key, value = key.strip(), value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value
    except Exception:
        pass


_load_dotenv()


def _db_dsn() -> str:
    return (os.environ.get("OPS_DB_WRITE_DSN", "").strip()
            or os.environ.get("OPS_DB_DSN", "").strip())


# 采集服务清单时忽略的噪声服务（更新器/一次性任务，避免告警刷屏）。
_NOISE_SERVICE_PAT = (
    "update|updater|edge|comet|ego|google|onedrive|teams|widget|"
    "debugregsvc|xdetag|wpcmon|NvContainer|MSI|Armoury|LightingService"
)


# ---- PowerShell 采集脚本 -----------------------------------------------------
# 输出单个 JSON 对象：{os, host, boot, services[], stopped_auto[], certs[],
#                       backup_services[], vss_count, restore_points[]}
_PS_INVENTORY = r"""
$ErrorActionPreference = 'SilentlyContinue'
$os = Get-CimInstance Win32_OperatingSystem
$cs = Get-CimInstance Win32_ComputerSystem
$out = [ordered]@{}
$out.os       = $os.Caption
$out.host     = $env:COMPUTERNAME
$out.boot     = ($os.LastBootUpTime)
$out.logical  = @($os.LogicalProcessors)
$out.memoryGB = [math]::Round($os.TotalVisibleMemorySize/1MB,1)

# 自动启动服务（真实服务清单 -> assets: type=service）
$out.services = Get-CimInstance Win32_Service -Filter "StartMode='Auto' AND State='Running'" |
  Select-Object Name,DisplayName,State,StartMode

# 自动启动但已停止的服务（真实告警信号 -> alerts）
$noise = '%(noise)s'
$out.stopped_auto = Get-CimInstance Win32_Service -Filter "StartMode='Auto' AND State='Stopped'" |
  Where-Object { $_.Name -notmatch $noise } |
  Select-Object Name,DisplayName,State,StartMode,Description

# 证书（真实到期时间 -> assets: type=certificate）
$certs = @()
foreach ($store in @('Cert:\CurrentUser\My','Cert:\LocalMachine\My')) {
  foreach ($c in (Get-ChildItem $store)) {
    if ($c.NotAfter) {
      $certs += [pscustomobject]@{
        subject   = $c.Subject
        issuer    = $c.Issuer
        notafter  = $c.NotAfter
        store     = $store
        thumbprint= $c.Thumbprint
      }
    }
  }
}
$out.certs = $certs

# 备份相关服务（真实状态 -> backups / findings）
$out.backup_services = Get-CimInstance Win32_Service |
  Where-Object { $_.Name -match 'wbengine|VSS|SQLWriter|backup|srservice|ShadowCopy' } |
  Select-Object Name,DisplayName,State,StartMode

# VSS 卷影副本数量（真实备份证据）
$out.vss_count = @(Get-CimInstance Win32_ShadowCopy).Count

# 系统还原点（真实备份证据）
$out.restore_points = Get-ComputerRestorePoint |
  Select-Object SequenceNumber,Description,CreationTime

$out | ConvertTo-Json -Depth 6 -Compress
""" % {"noise": _NOISE_SERVICE_PAT}


def _run_ps(script: str) -> str:
    """调用 Windows PowerShell 执行采集脚本，返回 stdout。"""
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, encoding="utf-8", timeout=180,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(f"PowerShell 采集失败：{exc}") from exc
    if proc.returncode != 0:
        raise RuntimeError(f"PowerShell 退出码 {proc.returncode}：{proc.stderr[:400]}")
    return proc.stdout


def _collect() -> dict:
    raw = _run_ps(_PS_INVENTORY)
    text = raw.strip()
    # PowerShell 5.1 可能在 JSON 前后混入 BOM/空行，定位首个 { 起
    start = text.find("{")
    if start < 0:
        raise RuntimeError("采集输出不是 JSON")
    return json.loads(text[start:])


# ---- 真实数据 -> 三张表 -------------------------------------------------------

def _now() -> datetime:
    return datetime.now(CST)


def _parse_ps_time(value) -> str | None:
    """把 PowerShell/JSON 的时间转成 ISO 字符串。
    支持 /Date(epoch_ms)/ 与普通 ISO 字符串；无法解析返回 None。"""
    import re
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000, tz=CST).isoformat()
    text = str(value).strip()
    if not text:
        return None
    m = re.search(r"/Date\((-?\d+)\)/", text)
    if m:
        return datetime.fromtimestamp(int(m.group(1)) / 1000, tz=CST).isoformat()
    # 已是 ISO
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=CST)
        return dt.astimezone(CST).isoformat()
    except ValueError:
        return None


def _svc_ref(name: str) -> str:
    return f"svc-{name.lower()}"


def build_assets(inv: dict) -> list[dict]:
    """真实资产：本机服务器 + 自动启动服务 + 证书。"""
    now = _now()
    host = str(inv.get("host") or "localhost")
    rows: list[dict] = []
    # 1) 本机服务器资产
    rows.append({
        "id": f"srv-{host.lower()}",
        "name": f"{host}（本机 {inv.get('os', '')}）",
        "type": "server",
        "ip": "127.0.0.1",
        "host": host,
        "port": None,
        "owner": "信息中心",
        "vendor": str(inv.get("os", "")).split()[0] if inv.get("os") else "",
        "env": "本机",
        "criticality": "high",
        "expires": None,
        "last_change": _parse_ps_time(inv.get("boot")),
    })
    # 2) 自动启动服务（真实）
    for s in inv.get("services", []) or []:
        name = str(s.get("Name") or "").strip()
        if not name:
            continue
        rows.append({
            "id": _svc_ref(name),
            "name": str(s.get("DisplayName") or name),
            "type": "service",
            "ip": "127.0.0.1",
            "host": host,
            "port": None,
            "owner": "信息中心",
            "vendor": "",
            "env": "本机",
            "criticality": "normal",
            "expires": None,
            "last_change": None,
        })
    # 3) 证书（真实到期时间）
    for i, c in enumerate(inv.get("certs", []) or [], 1):
        notafter = c.get("notafter")
        store = str(c.get("store") or "")
        subject = str(c.get("subject") or "").strip()
        thumb = str(c.get("thumbprint") or "").strip()[:12]
        rows.append({
            "id": f"cert-{thumb or i}",
            "name": subject or f"证书 {thumb}",
            "type": "certificate",
            "ip": "",
            "host": host,
            "port": None,
            "owner": "信息中心",
            "vendor": store,
            "env": "本机",
            "criticality": "high",
            "expires": _parse_ps_time(notafter),
            "last_change": None,
        })
    return rows


def build_alerts(inv: dict) -> list[dict]:
    """真实告警：自动启动但当前已停止的关键服务。"""
    now = _now()
    host = str(inv.get("host") or "localhost")
    alerts: list[dict] = []
    for s in inv.get("stopped_auto", []) or []:
        name = str(s.get("Name") or "").strip()
        if not name:
            continue
        alerts.append({
            "id": f"a-svc-{name.lower()}",
            "time": now.isoformat(),
            "host": host,
            "service": name,
            "severity": "warning",
            "title": f"自动启动服务已停止：{s.get('DisplayName') or name}",
            "message": f"服务 {name}（{s.get('DisplayName') or name}）启动类型为自动，"
                       f"但当前状态为 Stopped。请核查是否应保持运行。",
        })
    return alerts


def build_backups(inv: dict) -> list[dict]:
    """真实备份：备份相关服务状态 + VSS/还原点证据。"""
    host = str(inv.get("host") or "localhost")
    vss = int(inv.get("vss_count") or 0)
    rpts = inv.get("restore_points", []) or []
    rows: list[dict] = []
    now = _now()

    # Windows 备份引擎 wbengine 的真实运行状态
    wb = next((s for s in inv.get("backup_services", []) or []
               if str(s.get("Name", "")).lower() == "wbengine"), None)
    wb_state = str(wb.get("State")) if wb else "未安装"
    last_success = None
    # 系统还原点作为最近一次可验证备份的时间证据
    if rpts:
        times = [_parse_ps_time(r.get("CreationTime")) for r in rpts]
        times = [t for t in times if t]
        if times:
            last_success = max(times)
    schedule = "按需/系统托管"

    rows.append({
        "id": "backup-windows",
        "name": f"{host} Windows 备份/还原（wbengine={wb_state}, VSS卷影={vss}）",
        "type": "backup",
        "host": host,
        "path": "",
        "schedule": schedule,
        "last_success": last_success,
        "target": "本机还原点/VSS",
        "env": "本机",
        "owner": "信息中心",
        "criticality": "high",
    })
    return rows


# ---- 入库 --------------------------------------------------------------------

_WRITE_TABLES = ("assets", "alerts", "backups")


def _db_connect():
    try:
        import psycopg2  # type: ignore
        return psycopg2.connect(_db_dsn())
    except ImportError:
        try:
            import psycopg  # type: ignore
            return psycopg.connect(_db_dsn())
        except ImportError:
            return None



def write_db(assets: list[dict], alerts: list[dict], backups: list[dict]) -> tuple[bool, str]:
    """清空三表后写入真实采集数据（TRUNCATE + INSERT，单事务）。"""
    conn = _db_connect()
    if conn is None:
        return False, "数据库未配置或驱动缺失（psycopg2 未安装）"
    try:
        with conn.cursor() as cur:
            for table in _WRITE_TABLES:
                cur.execute(f"TRUNCATE {table}")  # noqa: S608 内部常量
            for a in assets:
                cur.execute(
                    "INSERT INTO assets (id,name,type,ip,host,port,owner,vendor,env,"
                    "criticality,expires,last_change) "
                    "VALUES (%(id)s,%(name)s,%(type)s,%(ip)s,%(host)s,%(port)s,%(owner)s,"
                    "%(vendor)s,%(env)s,%(criticality)s,%(expires)s,%(last_change)s)", a)
            for al in alerts:
                cur.execute(
                    "INSERT INTO alerts (id,time,host,service,severity,title,message) "
                    "VALUES (%(id)s,%(time)s,%(host)s,%(service)s,%(severity)s,"
                    "%(title)s,%(message)s)", al)
            for b in backups:
                cur.execute(
                    "INSERT INTO backups (id,name,type,host,path,schedule,last_success,"
                    "target,env,owner,criticality) "
                    "VALUES (%(id)s,%(name)s,%(type)s,%(host)s,%(path)s,%(schedule)s,"
                    "%(last_success)s,%(target)s,%(env)s,%(owner)s,%(criticality)s)", b)
        conn.commit()
        return True, f"ok：assets={len(assets)}, alerts={len(alerts)}, backups={len(backups)}"
    except Exception as exc:  # noqa: BLE001
        try:
            conn.rollback()
        except Exception:
            pass
        return False, f"入库失败：{exc}"
    finally:
        try:
            conn.close()
        except Exception:
            pass


def main() -> int:
    parser = argparse.ArgumentParser(description="采集真实 Windows 运维数据入库")
    parser.add_argument("--dry-run", action="store_true", help="只打印采集结果，不入库")
    parser.add_argument("--quiet", action="store_true", help="精简输出")
    args = parser.parse_args()

    try:
        inv = _collect()
    except Exception as exc:  # noqa: BLE001
        print(f"[错误] {exc}", file=sys.stderr)
        return 1

    assets = build_assets(inv)
    alerts = build_alerts(inv)
    backups = build_backups(inv)

    if not args.quiet:
        print(f"主机：{inv.get('host')}　OS：{inv.get('os')}")
        print(f"  资产 {len(assets)} 项（服务器1 + 服务"
              f"{sum(1 for a in assets if a['type']=='service')}"
              f" + 证书{sum(1 for a in assets if a['type']=='certificate')}）")
        print(f"  告警 {len(alerts)} 条（已停止的自动启动服务）")
        print(f"  备份 {len(backups)} 项（VSS卷影={inv.get('vss_count')}, "
              f"还原点={len(inv.get('restore_points') or [])}）")

    if args.dry_run:
        print("[dry-run] 未写入数据库。")
        return 0

    ok, msg = write_db(assets, alerts, backups)
    print(("入库成功：" if ok else "入库失败：") + msg)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
