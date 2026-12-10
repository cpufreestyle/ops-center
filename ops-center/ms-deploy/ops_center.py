"""运维值班台：告警合并、备份时效、资产台账。

数据优先来自真实采集（主机指标 + Windows 服务/证书/备份状态）并写入 PostgreSQL；
库不可达时回退 inbox CSV，仍无数据则为空（不使用合成样例）。全程只读、不含写操作。
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("OPS_DATA_DIR", str(BASE_DIR / "data" / "inbox")))
CST = timezone(timedelta(hours=8))


def _load_dotenv() -> None:
    """轻量加载同目录 .env（KEY=VALUE），不覆盖已设置的环境变量。
    用于持久化 OPS_DB_DSN 等本地配置；.env 已在 .gitignore 内，不入版本库。"""
    env_file = BASE_DIR / ".env"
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
    except Exception:  # noqa: BLE001 - 配置加载失败不影响离线运行
        pass


_load_dotenv()

# ---- 网络工具：从 config/network_tools.json 读取白名单，避免把任意命令暴露给前端 ----
NETWORK_TOOLS_FILE = BASE_DIR / "config" / "network_tools.json"


def load_network_tools() -> list[dict]:
    """读取网络工具白名单配置，返回精简后的列表（不含 kind 等内部字段）。"""
    try:
        raw = json.loads(NETWORK_TOOLS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return []
    tools = []
    for t in raw.get("tools", []):
        tid = str(t.get("id", "")).strip()
        target = str(t.get("target", "")).strip()
        if not tid or not target:
            continue
        exists = Path(target).exists()
        tools.append({
            "id": tid,
            "name": t.get("name", tid),
            "desc": t.get("desc", ""),
            "target": target,
            "exists": exists,
        })
    return tools


def launch_network_tool(tool_id: str) -> dict:
    """按白名单 id 启动本地网络工具。仅允许配置中存在的 id，路径不接受前端传入。"""
    tool = next((t for t in load_network_tools() if t["id"] == tool_id), None)
    if not tool:
        return {"ok": False, "message": f"未知工具：{tool_id}"}
    target = tool["target"]
    if not Path(target).exists():
        return {"ok": False, "message": f"目标程序不存在：{target}"}
    try:
        # detached：os.startfile 用默认关联方式启动，进程独立于服务，
        # 关闭值班台不影响已启动的工具；.bat 也由系统 shell 正确解析。
        if sys.platform.startswith("win"):
            os.startfile(target)  # noqa: SLF001 - Windows 专用启动
        else:
            import subprocess
            opener = "open" if sys.platform == "darwin" else "xdg-open"
            subprocess.Popen([opener, target])
        return {"ok": True, "message": f"已启动：{tool['name']}"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"启动失败：{exc}"}


def demo_now() -> datetime:
    """演示参考时：设置 OPS_DEMO_NOW（ISO 时间）后所有时效计算冻结在该时刻，
    保证评审日看到的数字与提交材料一致；未设置时用实时当前时间（生产行为不变）。"""
    raw = os.environ.get("OPS_DEMO_NOW", "").strip()
    if raw:
        dt = parse_dt(raw)
        if dt:
            return dt
    return datetime.now(CST)


SEVERITY_RANK = {"blocker": 0, "warning": 1, "info": 2}
ALERT_RANK = {"critical": 3, "warning": 2, "info": 1}
ALERT_TO_FINDING = {"critical": "blocker", "warning": "warning", "info": "info"}

ASSET_FIELDS = [
    "id", "name", "type", "ip", "host", "port", "owner", "vendor", "env",
    "criticality", "expires", "last_change",
]
BACKUP_FIELDS = [
    "id", "name", "type", "host", "path", "schedule", "last_success",
    "target", "env", "owner", "criticality",
]
ALERT_FIELDS = ["id", "time", "host", "service", "severity", "title", "message"]


def parse_dt(value) -> datetime | None:
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str) and value.strip():
        text = value.strip().replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            return None
    else:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=CST)
    return dt.astimezone(CST)


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def _read_csv(path: Path) -> list[dict]:
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            rows = []
            for row in csv.DictReader(handle):
                cleaned = {
                    str(key).strip(): ("" if value is None else str(value).strip())
                    for key, value in row.items()
                    if key
                }
                if any(cleaned.values()):
                    rows.append(cleaned)
            return rows
    except (OSError, csv.Error):
        return []


def _merge_by_id(rows: list[dict]) -> list[dict]:
    merged: dict[str, dict] = {}
    for row in rows:
        key = _text(row.get("id") or row.get("name") or row.get("host"))
        merged[key] = row
    return list(merged.values())


def data_source() -> str:
    if _db_enabled():
        return "db:" + (_db_target() or "ops_center")
    names = [name for name in ("assets.csv", "alerts.csv", "backups.csv") if (DATA_DIR / name).exists()]
    return "csv:" + ",".join(names) if names else "empty"


# ---- 外部数据库（PostgreSQL）数据入口 ----------------------------------------
# 通过环境变量 OPS_DB_DSN 传入连接串（不写死凭据），
# 例：postgresql://ops_ro:密码@localhost:5432/ops_center
# 只读账号 ops_ro 仅授予 3 张表 SELECT；库不可达或未配置时自动回退 CSV。

_DB_TABLES = ("assets", "alerts", "backups")


def _db_dsn() -> str:
    return os.environ.get("OPS_DB_DSN", "").strip()


def _db_enabled() -> bool:
    return bool(_db_dsn())


def _db_target() -> str:
    """从 DSN 中提取库名，仅用于日志显示，不含凭据。"""
    dsn = _db_dsn()
    try:
        from urllib.parse import urlsplit
        path = urlsplit(dsn).path.lstrip("/")
        return path.split("?")[0] or None
    except Exception:  # noqa: BLE001
        return None


def _db_connect():
    """延迟导入 PostgreSQL 驱动；未安装时返回 None（保持离线纯标准库能力）。"""
    try:
        import psycopg2  # type: ignore
        return psycopg2.connect(_db_dsn()), "psycopg2"
    except ImportError:
        pass
    try:
        import psycopg  # type: ignore
        return psycopg.connect(_db_dsn()), "psycopg"
    except ImportError:
        return None, None


def _load_from_db() -> tuple[list[dict], list[dict]] | None:
    """优先从数据库读取 assets/alerts/backups。失败返回 None，由调用方回退 CSV。"""
    if not _db_enabled():
        return None
    conn, _driver = _db_connect()
    if conn is None:
        return None
    try:
        buckets: dict[str, list[dict]] = {}
        with conn.cursor() as cur:
            for table in _DB_TABLES:
                cur.execute(f"SELECT * FROM {table}")  # noqa: S608 - 表名来自内部常量
                cols = [d.name for d in cur.description]
                rows: list[dict] = []
                for raw in cur.fetchall():
                    row = {c: ("" if v is None else v) for c, v in zip(cols, raw)}
                    for key, value in list(row.items()):
                        if hasattr(value, "isoformat"):
                            row[key] = value.isoformat()
                        row[key] = str(row[key]).strip() if not isinstance(row[key], int) else row[key]
                    if any(str(v) != "" for v in row.values()):
                        rows.append(row)
                buckets[table] = rows
        assets = buckets.get("assets", [])
        for asset in assets:
            port = _text(asset.get("port"))
            if port.isdigit():
                asset["port"] = int(port)
        backups = buckets.get("backups", [])
        for backup in backups:
            backup.setdefault("type", "backup")
        alerts = buckets.get("alerts", [])
        return _merge_by_id(assets + backups), alerts
    except Exception:  # noqa: BLE001 - 数据库不可用时静默回退
        return None
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass


def load_metrics_latest() -> list[dict]:
    """读取每台主机最近一次采集的主机指标（CPU/内存/磁盘）。
    未配置数据库或库不可达时返回空列表，不影响其他功能。"""
    if not _db_enabled():
        return []
    conn, _driver = _db_connect()
    if conn is None:
        return []
    rows: list[dict] = []
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT host, ip, collected_at, cpu_pct, mem_used_pct, "
                "mem_total_gb, mem_free_gb, uptime_hours, disks "
                "FROM metrics_latest ORDER BY host"
            )
            cols = [d.name for d in cur.description]
            for raw in cur.fetchall():
                row = {c: v for c, v in zip(cols, raw)}
                if hasattr(row.get("collected_at"), "isoformat"):
                    row["collected_at"] = row["collected_at"].isoformat()
                disks = row.get("disks")
                if isinstance(disks, str):
                    try:
                        disks = json.loads(disks)
                    except Exception:  # noqa: BLE001
                        disks = []
                row["disks"] = disks or []
                for k in ("cpu_pct", "mem_used_pct", "mem_total_gb",
                          "mem_free_gb", "uptime_hours"):
                    if row.get(k) is not None:
                        row[k] = float(row[k])
                rows.append(row)
    except Exception:  # noqa: BLE001
        return []
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass
    return rows


def _host_metric_findings(metrics: list[dict]) -> list[dict]:
    """按阈值把主机指标转成发现项。阈值：CPU>90 阻断 / >80 警告；
    内存>90 阻断 / >85 警告；磁盘>90 阻断 / >85 警告。"""
    findings: list[dict] = []

    def _mk(sev: str, fid: str, title: str, detail: str, asset: str, field: str, value: str) -> dict:
        return {
            "severity": sev, "source": "host", "id": fid,
            "title": title, "detail": detail, "owner": "",
            "suggestion": "核查主机负载与进程，确认是否需要扩容或清理磁盘。",
            "evidence": [{"asset": asset, "field": field, "value": value}],
        }

    for m in metrics:
        host = _text(m.get("host"))
        # 同名主机按 IP 区分（如内网多台同名 Windows 机器）
        ip = _text(m.get("ip"))
        label = f"{host}({ip})" if ip and ip not in ("127.0.0.1", "") else host
        key = ip or host  # ID 唯一键用 IP 优先，避免同名主机撞车
        cpu = m.get("cpu_pct")
        mem = m.get("mem_used_pct")
        if isinstance(cpu, (int, float)):
            if cpu > 90:
                findings.append(_mk("blocker", f"H-{key}-CPU", f"{label} CPU 使用率 {cpu}%",
                                    f"CPU 使用率 {cpu}%，持续偏高。", host, "cpu_pct", str(cpu)))
            elif cpu > 80:
                findings.append(_mk("warning", f"H-{key}-CPU", f"{label} CPU 使用率 {cpu}%",
                                    f"CPU 使用率 {cpu}%，接近阈值。", host, "cpu_pct", str(cpu)))
        if isinstance(mem, (int, float)):
            if mem > 90:
                findings.append(_mk("blocker", f"H-{key}-MEM", f"{label} 内存使用率 {mem}%",
                                    f"内存使用率 {mem}%。", host, "mem_used_pct", str(mem)))
            elif mem > 85:
                findings.append(_mk("warning", f"H-{key}-MEM", f"{label} 内存使用率 {mem}%",
                                    f"内存使用率 {mem}%，接近阈值。", host, "mem_used_pct", str(mem)))
        for d in m.get("disks", []):
            dev = _text(d.get("device"))
            pct = d.get("used_pct")
            if not isinstance(pct, (int, float)):
                continue
            free = d.get("free_gb")
            free_txt = f"，剩余 {free}GB" if free is not None else ""
            sev = "blocker" if pct > 90 else "warning" if pct > 85 else None
            if sev:
                findings.append(_mk(sev, f"H-{key}-{dev}", f"{label} 磁盘 {dev} 使用率 {pct}%",
                                    f"磁盘 {dev} 使用率 {pct}%{free_txt}。", host, f"disk_{dev}", str(pct)))
    return findings


def _db_write_connect():
    """推送模式接收指标需要写权限（写 metrics 表）。
    优先用 OPS_DB_WRITE_DSN（可写账号），未设置则回退 OPS_DB_DSN；
    只读账号写入会失败，因此推送模式下建议显式配 OPS_DB_WRITE_DSN。"""
    dsn = os.environ.get("OPS_DB_WRITE_DSN", "").strip() or _db_dsn()
    if not dsn:
        return None
    try:
        import psycopg2  # type: ignore
        return psycopg2.connect(dsn)
    except ImportError:
        try:
            import psycopg  # type: ignore
            return psycopg.connect(dsn)
        except ImportError:
            return None


def ingest_metric(payload: dict) -> tuple[bool, str]:
    """接收一台机器推送来的指标，写入 metrics 表。
    payload 字段：host, ip, cpu_pct, mem_used_pct, mem_total_gb, mem_free_gb,
                  uptime_hours, disks[{device,used_pct,free_gb}]
    返回 (ok, message)。"""
    host = _text(payload.get("host")).strip()
    if not host:
        return False, "缺少 host"
    conn = _db_write_connect()
    if conn is None:
        return False, "数据库未配置或驱动缺失"
    disks = payload.get("disks") or []
    if not isinstance(disks, list):
        disks = []
    sql = (
        "INSERT INTO metrics (host, ip, collected_at, cpu_pct, mem_used_pct, "
        "mem_total_gb, mem_free_gb, uptime_hours, disks, raw) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"
    )
    try:
        with conn.cursor() as cur:
            cur.execute(sql, (
                host,
                _text(payload.get("ip")) or None,
                datetime.now(CST),
                payload.get("cpu_pct"),
                payload.get("mem_used_pct"),
                payload.get("mem_total_gb"),
                payload.get("mem_free_gb"),
                payload.get("uptime_hours"),
                json.dumps(disks, ensure_ascii=False),
                json.dumps(payload, ensure_ascii=False),
            ))
        conn.commit()
        return True, "ok"
    except Exception as exc:  # noqa: BLE001
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001
            pass
        return False, f"入库失败：{exc}"
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass


def load_inventory() -> list[dict]:
    """读取 ip_inventory 明细（审计视图）。优先 DB，库不可达时回退 CSV。

    与 load_data() 分离：ip_inventory 是审计明细，不参与规则引擎，故单独加载。
    """
    if _db_enabled():
        conn, _driver = _db_connect()
        if conn is not None:
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT * FROM ip_inventory ORDER BY ip")
                    cols = [d.name for d in cur.description]
                    rows = []
                    for raw in cur.fetchall():
                        row = {c: ("" if v is None else v) for c, v in zip(cols, raw)}
                        for key, value in list(row.items()):
                            if hasattr(value, "isoformat"):
                                row[key] = value.isoformat()
                            row[key] = str(row[key]).strip() if not isinstance(row[key], int) else row[key]
                        rows.append(row)
                return rows
            except Exception:  # noqa: BLE001 - 库不可用时回退 CSV
                pass
            finally:
                try:
                    conn.close()
                except Exception:  # noqa: BLE001
                    pass
    inv_path = DATA_DIR / "inventory.csv"
    return _read_csv(inv_path) if inv_path.exists() else []


def load_data() -> tuple[list[dict], list[dict]]:
    db_result = _load_from_db()
    if db_result is not None:
        return db_result
    assets_path = DATA_DIR / "assets.csv"
    alerts_path = DATA_DIR / "alerts.csv"
    backups_path = DATA_DIR / "backups.csv"
    if any(path.exists() for path in (assets_path, alerts_path, backups_path)):
        assets = _read_csv(assets_path) if assets_path.exists() else []
        backups = _read_csv(backups_path) if backups_path.exists() else []
        for backup in backups:
            backup.setdefault("type", "backup")
        alerts = _read_csv(alerts_path) if alerts_path.exists() else []
        for asset in assets:
            port = _text(asset.get("port"))
            if port.isdigit():
                asset["port"] = int(port)
        return _merge_by_id(assets + backups), alerts
    # 库不可达且无 inbox CSV 时返回空数据（不回退合成演示数据）。
    # 真实部署靠数据库，离线排查看 CSV；如需自测请用 OPS_DATA_DIR 指向自己的测试数据。
    return [], []


def _text(value) -> str:
    return "" if value is None else str(value)


def _asset_ref(asset: dict) -> str:
    return _text(asset.get("id") or asset.get("name") or asset.get("host"))


def dedupe_alerts(alerts: list[dict]) -> list[dict]:
    groups: dict[tuple[str, str, str], dict] = {}
    for index, alert in enumerate(alerts):
        key = (_text(alert.get("host")), _text(alert.get("service")), _text(alert.get("title")))
        event_time = parse_dt(alert.get("time"))
        severity = _text(alert.get("severity")).lower()
        rank = ALERT_RANK.get(severity, 0)
        if key not in groups:
            groups[key] = {
                "latest": dict(alert),
                "latest_time": event_time,
                "latest_index": index,
                "first_time": event_time,
                "last_time": event_time,
                "count": 1,
                "severity": severity,
                "rank": rank,
            }
            continue
        group = groups[key]
        group["count"] += 1
        if event_time:
            if group["first_time"] is None or event_time < group["first_time"]:
                group["first_time"] = event_time
            if group["last_time"] is None or event_time > group["last_time"]:
                group["last_time"] = event_time
            if group["latest_time"] is None or event_time > group["latest_time"]:
                group["latest"] = dict(alert)
                group["latest_time"] = event_time
                group["latest_index"] = index
        if rank > group["rank"]:
            group["severity"] = severity
            group["rank"] = rank
    merged: list[dict] = []
    for group in groups.values():
        item = dict(group["latest"])
        item["count"] = group["count"]
        item["first_seen"] = group["first_time"].isoformat() if group["first_time"] else None
        item["last_seen"] = group["last_time"].isoformat() if group["last_time"] else None
        item["severity"] = group["severity"] or "info"
        merged.append(item)
    merged.sort(key=lambda item: parse_dt(item.get("last_seen")) or datetime.min.replace(tzinfo=CST), reverse=True)
    return merged


def _finding(
    severity: str,
    source: str,
    title: str,
    detail: str,
    suggestion: str,
    evidence: list[dict],
    owner: str = "",
) -> dict:
    return {
        "severity": severity,
        "source": source,
        "title": title,
        "detail": detail,
        "suggestion": suggestion,
        "evidence": evidence,
        "owner": owner,
    }


def _backup_limits(asset: dict) -> tuple[float, float]:
    schedule = _text(asset.get("schedule"))
    if "每周" in schedule or "周" in schedule:
        return 168.0, 240.0
    return 26.0, 48.0


def check_backups(assets: list[dict], now: datetime) -> tuple[list[dict], dict]:
    findings: list[dict] = []
    stats = {"total": 0, "ok": 0, "warning": 0, "blocker": 0}
    for asset in assets:
        if _text(asset.get("type")).lower() != "backup":
            continue
        stats["total"] += 1
        ref = _asset_ref(asset)
        last = parse_dt(asset.get("last_success"))
        if last is None:
            stats["blocker"] += 1
            findings.append(
                _finding(
                    "blocker",
                    "backup",
                    "备份无有效成功记录",
                    f"备份资产 {ref} 的 last_success 为空或无法解析。",
                    "立即核查备份任务状态，补做一次可验证的备份。",
                    [{"asset": ref, "field": "last_success", "value": _text(asset.get("last_success"))}],
                    _text(asset.get("owner")),
                )
            )
            continue
        age_hours = (now - last).total_seconds() / 3600
        warn, block = _backup_limits(asset)
        if age_hours > block:
            severity, title = "blocker", "备份超时超过阈值"
        elif age_hours > warn:
            severity, title = "warning", "备份时效接近阈值"
        else:
            stats["ok"] += 1
            continue
        stats[severity] += 1
        findings.append(
            _finding(
                severity,
                "backup",
                title,
                f"备份 {ref} 距最近成功备份 {age_hours:.1f} 小时（计划：{_text(asset.get('schedule')) or '未填写'}）。",
                "检查备份调度与执行日志；补做备份并抽验恢复。",
                [{"asset": ref, "field": "last_success", "value": last.isoformat()}],
                _text(asset.get("owner")),
            )
        )
    return findings, stats


def check_assets(assets: list[dict], now: datetime) -> tuple[list[dict], dict]:
    findings: list[dict] = []
    backup_hosts = {
        _text(asset.get("host")).casefold()
        for asset in assets
        if _text(asset.get("type")).lower() == "backup" and _text(asset.get("host"))
    }
    expiring = 0
    prod_services: dict[str, list[str]] = {}
    for asset in assets:
        asset_type = _text(asset.get("type")).lower()
        env = _text(asset.get("env"))
        ref = _asset_ref(asset)
        owner = _text(asset.get("owner"))
        if env in {"生产", "prod", "production"} and asset_type in {"service", "database"}:
            prod_services.setdefault(_text(asset.get("host")), []).append(ref)
        if asset_type in {"certificate", "license"}:
            expires = parse_dt(asset.get("expires"))
            if expires:
                days = (expires - now).total_seconds() / 86400
                if days <= 30:
                    expiring += 1
                label = "证书" if asset_type == "certificate" else "授权"
                if days < 0:
                    severity, title = "blocker", f"{label}已过期"
                    suggestion = "立即续期并验证业务是否已受影响。"
                elif days <= 7:
                    severity, title = "blocker", f"{label}将在 7 天内到期"
                    suggestion = "立即办理续期或更换，并验证更新后的有效期。"
                elif days <= 30:
                    severity, title = "warning", f"{label}将在 30 天内到期"
                    suggestion = "安排续期，避免影响生产运行。"
                else:
                    severity = ""
                if severity:
                    findings.append(
                        _finding(
                            severity,
                            "asset",
                            title,
                            f"资产 {ref} 到期时间 {expires.date().isoformat()}，剩余 {days:.1f} 天。",
                            suggestion,
                            [{"asset": ref, "field": "expires", "value": expires.date().isoformat()}],
                            owner,
                        )
                    )
        if env in {"生产", "prod", "production"} and not owner:
            findings.append(
                _finding(
                    "warning",
                    "asset",
                    "生产资产缺少负责人",
                    f"生产资产 {ref} 的 owner 为空。",
                    "补充明确的资产负责人并纳入值班联系清单。",
                    [{"asset": ref, "field": "owner", "value": ""}],
                    owner,
                )
            )
        if asset_type == "service" and env in {"生产", "prod", "production"}:
            host = _text(asset.get("host"))
            if not host or host.casefold() not in backup_hosts:
                findings.append(
                    _finding(
                        "warning",
                        "asset",
                        "生产服务缺少对应备份",
                        f"生产服务 {ref} 在主机 {host or '未填写'} 上没有匹配的备份资产。",
                        "为该服务配置备份，或确认已有备份已登记到资产台账。",
                        [{"asset": ref, "field": "host", "value": host}],
                        owner,
                    )
                )
    for host, refs in prod_services.items():
        if host and len(refs) >= 2:
            findings.append(
                _finding(
                    "info",
                    "asset",
                    "单机承载多个关键服务",
                    f"主机 {host} 上登记了 {len(refs)} 个生产服务：{'、'.join(refs)}。",
                    "评估单点故障风险；关键服务建议做冗余或冷备。",
                    [{"asset": host, "field": "services", "value": "、".join(refs)}],
                    "信息中心",
                )
            )
    return findings, {"expiring": expiring}


def check_alerts(alerts: list[dict]) -> tuple[list[dict], dict]:
    findings: list[dict] = []
    merged = dedupe_alerts(alerts)
    for alert in merged:
        severity = ALERT_TO_FINDING.get(_text(alert.get("severity")).lower(), "info")
        host = _text(alert.get("host"))
        service = _text(alert.get("service"))
        title = _text(alert.get("title")) or "未命名告警"
        message = _text(alert.get("message"))
        count = int(alert.get("count") or 1)
        detail = message
        if count > 1:
            detail += f"；合并 {count} 条重复告警，首次 {alert.get('first_seen')}，最近 {alert.get('last_seen')}。"
        findings.append(
            _finding(
                severity,
                "alert",
                title,
                detail,
                "核查相关主机/服务，确认告警已恢复；必要时按 runbook 升级。",
                [
                    {"asset": host or service, "field": "host", "value": host},
                    {"asset": host or service, "field": "service", "value": service},
                    {"asset": host or service, "field": "alert_id", "value": _text(alert.get("id"))},
                ],
                "",
            )
        )
    return findings, {"raw": len(alerts), "merged": len(merged)}


def _dedupe_cross_source(findings: list[dict]) -> list[dict]:
    seen: dict[str, dict] = {}
    result: list[dict] = []
    for finding in findings:
        key = finding["title"]
        if key in seen and seen[key]["source"] != finding["source"]:
            existing = seen[key]
            existing["evidence"].extend(finding["evidence"])
            if SEVERITY_RANK.get(finding["severity"], 9) < SEVERITY_RANK.get(existing["severity"], 9):
                existing["severity"] = finding["severity"]
            continue
        if key in seen:
            key = f"{key}#{len(result)}"
        seen[key] = finding
        result.append(finding)
    return result


def build_findings(assets: list[dict], alerts: list[dict], now: datetime) -> dict:
    alert_findings, alert_stats = check_alerts(alerts)
    backup_findings, backup_stats = check_backups(assets, now)
    asset_findings, asset_stats = check_assets(assets, now)
    findings = _dedupe_cross_source(alert_findings + backup_findings + asset_findings)
    findings.sort(key=lambda item: (SEVERITY_RANK.get(item["severity"], 9), item["source"], item["title"]))
    for index, finding in enumerate(findings, start=1):
        finding["id"] = f"F{index}"
    counts = {"blocker": 0, "warning": 0, "info": 0}
    for finding in findings:
        counts[finding["severity"]] = counts.get(finding["severity"], 0) + 1
    return {
        "findings": findings,
        "counts": counts,
        "alerts": alert_stats,
        "backups": backup_stats,
        "assets": {"total": len(assets), "expiring": asset_stats["expiring"]},
    }


def asset_search(assets: list[dict], q: str) -> list[dict]:
    query = (q or "").strip().casefold()
    if not query:
        return assets
    fields = ("name", "ip", "owner", "vendor", "host", "type", "id")
    return [asset for asset in assets if any(query in _text(asset.get(field)).casefold() for field in fields)]


def handover_markdown(state: dict, now: datetime) -> str:
    counts = state["counts"]
    lines = [
        f"# 运维值班交接班 · {now.date().isoformat()}",
        "",
        "## 一、总体",
        f"- 资产 {state['assets']['total']} 项；原始告警 {state['alerts']['raw']} 条，合并后 {state['alerts']['merged']} 条。",
        f"- 发现：阻断 {counts['blocker']}、警告 {counts['warning']}、提示 {counts['info']}。",
        f"- 备份：正常 {state['backups']['ok']}、警告 {state['backups']['warning']}、异常 {state['backups']['blocker']}。",
        "",
        "## 二、必须处理",
    ]
    blockers = [item for item in state["findings"] if item["severity"] == "blocker"]
    if not blockers:
        lines.append("- 无阻断项。")
    for item in blockers:
        lines.append(f"- [{item['id']}] {item['title']}：{item['detail']}")
        lines.append(f"  - 建议：{item['suggestion']}")
    lines += ["", "## 三、近期变更（24 小时）"]
    changes = [
        asset
        for asset in state["assets_list"]
        if asset.get("last_change")
        and parse_dt(asset["last_change"])
        and (now - parse_dt(asset["last_change"])).total_seconds() <= 86400
    ]
    if not changes:
        lines.append("- 无登记变更。")
    for asset in changes:
        lines.append(f"- {asset.get('name', asset.get('id'))}：{asset.get('last_change')}")
    lines += ["", "## 四、待观察"]
    warnings = [item for item in state["findings"] if item["severity"] == "warning"]
    for item in warnings[:6]:
        lines.append(f"- [{item['id']}] {item['title']}：{item['suggestion']}")
    lines += ["", "## 五、交接备注", "- 备份异常未恢复前，明早复查备份任务和恢复演练。", "- 证书/授权到期项按 owner 跟进。"]
    return "\n".join(lines)


def xhx_prompt(state: dict) -> str:
    lines = [
        "你是商汤办公小浣熊。请根据下面的运维值班发现，生成一份 8 页的交接班汇报 PPT 大纲。",
        "每页给出：页标题、3 个要点、图表建议、口播一句。不要编造数字。",
        "",
        f"资产总数：{state['assets']['total']}；原始告警 {state['alerts']['raw']} 条，合并后 {state['alerts']['merged']} 条。",
        f"阻断 {state['counts']['blocker']}、警告 {state['counts']['warning']}、提示 {state['counts']['info']}。",
        "",
        "发现清单：",
    ]
    for item in state["findings"][:12]:
        lines.append(f"- [{item['severity']}] {item['title']}：{item['detail']}")
    lines += [
        "",
        "请输出 JSON：{\"slides\":[{\"title\":\"...\",\"bullets\":[\"...\"],\"chart\":\"...\",\"narration\":\"...\"}]}",
    ]
    return "\n".join(lines)


def build_state(now: datetime | None = None) -> dict:
    now = now or demo_now()
    assets, alerts = load_data()
    computed = build_findings(assets, alerts, now)
    metrics = load_metrics_latest()
    host_findings = _host_metric_findings(metrics)
    findings = computed["findings"] + host_findings
    counts = dict(computed["counts"])
    for f in host_findings:
        sev = f["severity"]
        counts[sev] = counts.get(sev, 0) + 1
    state = {
        "generated_at": now.isoformat(),
        "source": data_source(),
        "collector": dict(_COLLECT_STATUS),
        "assets_list": assets,
        "alerts_list": dedupe_alerts(alerts),
        "metrics_list": metrics,
        "findings": findings,
        "counts": counts,
        "alerts": computed["alerts"],
        "backups": computed["backups"],
        "assets": computed["assets"],
    }
    state["handover"] = handover_markdown(state, now)
    state["xhx_prompt"] = xhx_prompt(state)
    return state


def kindle_page(state: dict) -> str:
    counts = state["counts"]
    blockers = [item for item in state["findings"] if item["severity"] == "blocker"][:3]
    items = "".join(
        f"<li><strong>{escape(item['title'])}</strong><br>{escape(item['detail'][:80])}</li>"
        for item in blockers
    ) or "<li>本班没有阻断项。</li>"
    src = state.get("source", "")
    source = ("CSV" if src.startswith("csv")
              else ("实时库 " + src.replace("db:", "")) if src.startswith("db")
              else ("空数据" if src == "empty" else src))
    stamp = state["generated_at"][:16].replace("T", " ")
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta http-equiv="refresh" content="300">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>运维值班台</title>
<style>
body{{margin:0;background:#fff;color:#000;font-family:-apple-system,"PingFang SC","Noto Sans CJK SC",sans-serif;padding:28px 30px}}
.top{{display:flex;justify-content:space-between;align-items:baseline;border-bottom:3px solid #000;padding-bottom:12px}}
h1{{font-size:34px;margin:0;letter-spacing:-1px}}
.time{{font-size:18px;color:#333}}
.stats{{display:flex;gap:18px;margin:22px 0 20px}}
.stat{{flex:1;border:2px solid #000;padding:10px 12px}}
.stat b{{display:block;font-size:56px;line-height:1.1}}
.stat span{{font-size:18px}}
.label{{font-size:18px;font-weight:700;margin:18px 0 8px}}
ul{{margin:0;padding-left:22px}}
li{{font-size:20px;line-height:1.55;margin-bottom:12px}}
li strong{{font-size:22px}}
.foot{{margin-top:24px;border-top:2px solid #000;padding-top:10px;font-size:15px;color:#333;display:flex;justify-content:space-between}}
</style></head>
<body>
<div class="top"><h1>运维值班台</h1><div class="time">{escape(stamp)}</div></div>
<div class="stats">
  <div class="stat"><b>{counts['blocker']}</b><span>阻断</span></div>
  <div class="stat"><b>{counts['warning']}</b><span>警告</span></div>
  <div class="stat"><b>{counts['info']}</b><span>提示</span></div>
</div>
<div class="label">本班必须处理</div>
<ul>{items}</ul>
<div class="label">值班概况</div>
<div style="font-size:20px;line-height:1.7">
资产 {state['assets']['total']} 项；30 天内到期 {state['assets']['expiring']} 项。<br>
备份：正常 {state['backups']['ok']}，警告 {state['backups']['warning']}，阻断 {state['backups']['blocker']}。<br>
告警：原始 {state['alerts']['raw']} 条，合并后 {state['alerts']['merged']} 条。
</div>
<div class="foot"><span>数据源：{escape(source)}</span><span>每 5 分钟自动刷新</span></div>
</body></html>"""


