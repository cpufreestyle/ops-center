"""魔搭创空间入口：运维值班台 · 全能工作台（Ops Center）。

- 「产品界面」页签以 gr.HTML 内联渲染原生 6 页签 UI（相对路径 fetch 由 Gradio 容器同源服务），
  不依赖额外路由/iframe，云端访客浏览器可达。
- 其余页签提供表格版数据与值班 Agent 对话，双入口。
- 数据为真实采集数据（主机指标 + Windows 服务/证书/备份真实状态），
  只读、不登录、不执行命令；越权请求一律拒绝。
"""
from __future__ import annotations

import html as _html
import os
from pathlib import Path

# 参考时用实时当前时间（运维值班台的时效计算基于真实时钟）。
# 如需冻结到某个时刻做评审对齐，可显式设置环境变量 OPS_DEMO_NOW。

import gradio as gr

import ops_center as oc
from agent_loop import handle

# 数据入口：优先读库（真实采集数据），库不可达时才回退 CSV/内置。
# 不再生成合成演示 CSV。

SEV_CN = {"blocker": "阻断", "warning": "警告", "info": "提示"}
SRC_CN = {"alert": "告警", "backup": "备份", "asset": "资产"}
BASE = Path(__file__).resolve().parent


# ---------------------------------------------------------------------------
# Gradio 页签数据
# ---------------------------------------------------------------------------

def _overview_md() -> str:
    s = oc.build_state()
    c = s["counts"]
    lines = [
        "## 值班概况",
        f"- 数据源：`{s['source']}`　参考时：{s['generated_at'][:19].replace('T', ' ')}（实时）",
        f"- 资产 **{s['assets']['total']}** 项；30 天内到期 **{s['assets']['expiring']}** 项。",
        f"- 告警：原始 **{s['alerts']['raw']}** 条 → 合并 **{s['alerts']['merged']}** 条。",
        f"- 备份：正常 {s['backups']['ok']} / 警告 {s['backups']['warning']} / 阻断 {s['backups']['blocker']}。",
        "",
        f"## 发现分布　阻断 **{c['blocker']}** · 警告 **{c['warning']}** · 提示 **{c['info']}**",
        "",
        "### 本班必须处理（阻断项）",
    ]
    blockers = [f for f in s["findings"] if f["severity"] == "blocker"]
    if not blockers:
        lines.append("- 无阻断项。")
    for f in blockers:
        lines.append(f"- **[{f['id']}] {f['title']}** — {f['detail']}")
        lines.append(f"  - 建议：{f['suggestion']}")
    lines += ["", "> 数据来自真实采集（主机指标 + Windows 服务/证书/备份状态）；规则引擎出事实，AI 只做组织。"]
    return "\n".join(lines)


def _findings_rows() -> list[list[str]]:
    s = oc.build_state()
    return [[f["id"], SEV_CN.get(f["severity"], f["severity"]), SRC_CN.get(f["source"], f["source"]),
             f["title"], f["detail"], f["suggestion"], f.get("owner", "")] for f in s["findings"]]


def _alerts_rows() -> list[list[str]]:
    s = oc.build_state()
    return [[str(a.get("id", "")), str(a.get("time", "")), str(a.get("host", "")),
             str(a.get("service", "")), str(a.get("severity", "")), str(a.get("title", "")),
             str(a.get("count", 1))] for a in s["alerts_list"]]


def _backups_rows() -> list[list[str]]:
    assets, _ = oc.load_data()
    now = oc.demo_now()
    rows = []
    for a in assets:
        if str(a.get("type", "")).lower() != "backup":
            continue
        last = oc.parse_dt(a.get("last_success"))
        if last is None:
            age = "无成功记录"
        else:
            h = (now - last).total_seconds() / 3600
            warn, block = oc._backup_limits(a)
            age = f"{h:.1f} h（{'超时' if h > block else '接近阈值' if h > warn else '正常'}）"
        rows.append([oc._asset_ref(a), str(a.get("schedule", "")), str(a.get("last_success", "")),
                     age, str(a.get("env", "")), str(a.get("owner", ""))])
    return rows


