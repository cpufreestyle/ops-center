"""字段补录工具 —— 生成模板 / 回填库 + .xls，消除空字段缺口。

与 sync_ip.py 分工：
  sync_ip.py    -> 值班中临时报备/更新**单条** IP
  backfill.py   -> **批量**补录已知设备的缺失字段（购入日期/信息委编号/vendor 等）

两种用法：
  1) 生成模板（不碰库、不碰 .xls）：
       python backfill.py --template
     -> 写出 backfill_template.csv，按提示填真实值，留空的列不改动。

  2) 回填（读填好的 CSV，逐行 upsert 库 + 回写 .xls）：
       python backfill.py --apply backfill_template.csv

模板列（与 sync_ip 字段同名，留空=不修改）：
  ip, purchase_date, info_tag, vendor, asset_tag, model,
  room, user_name, mac, disk_sn, host_sn, os_license, department, notes

安全约束：
  - 只处理 CSV 里出现的 ip 行；没有的 IP 不碰。
  - 空 cell 一律跳过，不会用空值覆盖库里已有值。
  - 库用可写账号（OPS_DB_WRITE_DSN），只读账号无权写。
  - 回填成功后同步回写 .xls（行号=IP末位），保持两处一致。
"""
from __future__ import annotations
import argparse, csv, os, sys
from pathlib import Path

MS_DEPLOY = Path(__file__).parent / "ops-center" / "ms-deploy"
sys.path.insert(0, str(MS_DEPLOY))

# 复用 sync_ip 的连接 / 回写逻辑，避免重复实现
import sync_ip as S

TEMPLATE_PATH = Path(__file__).parent / "backfill_template.csv"

# 模板列顺序（ip 必填在最前，其余为可补字段）
TEMPLATE_COLS = [
    "ip", "purchase_date", "info_tag", "vendor", "asset_tag", "model",
    "room", "user_name", "mac", "disk_sn", "host_sn", "os_license",
    "department", "notes",
]

# 这些列 .xls 有对应物理列，回写时能落到单元格；其余仅入库存
XLS_WRITABLE = set(S.XLS_COL.keys())  # form_factor/asset_tag/model/room/user_name/mac/disk_sn/host_sn/os_license/department/notes


def load_env() -> None:
    S.load_env()


def get_conn():
    return S.get_conn()


def build_template(conn) -> None:
    """导出待补录清单：以 ip_inventory 有设备的行（有型号）为基准，预填已知值。"""
    cur = conn.cursor()
    # 取所有有型号（视为真实设备）的 inventory 行 + join assets 拿 vendor
    cur.execute(
        """
        SELECT i.ip, i.purchase_date, i.info_tag, coalesce(a.vendor,'') AS vendor,
               i.asset_tag, i.model, i.room, i.user_name, i.mac,
               i.disk_sn, i.host_sn, i.os_license, i.department, i.notes
        FROM ip_inventory i
        LEFT JOIN assets a ON a.ip = i.ip
        WHERE coalesce(i.model,'') <> ''
        ORDER BY i.ip
        """
    )
    rows = cur.fetchall()
    known = [TEMPLATE_COLS] + [list(r) for r in rows]
    # 统计缺口
    idx = {c: n for n, c in enumerate(TEMPLATE_COLS)}
    n = len(rows)
    gap = {c: sum(1 for r in known[1:] if not str(r[idx[c]] or "").strip())
           for c in TEMPLATE_COLS if c != "ip"}
    with open(TEMPLATE_PATH, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        for r in known:
            w.writerow(["" if v is None else v for v in r])
    print(f"已生成模板 {TEMPLATE_PATH.name}（{n} 台有型号设备）")
    print("\n各字段空缺数（留空=回填时跳过，不覆盖）：")
    for c, g in gap.items():
        print(f"  {c:<14}: {g}/{n} 空")
    print("\n下一步：用 Excel/WPS 打开，只填真实值，留空列不会改动；填完执行：")
    print(f"  python backfill.py --apply {TEMPLATE_PATH.name}")


def apply_csv(conn, csv_path: str) -> int:
    """逐行 upsert 库 + 回写 .xls；空 cell 跳过。"""
    path = Path(csv_path)
    if not path.exists():
        sys.exit(f"错误：找不到 {csv_path}")
    cur = conn.cursor()
    applied = skipped = 0
    with open(path, encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames or "ip" not in reader.fieldnames:
            sys.exit("错误：CSV 缺少 ip 列")
        for row in reader:
            ip = (row.get("ip") or "").strip()
            if not ip:
                continue
            fields = {}
            for col in TEMPLATE_COLS:
                if col == "ip":
                    continue
                v = (row.get(col) or "").strip()
                if v:
                    fields[col] = v
            if not fields:
                skipped += 1
                continue
            S.upsert(cur, ip, fields)
            conn.commit()
            n_xls = S.writeback_xls(ip, fields)
            tag = f"，回写 .xls {n_xls} 单元格" if n_xls else ""
            print(f"  [OK] {ip} 补录 {len(fields)} 字段{tag}")
            applied += 1
    print(f"\n完成：回填 {applied} 行，跳过 {skipped} 行（无有效字段）")
    return applied


def main() -> int:
    load_env()
    p = argparse.ArgumentParser(description="批量补录空字段（库 + .xls）")
    p.add_argument("--template", action="store_true", help="生成待补录模板 CSV")
    p.add_argument("--apply", dest="apply_csv", metavar="CSV", help="读填好的 CSV 回填")
    args = p.parse_args()

    if not args.template and not args.apply_csv:
        p.print_help()
        return 1

    conn = get_conn()
    try:
        if args.template:
            build_template(conn)
        if args.apply_csv:
            apply_csv(conn, args.apply_csv)
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
