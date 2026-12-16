"""单条 IP 增量同步工具 —— 直接 upsert 进 ops_center 库，并回写 .xls 源表。

与批量脚本分工：
  xls_to_assets.py / xls_to_inventory.py -> 从 .xls 全量生成 seed（首次初始化/批量底稿）
  sync_ip.py                             -> 单条 IP 增量 upsert（值班中临时报备一条新设备）

用法：
  python sync_ip.py 10.241.17.161 --model "二楼会议室京瓷打印机" --type printer \\
      --vendor 京瓷 --room 二楼会议室 --user 张三 --mac 00-11-22-33-44-55
  python sync_ip.py 10.241.17.161 --remove          # 从 assets 下线（inventory 保留审计）
  python sync_ip.py --list 10.241.17.16             # 查某 IP 当前在库状态

upsert 语义：库里有该 IP 则更新给出的字段（未给的字段保持原值），没有则插入。
写入用 OPS_DB_WRITE_DSN（可写账号），只读账号无权写。
落库成功后，会把同批字段回写进 .xls 源表（202209 sheet，行号=IP末位），消除 xls 与库的漂移。
"""
from __future__ import annotations
import argparse, os, sys
from pathlib import Path

# 复用 ms-deploy 的连接逻辑（读 .env 拿 DSN）
MS_DEPLOY = Path(__file__).parent / "ops-center" / "ms-deploy"
sys.path.insert(0, str(MS_DEPLOY))

ASSET_ID_PREFIX = "ip-"

# 回写目标 .xls（与批量底稿同源，行号 = IP 末位，行 0 为表头）
XLS_PATH = Path(__file__).parent / "20221010 IP地址（已更新）.xls"
XLS_SHEET = "202209"
# sync_ip 字段名 -> .xls 列号（依据表头+数据行反推确认）
XLS_COL = {
    "form_factor": 1,   # 设备形态
    "purchase_date": 2, # 购入日期
    "model": 3,         # 设备型号
    "asset_tag": 4,     # 固定资产编号
    "info_tag": 5,      # 信息委编号
    "room": 6,          # 所在房间
    "user_name": 7,     # 人员
    "mac": 8,           # MAC地址
    "disk_sn": 9,       # 硬盘编号
    "host_sn": 10,      # 主机编号
    "os_license": 11,   # 系统授权
    "department": 12,   # 部门/用途
    "notes": 13,        # 备注
}


def ip_to_row(ip: str) -> int:
    """行号 = IP 末位（行 0 是表头，行 1 = .1 … 行 253 = .253）。"""
    return int(ip.rsplit(".", 1)[-1])


def writeback_xls(ip: str, fields: dict) -> int:
    """把同步的字段回写进 .xls 源表，消除 xls 与库的漂移。

    只写非空字段（不覆盖已有值）；用 xlutils.copy 保留原格式。
    返回写入的单元格数；目标行不存在则返回 0。
    """
    import xlrd
    from xlutils.copy import copy as xl_copy

    if not XLS_PATH.exists():
        print(f"  跳过回写：未找到 {XLS_PATH.name}")
        return 0

    rb = xlrd.open_workbook(str(XLS_PATH), formatting_info=True)
    row = ip_to_row(ip)
    try:
        rs = rb.sheet_by_name(XLS_SHEET)
    except xlrd.biffh.XLRDError:
        print(f"  跳过回写：无 {XLS_SHEET} sheet")
        return 0
    if row >= rs.nrows:
        print(f"  跳过回写：行 {row} 超出范围（共 {rs.nrows} 行）")
        return 0

    wb = xl_copy(rb)
    ws = wb.get_sheet(rb.sheet_names().index(XLS_SHEET))
    n = 0
    for field, col in XLS_COL.items():
        val = fields.get(field)
        if val:  # 仅回写非空字段
            ws.write(row, col, str(val))
            n += 1
    if n == 0:
        return 0
    # 原子保存：先写临时文件，成功后再替换，避免写一半崩溃损坏源表
    import shutil, tempfile
    tmp_fd, tmp_path = tempfile.mkstemp(suffix=".xls", dir=str(XLS_PATH.parent))
    os.close(tmp_fd)
    try:
        wb.save(tmp_path)
        shutil.copy2(str(XLS_PATH), str(XLS_PATH) + ".bak")  # 留一份备份
        os.replace(tmp_path, str(XLS_PATH))                  # 原子替换
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise
    return n


def load_env() -> None:
    """从 ms-deploy/.env 加载 OPS_DB_* 连接串（不打印其值）。"""
    env_path = MS_DEPLOY / ".env"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


def get_conn():
    import psycopg2
    dsn = os.environ.get("OPS_DB_WRITE_DSN") or os.environ.get("OPS_DB_DSN")
    if not dsn:
        sys.exit("错误：未找到 OPS_DB_WRITE_DSN / OPS_DB_DSN（检查 ms-deploy/.env）")
    return psycopg2.connect(dsn)


def ip_to_asset_id(ip: str) -> str:
    return ASSET_ID_PREFIX + ip.replace(".", "-")