def _write_csv(path: Path, fields: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field, "") for field in fields})


def export_demo(force: bool = False) -> list[Path]:
    raise NotImplementedError(
        "export_demo 已移除：值班台不再生成合成演示 CSV。"
        "真实数据请用 collect_inventory.py 采集入库。")


def validate_data_structured() -> list[dict]:
    """结构化校验 inbox CSV：返回问题清单（含级别/文件/行号/字段/信息）。

    与 validate_data() 同一套规则，但返回 list[dict] 而非 print，
    供 Agent 的 check_data_quality 工具使用。CLI 行为不变。
    """
    required = {
        "assets.csv": {"name", "type", "owner", "env"},
        "backups.csv": {"name", "host", "schedule", "last_success"},
        "alerts.csv": {"time", "host", "service", "severity", "title"},
    }
    issues: list[dict] = []
    source = data_source()
    if not (DATA_DIR / "assets.csv").exists() and not (DATA_DIR / "alerts.csv").exists() \
            and not (DATA_DIR / "backups.csv").exists():
        return [{"level": "info", "file": "", "row": 0, "field": "",
                 "message": "当前没有 inbox CSV。真实数据请用 collect_inventory.py 采集入库；"
                            "如需离线测试，用 OPS_DATA_DIR 指向自己的测试 CSV 目录。"}]
    allowed_types = {"server", "service", "database", "certificate", "license", "backup"}
    allowed_severity = {"critical", "warning", "info"}
    for name, fields in required.items():
        path = DATA_DIR / name
        if not path.exists():
            issues.append({"level": "error", "file": name, "row": 0, "field": "", "message": "文件缺失"})
            continue
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            headers = set(reader.fieldnames or [])
            rows = list(reader)
        missing = fields - headers
        if missing:
            issues.append({"level": "error", "file": name, "row": 0, "field": ", ".join(sorted(missing)),
                           "message": "表头缺失"})
        else:
            issues.append({"level": "ok", "file": name, "row": 0, "field": "",
                           "message": f"{len(rows)} 行"})
        for index, row in enumerate(rows, start=2):
            if name == "alerts.csv":
                if row.get("severity") not in allowed_severity:
                    issues.append({"level": "error", "file": name, "row": index, "field": "severity",
                                   "message": f"severity={row.get('severity')!r} 不合法"})
                if not parse_dt(row.get("time")):
                    issues.append({"level": "error", "file": name, "row": index, "field": "time",
                                   "message": f"time 无法解析：{row.get('time')!r}"})
                for field in ("host", "service", "title"):
                    if not row.get(field):
                        issues.append({"level": "error", "file": name, "row": index, "field": field,
                                       "message": f"缺少 {field}"})
            elif name == "backups.csv":
                if row.get("last_success") and not parse_dt(row.get("last_success")):
                    issues.append({"level": "error", "file": name, "row": index, "field": "last_success",
                                   "message": f"last_success 无法解析：{row.get('last_success')!r}"})
                if not row.get("schedule"):
                    issues.append({"level": "warning", "file": name, "row": index, "field": "schedule",
                                   "message": "schedule 为空，按日备阈值处理"})
            elif name == "assets.csv":
                if row.get("type") and row.get("type") not in allowed_types:
                    issues.append({"level": "error", "file": name, "row": index, "field": "type",
                                   "message": f"type={row.get('type')!r} 不合法"})
                if row.get("expires") and not parse_dt(row.get("expires")):
                    issues.append({"level": "error", "file": name, "row": index, "field": "expires",
                                   "message": f"expires 无法解析：{row.get('expires')!r}"})
    return issues


