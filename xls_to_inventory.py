"""把 IP 地址表（202209 sheet）全部行生成为 ip_inventory 明细表 seed SQL。

与 xls_to_assets.py 的分工：
  - xls_to_assets.py  -> assets（值班视图，只取有设备型号的行、喂规则引擎）
  - xls_to_inventory.py -> ip_inventory（审计明细，保留 IP 表原始 12 列、全量 IP）

用法：
  python xls_to_inventory.py                 # 生成 ops-center/db/seed_inventory.sql
  python xls_to_inventory.py --preview       # 只预览统计，不写文件
生成后执行：psql -U postgres -d ops_center -f seed_inventory.sql
"""
from __future__ import annotations
import sys
from pathlib import Path
import xlrd

XLS_PATH = Path(__file__).parent / "20221010 IP地址（已更新）.xls"
OUT_PATH = Path(__file__).parent / "ops-center" / "db" / "seed_inventory.sql"

# IP 表列索引（202209 sheet）—— 含无表头但有数据的列
COL_IP        = 0    # IP号
COL_FORM      = 1    # (无表头) 设备形态：台式机/笔记本
COL_PURCHASE  = 2    # 购入日期
COL_MODEL     = 3    # 设备型号
COL_ASSET_TAG = 4    # 固定资产编号
COL_INFO_TAG  = 5    # 信息委编号
COL_ROOM      = 6    # 所在房间
COL_USER      = 7    # 人员
COL_MAC       = 8    # MAC 地址
COL_DISK      = 9    # 硬盘编号
COL_HOST      = 10   # 主机编号
COL_OS        = 11   # (无表头) 系统授权：正版win7/非正版
COL_DEPT      = 12   # (无表头) 部门/用途
COL_NOTES     = 13   # (无表头) 备注

# (列索引, 目标字段名)
FIELDS = [
    (COL_IP, "ip"), (COL_FORM, "form_factor"), (COL_PURCHASE, "purchase_date"),
    (COL_MODEL, "model"), (COL_ASSET_TAG, "asset_tag"), (COL_INFO_TAG, "info_tag"),
    (COL_ROOM, "room"), (COL_USER, "user_name"), (COL_MAC, "mac"),
    (COL_DISK, "disk_sn"), (COL_HOST, "host_sn"), (COL_OS, "os_license"),
    (COL_DEPT, "department"), (COL_NOTES, "notes"),
]


def clean(v) -> str:
    """清洗单元格：去空白；纯数字房间 101.0 -> 101；单引号转义。"""
    s = str(v).strip()
    if s.endswith(".0") and s[:-2].isdigit():
        s = s[:-2]
    return s.replace("'", "''").replace("\xa0", " ").strip()


def sql_literal(val: str) -> str:
    return "NULL" if val == "" else "'" + val + "'"


def extract_rows(xls_path: Path) -> list[dict]:
    wb = xlrd.open_workbook(str(xls_path))
    ws = wb.sheet_by_name("202209")
    rows = []
    for r in range(1, ws.nrows):
        ip = str(ws.cell_value(r, COL_IP)).strip()
        if not ip.startswith("10."):
            continue
        rec = {field: clean(ws.cell_value(r, col)) for col, field in FIELDS}
        rows.append(rec)
    return rows


def main() -> int:
    preview = "--preview" in sys.argv
    rows = extract_rows(XLS_PATH)

    filled = lambda key: sum(1 for r in rows if r[key])
    print(f"从 {XLS_PATH.name} 读取 {len(rows)} 个 IP（全量，不限是否有设备型号）")
    print("各字段非空计数：")
    for _, field in FIELDS:
        print(f"  {field:<14} {filled(field):>3}")

    if preview:
        print("\n[预览模式，不写文件]")
        return 0

    cols = [f for _, f in FIELDS]
    lines = [
        "-- 自动生成：IP 地址表 202209 sheet -> ip_inventory 明细表（全量 IP，保留原始 12 列）",
        "-- 重新生成：python xls_to_inventory.py",
        "BEGIN;",
        "TRUNCATE ip_inventory;",
    ]
    for r in rows:
        vals = ", ".join(sql_literal(r[f]) for f in cols)
        lines.append(f"INSERT INTO ip_inventory ({', '.join(cols)}) VALUES ({vals});")
    lines.append("COMMIT;")
    OUT_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\n已生成 {OUT_PATH}（{len(rows)} 行 INSERT）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
