"""把 ops-center 现有 CSV 演示数据生成 SQL 导入文件（seed.sql）。

只依赖标准库 csv，不依赖 psycopg——生成纯 SQL，psql 执行即可。
用法：
  python make_seed.py            # 读 ../data/inbox/*.csv，写 seed.sql
  python make_seed.py --out 某路径
"""
from __future__ import annotations
import csv, os, sys
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent          # ops-center/db
INBOX = BASE.parent / "data" / "inbox"          # ops-center/data/inbox

# CSV -> 表、字段顺序（与 schema.sql 一致）
TABLES = {
    "assets.csv":  ("assets",  ["id","name","type","ip","host","port","owner","vendor","env","criticality","expires","last_change"]),
    "alerts.csv":  ("alerts",  ["id","time","host","service","severity","title","message"]),
    "backups.csv": ("backups", ["id","name","type","host","path","schedule","last_success","target","env","owner","criticality"]),
}

# 需按时间解析（CSV 是 ISO 文本，导入转 timestamp）
TIME_COLS = {"time", "last_success", "expires", "last_change"}


def sql_literal(col: str, val: str | None) -> str:
    """把 CSV 单元格转成 SQL 字面量。空 -> NULL；时间列转 timestamp。"""
    val = (val or "").strip()
    if val == "":
        return "NULL"
    if col in TIME_COLS:
        try:
            dt = datetime.fromisoformat(val)
            s = dt.strftime("%Y-%m-%d %H:%M:%S")
            # 带时区才追加偏移（如 +08），无时区按库默认时区处理
            if dt.tzinfo is not None:
                s += dt.strftime("%z")[:-2]   # +0800 -> +08
            return "'" + s + "'::timestamptz"
        except ValueError:
            return "'" + val.replace("'", "''") + "'"
    # 数字列
    if col == "port":
        return val if val.isdigit() else "NULL"
    return "'" + val.replace("'", "''") + "'"


def main() -> int:
    out_path = BASE / "seed.sql"
    lines = [
        "-- 自动生成：把现有 CSV 演示数据灌入 ops_center 库",
        "-- 重新生成：python make_seed.py",
        "BEGIN;",
    ]
    total = 0
    for csv_name, (table, cols) in TABLES.items():
        src = INBOX / csv_name
        if not src.exists():
            print(f"[警告] 缺 {src}，跳过 {table}")
            continue
        lines.append(f"\n-- {table} <- {csv_name}")
        lines.append(f"TRUNCATE {table};")
        with open(src, encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
        for r in rows:
            vals = ", ".join(sql_literal(c, r.get(c)) for c in cols)
            collist = ", ".join(cols)
            lines.append(f"INSERT INTO {table} ({collist}) VALUES ({vals});")
        total += len(rows)
        print(f"  {table}: {len(rows)} 行")
    lines.append("\nCOMMIT;")
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\n已生成 {out_path}（共 {total} 行）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