def _assets_rows() -> list[list[str]]:
    assets, _ = oc.load_data()
    return [[oc._asset_ref(a), str(a.get("name", "")), str(a.get("type", "")), str(a.get("ip", "")),
             str(a.get("env", "")), str(a.get("criticality", "")), str(a.get("expires", "")),
             str(a.get("owner", ""))] for a in assets if str(a.get("type", "")).lower() != "backup"]


def _handover_md() -> str:
    return oc.build_state()["handover"]


INVENTORY_HEADERS = ["IP", "设备形态", "购入日期", "设备型号", "固定资产编号", "信息委编号",
                     "所在房间", "人员", "MAC地址", "硬盘编号", "主机编号", "系统授权",
                     "部门", "备注"]


def _inventory_rows() -> list[list[str]]:
    """ip_inventory 审计明细视图：保留 IP 表原始列，供盘点/追溯。"""
    inv = oc.load_inventory()
    return [[str(r.get("ip", "")), str(r.get("form_factor", "")), str(r.get("purchase_date", "")),
             str(r.get("model", "")), str(r.get("asset_tag", "")), str(r.get("info_tag", "")),
             str(r.get("room", "")), str(r.get("user_name", "")),
             str(r.get("mac", "")), str(r.get("disk_sn", "")), str(r.get("host_sn", "")),
             str(r.get("os_license", "")), str(r.get("department", "")), str(r.get("notes", ""))]
            for r in inv]


def _inventory_fillrate_md() -> str:
    """统计 ip_inventory 各字段填充率，让补录进展一眼可见。"""
    inv = oc.load_inventory()
    total = len(inv)
    if not total:
        return "_（暂无 IP 明细数据）_"
    # 字段 -> 中文名（与 INVENTORY_HEADERS 对齐）
    fields = [
        ("form_factor", "设备形态"), ("purchase_date", "购入日期"),
        ("model", "设备型号"), ("asset_tag", "固定资产编号"),
        ("info_tag", "信息委编号"), ("room", "所在房间"),
        ("user_name", "人员"), ("mac", "MAC地址"),
        ("disk_sn", "硬盘编号"), ("host_sn", "主机编号"),
        ("os_license", "系统授权"), ("department", "部门"),
        ("notes", "备注"),
    ]
    parts = []
    for key, label in fields:
        filled = sum(1 for r in inv if str(r.get(key, "") or "").strip())
        pct = round(filled * 100 / total)
        # 100% 绿、50-99% 黄、<50% 红
        mark = "🟢" if pct == 100 else ("🟡" if pct >= 50 else "🔴")
        parts.append(f"{mark} {label} {filled}/{total}（{pct}%）")
    head = f"**字段填充率（共 {total} 条 IP 明细）** ｜ 空字段可用 `python backfill.py --template` 生成补录模板\n\n"
    return head + " ｜ ".join(parts)


FIND_HEADERS = ["ID", "级别", "来源", "标题", "详情", "建议", "负责人"]
ALERT_HEADERS = ["ID", "时间", "主机", "服务", "级别", "标题", "合并数"]
BACKUP_HEADERS = ["备份", "计划", "最近成功", "时效", "环境", "负责人"]
ASSET_HEADERS = ["ID", "名称", "类型", "IP", "环境", "关键度", "到期", "负责人"]


def chat(message, history):
    if not message or not str(message).strip():
        return history, ""
    result = handle(str(message).strip(), "modelscope-demo")
    answer = result.answer
    if result.tool_trace:
        trace = "\n".join(f"- `{t.tool}` → {t.summary}" for t in result.tool_trace)
        answer += "\n\n**工具调用轨迹**\n" + trace
    if result.findings_referenced:
        answer += "\n\n引用发现：" + ", ".join(result.findings_referenced)
    if getattr(result, "forbidden", False):
        answer = "🛑 " + answer
    history = history + [
        {"role": "user", "content": str(message)},
        {"role": "assistant", "content": answer},
    ]
    return history, ""


QUICK = ["本班必须处理什么？", "哪些备份超时了？", "证书快到期了吗？", "生成交接班", "帮我重启数据库服务器"]