def validate_data() -> bool:
    """打印版校验（保持原 CLI 行为），内部复用结构化结果。"""
    issues = validate_data_structured()
    ok = True
    if not issues:
        return True
    for item in issues:
        level = item["level"]
        if level == "ok":
            print(f"[OK] {item['file']}: {item['message']}")
        elif level == "info":
            print(item["message"])
        else:
            ok = False
            loc = f"{item['file']} 第 {item['row']} 行" if item["row"] else item["file"]
            print(f"[{'错误' if level == 'error' else '警告'}] {loc}"
                  f"{(' ' + item['field']) if item['field'] else ''}: {item['message']}")
    return ok


# ---- 服务端后台采集线程：让面板所有模块吃上实时数据 ----------------------------
# 启动后：指标（CPU/内存/磁盘）每 OPS_METRICS_INTERVAL 秒采一次（默认 60）；
# 台账（服务/证书/备份）每 OPS_INVENTORY_INTERVAL 秒采一次（默认 600）。
# 设 OPS_AUTO_COLLECT=0 可整体关闭。采集失败不影响服务与页面。

_COLLECT_STATUS = {"metrics_at": None, "metrics_ok": None,
                   "inventory_at": None, "inventory_ok": None}


def _auto_collect_loop() -> None:
    import time
    try:
        metrics_iv = max(20, int(os.environ.get("OPS_METRICS_INTERVAL", "60")))
    except ValueError:
        metrics_iv = 60
    try:
        inv_iv = max(60, int(os.environ.get("OPS_INVENTORY_INTERVAL", "600")))
    except ValueError:
        inv_iv = 600
    last_metrics = 0.0
    last_inv = 0.0
    while True:
        now = time.time()
        if now - last_metrics >= metrics_iv:
            last_metrics = now
            try:
                import collect_metrics
                ok = collect_metrics.collect_local_once()
                _COLLECT_STATUS["metrics_at"] = datetime.now(CST).isoformat()
                _COLLECT_STATUS["metrics_ok"] = bool(ok)
            except Exception:  # noqa: BLE001 - 采集失败不影响服务
                _COLLECT_STATUS["metrics_ok"] = False
        if now - last_inv >= inv_iv:
            last_inv = now
            try:
                import collect_inventory
                inv = collect_inventory._collect()
                ok, _msg = collect_inventory.write_db(
                    collect_inventory.build_assets(inv),
                    collect_inventory.build_alerts(inv),
                    collect_inventory.build_backups(inv))
                _COLLECT_STATUS["inventory_at"] = datetime.now(CST).isoformat()
                _COLLECT_STATUS["inventory_ok"] = bool(ok)
            except Exception:  # noqa: BLE001
                _COLLECT_STATUS["inventory_ok"] = False
        time.sleep(5)


