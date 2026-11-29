"""运维值班台 · Agent 工具层（薄包装）。

把 ops_center.py 里已经写好的纯函数，注册成 Agent 可调用的 JSON Schema 工具。
本层只做三件事：声明工具名/描述/参数 schema、调用现有函数、裁剪结果避免塞爆上下文。
不重写任何规则逻辑，所有数字都来自 ops_center 的返回值。

安全边界：本表只注册只读查询工具；写动作（确认/导出）不在此表，
由 agent_loop 转人工确认、走 ops_center 现有 /api/ack 逻辑。
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

import json  # noqa: E402  (仅 __main__ 演示用)

# 允许 `python3 agent_tools.py` 与作为模块被 import 两种方式运行
sys.path.insert(0, str(Path(__file__).resolve().parent))

import ops_center as oc  # noqa: E402

CST = timezone(timedelta(hours=8))


# ---------------------------------------------------------------------------
# 结果裁剪：默认只返回摘要 + top N，明细走 get_finding_detail 按需取
# ---------------------------------------------------------------------------

def _finding_summary(finding: dict) -> dict:
    """findings 摘要：去掉完整 evidence，只留 id/级别/标题/建议/负责人。"""
    return {
        "id": finding.get("id"),
        "severity": finding.get("severity"),
        "source": finding.get("source"),
        "title": finding.get("title"),
        "detail": finding.get("detail"),
        "suggestion": finding.get("suggestion"),
        "owner": finding.get("owner", ""),
    }


def _asset_summary(asset: dict) -> dict:
    """资产摘要：去掉冗长字段，保留搜索/台账关键列。"""
    return {
        "id": asset.get("id"),
        "name": asset.get("name"),
        "type": asset.get("type"),
        "ip": asset.get("ip"),
        "host": asset.get("host"),
        "owner": asset.get("owner", ""),
        "vendor": asset.get("vendor", ""),
        "env": asset.get("env", ""),
        "criticality": asset.get("criticality", ""),
        "expires": asset.get("expires", ""),
    }


def _alert_summary(alert: dict) -> dict:
    """合并后告警摘要：保留合并语义（次数/首末时间/最高级别），不暴露原始重复条目。"""
    return {
        "id": alert.get("id"),
        "host": alert.get("host"),
        "service": alert.get("service"),
        "title": alert.get("title"),
        "severity": alert.get("severity"),
        "count": alert.get("count", 1),
        "first_seen": alert.get("first_seen"),
        "last_seen": alert.get("last_seen"),
        "message": (alert.get("message") or "")[:120],
    }


# ---------------------------------------------------------------------------
# 工具实现：每个函数签名统一为 tool(state_snapshot, args) -> dict
# 所有工具读同一份本轮快照 snapshot，保证对话中途数据不漂移。
# ---------------------------------------------------------------------------

def tool_get_overview(snapshot: dict, args: dict) -> dict:
    """本轮快照总览，作为事实基线；不返回全量列表。"""
    counts = snapshot["counts"]
    return {
        "generated_at": snapshot["generated_at"],
        "source": snapshot["source"],
        "assets_total": snapshot["assets"]["total"],
        "assets_expiring_30d": snapshot["assets"]["expiring"],
        "alerts_raw": snapshot["alerts"]["raw"],
        "alerts_merged": snapshot["alerts"]["merged"],
        "findings": counts,
        "backups": snapshot["backups"],
    }


def tool_list_findings(snapshot: dict, args: dict) -> dict:
    """『本班必须处理什么』主入口；可按级别/来源过滤，默认阻断优先。"""
    severity = (args.get("severity") or "").strip().lower()
    source = (args.get("source") or "").strip().lower()
    limit = int(args.get("limit") or 10)
    items = snapshot["findings"]
    if severity in oc.SEVERITY_RANK:
        items = [f for f in items if f["severity"] == severity]
    if source:
        items = [f for f in items if f["source"] == source]
    total = len(items)
    return {
        "total": total,
        "shown": min(total, limit),
        "findings": [_finding_summary(f) for f in items[:limit]],
    }


def tool_get_finding_detail(snapshot: dict, args: dict) -> dict:
    """回答『为什么』时必须引用 evidence，不许编造。支持 F 系列与 H-主机-指标 系列 id。"""
    fid = (args.get("id") or "").strip()
    fid_cf = fid.casefold()
    for f in snapshot["findings"]:
        if oc._text(f.get("id")).casefold() == fid_cf:
            return {
                "id": f["id"],
                "severity": f["severity"],
                "source": f["source"],
                "title": f["title"],
                "detail": f["detail"],
                "suggestion": f["suggestion"],
                "owner": f.get("owner", ""),
                "evidence": f.get("evidence", []),
            }
    return {"error": f"未找到发现 {fid}", "known_ids": [x.get("id") for x in snapshot["findings"]]}


def tool_list_alerts(snapshot: dict, args: dict) -> dict:
    """合并后告警列表；可按级别/主机过滤。"""
    severity = (args.get("severity") or "").strip().lower()
    host = (args.get("host") or "").strip().casefold()
    limit = int(args.get("limit") or 10)
    items = snapshot["alerts_list"]
    if severity in oc.ALERT_RANK:
        items = [a for a in items if a.get("severity") == severity]
    if host:
        items = [a for a in items if host in oc._text(a.get("host")).casefold()]
    total = len(items)
    return {"total": total, "alerts": [_alert_summary(a) for a in items[:limit]]}


def tool_check_backup_status(snapshot: dict, args: dict) -> dict:
    """『哪些备份超时』直接命中；每项给时效小时数与阈值。"""
    stats = snapshot["backups"]
    now = oc.demo_now()
    rows = []
    assets, _ = oc.load_data()
    for asset in assets:
        if oc._text(asset.get("type")).lower() != "backup":
            continue
        ref = oc._asset_ref(asset)
        last = oc.parse_dt(asset.get("last_success"))
        warn, block = oc._backup_limits(asset)
        if last is None:
            rows.append({"backup": ref, "host": asset.get("host", ""), "status": "blocker",
                         "hours_since_success": None, "warn_hours": warn, "block_hours": block,
                         "last_success": asset.get("last_success", ""), "note": "无有效成功记录"})
            continue
        age = (now - last).total_seconds() / 3600
        status = "blocker" if age > block else ("warning" if age > warn else "ok")
        rows.append({"backup": ref, "host": asset.get("host", ""), "status": status,
                     "hours_since_success": round(age, 1), "warn_hours": warn, "block_hours": block,
                     "last_success": last.isoformat(), "schedule": asset.get("schedule", "")})
    order = {"blocker": 0, "warning": 1, "ok": 2}
    rows.sort(key=lambda r: order.get(r["status"], 9))
    return {"stats": stats, "backups": rows}


def tool_search_assets(snapshot: dict, args: dict) -> dict:
    """复用现有 asset_search，行为与 UI 搜索框一致。"""
    q = (args.get("q") or "").strip()
    limit = int(args.get("limit") or 10)
    matched = oc.asset_search(snapshot["assets_list"], q)
    total = len(matched)
    return {"query": q, "total": total, "assets": [_asset_summary(a) for a in matched[:limit]]}


def tool_check_data_quality(snapshot: dict, args: dict) -> dict:
    """结构化校验结果（缺失表头/坏行/行号）；依赖 validate_data 的结构化版本。"""
    return {"checks": oc.validate_data_structured()}


def tool_get_handover(snapshot: dict, args: dict) -> dict:
    """交接班 Markdown 全文；Agent 可引用/摘要，但不重写数字。"""
    return {"handover_markdown": snapshot["handover"]}


def tool_get_recent_changes(snapshot: dict, args: dict) -> dict:
    """近期变更资产（默认 24h）；复用 handover 内已有逻辑。"""
    hours = float(args.get("hours") or 24)
    now = oc.parse_dt(snapshot["generated_at"])
    changes = []
    for asset in snapshot["assets_list"]:
        lc = asset.get("last_change")
        dt = oc.parse_dt(lc)
        if dt and (now - dt).total_seconds() <= hours * 3600:
            changes.append({"id": asset.get("id"), "name": asset.get("name"),
                            "host": asset.get("host", ""), "last_change": lc})
    return {"hours": hours, "total": len(changes), "changes": changes}


def tool_get_host_metrics(snapshot: dict, args: dict) -> dict:
    """主机实时指标（CPU/内存/磁盘/运行时长），来自 metrics_latest（推送/采集入库）。
    可按 host/ip 子串过滤；阈值与规则引擎一致：CPU>90 阻断/>80 警告；内存>90/>85；磁盘>90/>85。"""
    q = (args.get("host") or args.get("q") or "").strip().casefold()
    items = snapshot.get("metrics_list", [])
    if q:
        items = [m for m in items
                 if q in oc._text(m.get("host")).casefold() or q in oc._text(m.get("ip")).casefold()]
    hosts = []
    for m in items:
        cpu = m.get("cpu_pct")
        mem = m.get("mem_used_pct")
        disks = []
        for d in m.get("disks", []):
            pct = d.get("used_pct")
            status = ("blocker" if isinstance(pct, (int, float)) and pct > 90
                      else "warning" if isinstance(pct, (int, float)) and pct > 85 else "ok")
            disks.append({"device": d.get("device"), "used_pct": pct,
                          "free_gb": d.get("free_gb"), "status": status})
        hosts.append({
            "host": m.get("host"), "ip": m.get("ip"),
            "collected_at": m.get("collected_at"),
            "cpu_pct": cpu, "mem_used_pct": mem,
            "mem_total_gb": m.get("mem_total_gb"), "mem_free_gb": m.get("mem_free_gb"),
            "uptime_hours": m.get("uptime_hours"),
            "cpu_status": ("blocker" if isinstance(cpu, (int, float)) and cpu > 90
                           else "warning" if isinstance(cpu, (int, float)) and cpu > 80 else "ok"),
            "mem_status": ("blocker" if isinstance(mem, (int, float)) and mem > 90
                           else "warning" if isinstance(mem, (int, float)) and mem > 85 else "ok"),
            "disks": disks,
        })
    return {"total": len(hosts), "query": q, "hosts": hosts}


# ---------------------------------------------------------------------------
# 工具注册表：名称 -> {description, schema, fn}
# Agent 看到的就是这个表；新增工具只需在此登记。
# ---------------------------------------------------------------------------

TOOLS = {
    "get_overview": {
        "description": "获取本轮值班快照总览：资产/告警/备份/发现计数，作为回答的事实基线。",
        "schema": {"type": "object", "properties": {}, "required": []},
        "fn": tool_get_overview,
    },
    "list_findings": {
        "description": "列出值班发现（可按 severity=blocker/warning/info、source=alert/backup/asset/host 过滤），『本班必须处理什么』的主入口。",
        "schema": {"type": "object", "properties": {
            "severity": {"type": "string", "enum": ["blocker", "warning", "info"]},
            "source": {"type": "string", "enum": ["alert", "backup", "asset", "host"]},
            "limit": {"type": "integer", "minimum": 1, "maximum": 30},
        }, "required": []},
        "fn": tool_list_findings,
    },
    "get_finding_detail": {
        "description": "按 id 取单个发现的完整明细与证据（evidence），回答『为什么』时必须引用证据。",
        "schema": {"type": "object", "properties": {
            "id": {"type": "string", "description": "发现 id，如 F1"},
        }, "required": ["id"]},
        "fn": tool_get_finding_detail,
    },
    "list_alerts": {
        "description": "列出合并后的告警（可按 severity/host 过滤），保留合并次数与首末时间。",
        "schema": {"type": "object", "properties": {
            "severity": {"type": "string", "enum": ["critical", "warning", "info"]},
            "host": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 30},
        }, "required": []},
        "fn": tool_list_alerts,
    },
    "check_backup_status": {
        "description": "检查所有备份任务的时效：每项给距最近成功的小时数、告警/阻断阈值与状态。",
        "schema": {"type": "object", "properties": {}, "required": []},
        "fn": tool_check_backup_status,
    },
    "search_assets": {
        "description": "按名称/IP/负责人/厂商/主机/类型搜索资产台账。",
        "schema": {"type": "object", "properties": {
            "q": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 30},
        }, "required": ["q"]},
        "fn": tool_search_assets,
    },
    "check_data_quality": {
        "description": "校验 inbox CSV 的表头、枚举值与时间格式，返回结构化问题清单（含行号）。",
        "schema": {"type": "object", "properties": {}, "required": []},
        "fn": tool_check_data_quality,
    },
    "get_handover": {
        "description": "获取交接班 Markdown 全文（总体/必须处理/近期变更/待观察/备注）。",
        "schema": {"type": "object", "properties": {}, "required": []},
        "fn": tool_get_handover,
    },
    "get_recent_changes": {
        "description": "列出近 N 小时（默认 24）内登记变更的资产。",
        "schema": {"type": "object", "properties": {
            "hours": {"type": "number", "minimum": 1, "maximum": 168},
        }, "required": []},
        "fn": tool_get_recent_changes,
    },
    "get_host_metrics": {
        "description": "查主机实时指标：CPU/内存/磁盘使用率、剩余空间、运行时长（来自推送/采集入库的 metrics_latest）。可按 host 或 ip 子串过滤。『CPU高吗』『主机负载』『磁盘满了吗』的主入口。",
        "schema": {"type": "object", "properties": {
            "host": {"type": "string", "description": "主机名或 IP 子串，如 172.30.192.1"},
        }, "required": []},
        "fn": tool_get_host_metrics,
    },
}

# 越权动作：明确拒绝，不注册成可调用工具
FORBIDDEN_INTENTS = {
    "restart", "reboot", "shutdown", "执行命令", "重启", "关机", "登录设备",
    "改配置", "修改配置", "删库", "drop",
}


def run_tool(name: str, snapshot: dict, args: dict) -> dict:
    """按名执行工具；未知工具返回错误而非抛异常。"""
    spec = TOOLS.get(name)
    if spec is None:
        return {"error": f"未知工具 {name}", "available": sorted(TOOLS)}
    try:
        return spec["fn"](snapshot, args or {})
    except Exception as exc:  # 工具内部出错也要返回结构化信息
        return {"error": f"工具 {name} 执行失败：{exc}"}


if __name__ == "__main__":
    snap = oc.build_state(oc.demo_now())
    print("已注册工具：", ", ".join(sorted(TOOLS)))
    print(json.dumps(run_tool("get_overview", snap, {}), ensure_ascii=False, indent=2))