def upsert(cur, ip: str, fields: dict) -> None:
    """把一条 IP upsert 进 assets 与 ip_inventory；只更新给出的非空字段。"""
    asset_id = ip_to_asset_id(ip)

    # ---- assets（值班视图）----
    # name/type 是 NOT NULL：插入时用兜底值，但只有显式给 --model/--type 才更新，避免占位覆盖真实值
    display_name = fields.get("model") or fields.get("form_factor") or ip
    a_base = {"id": asset_id, "ip": ip, "name": display_name, "type": fields.get("type") or "other"}
    a_field_map = {"model": "name", "type": "type", "vendor": "vendor", "env": "room",
                   "owner": "user_name", "host": "host_sn"}
    a_provided = {dst: fields[src] for src, dst in a_field_map.items() if fields.get(src)}
    _upsert(cur, "assets", "id", a_base, a_provided, touch_last_change=True)

    # ---- ip_inventory（审计明细）----
    i_base = {"ip": ip}
    i_field_map = {"model": "model", "form_factor": "form_factor", "room": "room",
                   "user_name": "user_name", "mac": "mac", "disk_sn": "disk_sn",
                   "host_sn": "host_sn", "asset_tag": "asset_tag", "department": "department",
                   "notes": "notes", "os_license": "os_license",
                   "purchase_date": "purchase_date", "info_tag": "info_tag"}
    i_provided = {dst: fields[src] for src, dst in i_field_map.items() if fields.get(src)}
    _upsert(cur, "ip_inventory", "ip", i_base, i_provided)


def _upsert(cur, table: str, conflict_col: str, base: dict, provided: dict,
            touch_last_change: bool = False) -> None:
    """通用 upsert（两步法，规避 ON CONFLICT 对整行 NOT NULL 的校验）：

    1) 库里已有该键 -> 只 UPDATE provided 给出的列（未给字段保持原值）
    2) 没有该键     -> INSERT base+provided（base 必须已含所有 NOT NULL 列的兜底值）

    这样更新时不因未给字段为 NULL 而触发整行非空约束。
    """
    key_val = base[conflict_col]
    cur.execute(f"SELECT 1 FROM {table} WHERE {conflict_col}=%s", (key_val,))
    exists = cur.fetchone() is not None

    if exists:
        if provided:
            set_parts = [f"{c}=%s" for c in provided]
            if touch_last_change:
                set_parts.append("last_change=now()")
            params = list(provided.values()) + [key_val]
            cur.execute(f"UPDATE {table} SET {', '.join(set_parts)} "
                        f"WHERE {conflict_col}=%s", params)
    else:
        all_cols = {**base, **provided}
        collist = ", ".join(all_cols)
        placeholders = ", ".join("%s" for _ in all_cols)
        cur.execute(f"INSERT INTO {table} ({collist}) VALUES ({placeholders})",
                    list(all_cols.values()))


def show(cur, ip: str) -> None:
    cur.execute("SELECT id,name,type,ip,vendor,env,owner FROM assets WHERE id=%s", (ip_to_asset_id(ip),))
    a = cur.fetchone()
    cur.execute("SELECT ip,model,form_factor,room,user_name,mac,host_sn,asset_tag,department FROM ip_inventory WHERE ip=%s", (ip,))
    inv = cur.fetchone()
    print(f"\n=== {ip} 在库状态 ===")
    print("assets       :", a if a else "(不在 assets，值班视图不可见)")
    print("ip_inventory :", inv if inv else "(不在 ip_inventory)")


def main() -> int:
    load_env()
    p = argparse.ArgumentParser(description="单条 IP 增量同步进 ops_center")
    p.add_argument("ip", nargs="?", help="IP 地址，如 10.241.17.161")
    p.add_argument("--model", help="设备型号")
    p.add_argument("--type", dest="typ", help="类型 server/printer/workstation/switch/router/other")
    p.add_argument("--vendor", help="厂商")
    p.add_argument("--room", help="所在房间")
    p.add_argument("--user", dest="user", help="使用人员")
    p.add_argument("--mac", help="MAC 地址")
    p.add_argument("--host", dest="host", help="主机编号")
    p.add_argument("--disk", dest="disk", help="硬盘编号")
    p.add_argument("--asset-tag", dest="asset_tag", help="固定资产编号")
    p.add_argument("--department", help="部门/用途")
    p.add_argument("--form-factor", dest="form_factor", help="设备形态：台式机/笔记本/服务器")
    p.add_argument("--notes", help="备注")
    p.add_argument("--remove", action="store_true", help="从 assets 下线（inventory 保留审计）")
    p.add_argument("--list", dest="list_ip", help="只查某 IP 在库状态，不修改")
    args = p.parse_args()

    target = args.list_ip or args.ip
    if not target:
        p.print_help()
        return 1

    conn = get_conn()
    try:
        with conn.cursor() as cur:
            if args.list_ip:
                show(cur, target)
                return 0
            if args.remove:
                cur.execute("DELETE FROM assets WHERE id=%s", (ip_to_asset_id(target),))
                print(f"已从 assets 下线 {target}（ip_inventory 保留审计记录）")
                show(cur, target)
                conn.commit()
                return 0
            fields = {k: v for k, v in {
                "model": args.model, "type": args.typ, "vendor": args.vendor,
                "room": args.room, "user_name": args.user, "mac": args.mac,
                "host_sn": args.host, "disk_sn": args.disk, "asset_tag": args.asset_tag,
                "department": args.department, "form_factor": args.form_factor,
                "notes": args.notes,
            }.items() if v}
            upsert(cur, target, fields)
            conn.commit()
            print(f"已同步 {target}（upsert {len(fields)} 个字段）")
            # DB 已落库，再回写 .xls 源表，保持两处一致
            n_xls = writeback_xls(target, fields)
            if n_xls:
                print(f"已回写 .xls {n_xls} 个单元格（{XLS_SHEET} 第 {ip_to_row(target)} 行）")
            show(cur, target)
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