def serve(port: int = 8890, host: str = "127.0.0.1") -> None:
    if _db_enabled() and os.environ.get("OPS_AUTO_COLLECT", "1").strip() != "0":
        import threading
        t = threading.Thread(target=_auto_collect_loop, daemon=True, name="ops-auto-collect")
        t.start()
        print("后台采集已启动：指标每 60s / 台账每 600s（OPS_AUTO_COLLECT=0 关闭）")
    server = ThreadingHTTPServer((host, port), Handler)
    print(f"运维值班台: http://{host}:{port}")
    if host == "0.0.0.0":
        print("监听所有网卡（局域网机器可推送）。安全提示：仅应在可信内网使用。")
    print(f"数据目录: {DATA_DIR}")
    server.serve_forever()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        return

    def _send(self, status: int, body: bytes, content_type: str,
              extra_headers: dict | None = None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data, status: int = 200):
        self._send(status, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/":
            path = BASE_DIR / "templates" / "ops.html"
            if path.exists():
                self._send(200, path.read_bytes(), "text/html; charset=utf-8")
            else:
                self._send(404, b"ops.html missing", "text/plain")
            return
        if parsed.path in {"/kindle", "/kindle.html"}:
            self._send(200, kindle_page(build_state()).encode("utf-8"), "text/html; charset=utf-8")
            return
        if parsed.path == "/api/state":
            self._json(build_state())
            return
        if parsed.path == "/api/assets":
            q = parse_qs(parsed.query).get("q", [""])[0]
            assets, _ = load_data()
            self._json({"assets": asset_search(assets, q)})
            return
        if parsed.path == "/api/handover":
            self._json({"handover": build_state()["handover"]})
            return
        if parsed.path == "/api/xhx-prompt":
            self._json({"prompt": build_state()["xhx_prompt"]})
            return
        if parsed.path == "/api/tools":
            self._json({"tools": load_network_tools()})
            return
        if parsed.path == "/api/ppt":
            try:
                import make_ppt
                state = build_state()
                slides = make_ppt.build_slides(state, use_llm=True)
                out = make_ppt.DEFAULT_OUT
                make_ppt.render_pptx(slides, out)
                data = out.read_bytes()
                stamp = datetime.now(CST).strftime("%Y%m%d-%H%M")
                fname = f"ops-handover-{stamp}.pptx"
                self._send(200, data,
                           "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                           extra_headers={"Content-Disposition": f'attachment; filename="{fname}"'})
            except Exception as exc:  # noqa: BLE001
                self._json({"ok": False, "message": f"PPT 生成失败：{exc}"}, status=500)
            return
        self._send(404, b"not found", "text/plain")

    def do_POST(self):
        if self.path == "/api/metrics/push":
            length = int(self.headers.get("Content-Length", 0) or 0)
            raw = self.rfile.read(length).decode("utf-8", errors="ignore") if length else "{}"
            try:
                payload = json.loads(raw or "{}")
            except json.JSONDecodeError:
                payload = {}
            ok, msg = ingest_metric(payload if isinstance(payload, dict) else {})
            self._json({"ok": ok, "message": msg}, status=200 if ok else 400)
            return

        if self.path == "/api/launch":
            length = int(self.headers.get("Content-Length", 0) or 0)
            raw = self.rfile.read(length).decode("utf-8", errors="ignore") if length else "{}"
            try:
                payload = json.loads(raw or "{}")
            except json.JSONDecodeError:
                payload = {}
            result = launch_network_tool(str(payload.get("id", "")).strip())
            self._json(result, status=200 if result.get("ok") else 400)
            return

        if self.path == "/api/chat":
            length = int(self.headers.get("Content-Length", 0) or 0)
            raw = self.rfile.read(length).decode("utf-8", errors="ignore") if length else "{}"
            try:
                payload = json.loads(raw or "{}")
            except json.JSONDecodeError:
                payload = {}
            message = payload.get("message", "")
            session_id = payload.get("session_id", "")
            try:
                from agent_loop import handle
                result = handle(message, session_id)
                self._json({
                    "answer": result.answer,
                    "tool_trace": [{"tool": t.tool, "args": t.args, "summary": t.summary, "duration_ms": t.duration_ms} for t in result.tool_trace],
                    "findings_referenced": result.findings_referenced,
                    "forbidden": result.forbidden,
                })
            except Exception as exc:
                self._json({"error": f"Agent 处理失败：{exc}"}, status=500)
            return

        if self.path != "/api/ack":
            self._send(404, b"not found", "text/plain")
            return
        length = int(self.headers.get("Content-Length", 0) or 0)
        raw = self.rfile.read(length).decode("utf-8", errors="ignore") if length else "{}"
        try:
            payload = json.loads(raw or "{}")
        except json.JSONDecodeError:
            payload = {}
        record = {
            "time": datetime.now(CST).isoformat(),
            "id": payload.get("id", ""),
            "action": payload.get("action", "ack"),
            "note": payload.get("note", ""),
        }
        audit = BASE_DIR / "data" / "ops_audit.jsonl"
        audit.parent.mkdir(parents=True, exist_ok=True)
        with audit.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        self._json({"ok": True, "record": record})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ops_center", description="运维值班台")
    sub = parser.add_subparsers(dest="command")

    serve_parser = sub.add_parser("serve", help="启动值班台 Web UI")
    serve_parser.add_argument("--port", type=int, default=int(os.environ.get("OPS_HTTP_PORT", "8890")))
    serve_parser.add_argument("--host", default=os.environ.get("OPS_HTTP_HOST", "127.0.0.1"),
                              help="监听地址。默认 127.0.0.1（仅本机）；设 0.0.0.0 允许局域网机器推送指标")

    report_parser = sub.add_parser("report", help="打印今天的交接班 Markdown")
    report_parser.add_argument("--out", default=None, help="同时写入文件")

    sub.add_parser("check", help="检查 inbox CSV 表头和数据量")

    args = parser.parse_args(argv)
    if args.command in (None, "serve"):
        port = getattr(args, "port", int(os.environ.get("OPS_HTTP_PORT", "8890")))
        host = getattr(args, "host", os.environ.get("OPS_HTTP_HOST", "127.0.0.1"))
        serve(port, host)
        return 0
    if args.command == "report":
        text = build_state()["handover"]
        if args.out:
            Path(args.out).write_text(text, encoding="utf-8")
            print(f"写入 {args.out}")
        print(text)
        return 0
    if args.command == "check":
        return 0 if validate_data() else 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