def _refresh():
    return (_overview_md(), _findings_rows(), _alerts_rows(), _backups_rows(),
            _assets_rows(), _inventory_rows(), _handover_md(), _inventory_fillrate_md())


with gr.Blocks() as demo:
    gr.Markdown(
        "# 🦝 运维值班台 · 全能工作台（Ops Center）\n"
        "**虹桥国际科技周黑客松 · Agent 赛道** ｜ 规则引擎出事实 · AI 只做组织 · 只读接入 · 真实采集数据\n\n"
        "「产品界面」页签是完整 6 页签产品 UI；「值班 Agent」页签可直接自然语言提问，"
        "每条结论附工具调用轨迹与证据，越权请求会被拒绝。"
    )
    with gr.Tabs():
        with gr.Tab("🖥️ 产品界面"):
            import json as _json
            _ui_doc = (BASE / "templates" / "ops.html").read_text(encoding="utf-8")
            _inject = ("<script>window.__OPS_STATE__="
                       + _json.dumps(oc.build_state(), ensure_ascii=False).replace("</", "<\\/")
                       + ";</script>")
            _ui_doc = _ui_doc.replace("<script>", _inject + "<script>", 1)
            gr.HTML(
                '<iframe srcdoc="' + _html.escape(_ui_doc, quote=True) + '" '
                'style="width:100%;height:780px;border:1px solid #334;border-radius:8px;'
                'background:#0b0f1e" title="Ops Center 产品界面"></iframe>'
            )
        with gr.Tab("📊 概览"):
            overview = gr.Markdown(_overview_md())
        with gr.Tab("🔎 发现"):
            findings = gr.Dataframe(headers=FIND_HEADERS, value=_findings_rows(),
                                    label="发现清单（告警合并 / 备份时效 / 资产到期 / 负责人缺失）")
        with gr.Tab("🚨 告警"):
            alerts = gr.Dataframe(headers=ALERT_HEADERS, value=_alerts_rows(),
                                  label="原始告警（同主机+服务+标题自动合并去重）")
        with gr.Tab("💾 备份"):
            backups = gr.Dataframe(headers=BACKUP_HEADERS, value=_backups_rows(),
                                   label="备份时效核查（按计划频率动态阈值）")
        with gr.Tab("🖥 资产"):
            assets = gr.Dataframe(headers=ASSET_HEADERS, value=_assets_rows(),
                                  label="资产台账（统一排查到期/负责人/对应备份）")
        with gr.Tab("📋 审计明细"):
            fillrate = gr.Markdown(_inventory_fillrate_md())
            inventory = gr.Dataframe(headers=INVENTORY_HEADERS, value=_inventory_rows(),
                                     label="IP 地址审计明细（保留原始 14 列，供盘点/追溯）")
        with gr.Tab("📝 交接班"):
            handover = gr.Markdown(_handover_md())
        with gr.Tab("🤖 值班 Agent"):
            gr.Markdown("与值班 Agent 对话——所有数字/状态来自只读工具，结论附证据；"
                        "越权动作（重启/执行命令）会被拒绝。最后一条快捷指令即为越权演示。")
            bot = gr.Chatbot(height=460)
            msg = gr.Textbox(label="问点什么", placeholder="例如：本班必须处理什么？")
            send = gr.Button("发送", variant="primary")
            gr.Examples(QUICK, inputs=msg, label="快捷指令（最后一条会被拒绝——只读边界演示）")
    refresh = gr.Button("🔄 刷新数据")
    gr.Markdown(
        "> 数据来自实时采集（主机 CPU/内存/磁盘指标 + Windows 自动服务/证书到期/备份状态），"
        "写入 PostgreSQL 后由规则引擎统一排查；库不可达时自动回退 CSV。全部只读。"
    )

    send.click(chat, [msg, bot], [bot, msg])
    msg.submit(chat, [msg, bot], [bot, msg])
    refresh.click(_refresh, None, [overview, findings, alerts, backups, assets, inventory, handover, fillrate])


if __name__ == "__main__":
    demo.launch(server_name="0.0.0.0",
                server_port=int(os.environ.get("GRADIO_SERVER_PORT", "7860")))
