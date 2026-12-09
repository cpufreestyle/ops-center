"""把 IP 地址表（202209 sheet）里填了设备型号的行转成 assets.csv。

用法：
  python xls_to_assets.py                          # 追加到 ops-center/data/inbox/assets.csv
  python xls_to_assets.py --out 某路径              # 输出到指定路径
  python xls_to_assets.py --preview                # 只预览，不写文件
"""
from __future__ import annotations
import csv, sys
from pathlib import Path
import xlrd

XLS_PATH = Path(__file__).parent / "20221010 IP地址（已更新）.xls"
OVERRIDES_PATH = Path(__file__).parent / "overrides.json"
DEFAULT_OUT = Path(__file__).parent / "ops-center" / "data" / "inbox" / "assets.csv"

# IP 表列索引（202209 sheet）
COL_IP = 0        # IP号
COL_MODEL = 3     # 设备型号
COL_ROOM = 6      # 所在房间
COL_USER = 7      # 人员
COL_HOST = 10     # 主机编号


def ip_to_id(ip: str) -> str:
    """把 IP 转成 asset id：10.241.17.157 -> ip-10-241-17-157"""
    return "ip-" + ip.replace(".", "-")


def guess_type(model: str) -> str:
    """根据设备型号关键词猜 type（数据驱动，规则表见 TYPE_RULES）。"""
    m = model.lower()
    for keywords, typ in TYPE_RULES:
        for kw in keywords:
            if kw in m or kw in model:
                return typ
    return "other"


# 类型关键词 -> type（按出现顺序匹配，先特例后通用）
# 说明：国产台式机品牌线（浪潮英政/联想开天/东海/宝德）原表型号名不含"台式机"字样，
#       需按品牌线归类；一体机/复合机是打印设备。
TYPE_RULES = [
    # 打印设备（先于通用，避免被其他规则吞掉）
    (("打印机", "print", "kyocera", "taskalfa", "复合机", "一体机", "柯尼卡", "夏普"), "printer"),
    # 服务器
    (("服务器",), "server"),
    # 台式机 / 工作站（含国产台式机品牌线）
    (("台式机", "think", "电脑", "笔记本", "laptop",
      "英政", "开天", "联想国产", "东海", "宝德", "pt620", "ce3000"), "workstation"),
    # 网络设备
    (("交换机", "switch"), "switch"),
    (("路由", "router"), "router"),
]


# 厂商关键词 -> 标准厂商名（按出现顺序匹配，先特例后通用）
VENDOR_RULES = [
    (("联想", "think center", "lenovo"), "联想"),
    (("浪潮", "inspur"), "浪潮"),
    (("东海",), "东海"),
    (("宝德", "powerleader"), "宝德"),
    (("利盟", "lexmark"), "利盟"),
    (("京瓷", "kyocera", "taskalfa"), "京瓷"),
    (("柯尼卡", "konica"), "柯尼卡"),
    (("夏普", "sharp"), "夏普"),
    (("华为", "huawei"), "华为"),
    (("戴尔", "dell"), "戴尔"),
    (("惠普", "hp", "hewlett"), "惠普"),
]


def guess_vendor(model: str) -> str:
    """从设备型号关键词推断厂商；推断不出返回空串。"""
    m = model.lower()
    for keywords, vendor in VENDOR_RULES:
        for kw in keywords:
            if kw in m:
                return vendor
    return ""


def clean_room(room: str) -> str:
    """清洗房间名：Excel 把纯数字房间存成 101.0，去掉尾部 .0。"""
    if room.endswith(".0"):
        head = room[:-2]
        if head.isdigit():
            return head
    return room


def load_overrides(path: Path) -> dict:
    """加载 overrides.json（人工兜底覆盖），返回 {ip: {字段: 值}}；文件缺失返回空。"""
    if not path.exists():
        return {}
    import json
    data = json.loads(path.read_text(encoding="utf-8"))
    return data.get("overrides", {})


def extract_rows(xls_path: Path, overrides: dict | None = None) -> list[dict]:
    overrides = overrides or {}
    """从 xls 提取有设备型号的行。"""
    wb = xlrd.open_workbook(str(xls_path))
    ws = wb.sheet_by_name("202209")

    rows = []
    for r in range(1, ws.nrows):
        ip = str(ws.cell_value(r, COL_IP)).strip()
        model = str(ws.cell_value(r, COL_MODEL)).strip()
        if not model:  # 只取填了设备型号的行
            continue
        if not ip or not ip.startswith("10."):
            continue

        room = clean_room(str(ws.cell_value(r, COL_ROOM)).strip())
        user = str(ws.cell_value(r, COL_USER)).strip()
        host = str(ws.cell_value(r, COL_HOST)).strip()

        rows.append({
            "id": ip_to_id(ip),
            "name": model,
            "type": guess_type(model),
            "ip": ip,
            "host": host,
            "port": "",
            "owner": user,
            "vendor": guess_vendor(model),  # 从设备型号推断厂商
            "env": room,
            "criticality": "",
            "expires": "",
            "last_change": "",
        })
        # 人工兜底覆盖：overrides.json 里该 IP 指定的字段优先于自动推断
        for key, val in overrides.get(ip, {}).items():
            if key == "comment" or not isinstance(val, str):
                continue
            rows[-1][key] = val
    return rows


def main() -> int:
    preview = "--preview" in sys.argv
    out_path = DEFAULT_OUT
    if "--out" in sys.argv:
        idx = sys.argv.index("--out")
        out_path = Path(sys.argv[idx + 1])

    rows = extract_rows(XLS_PATH, load_overrides(OVERRIDES_PATH))
    print(f"从 {XLS_PATH.name} 提取到 {len(rows)} 条设备记录（含 overrides 覆盖）：")
    for r in rows:
        print(f"  {r['ip']:<16} {r['name']:<32} type={r['type']:<12} owner={r['owner']} env={r['env']}")

    if preview:
        print("\n[预览模式，不写文件]")
        return 0

    if not rows:
        print("无数据可写入。")
        return 1

    # 追加到现有 assets.csv
    out_path.parent.mkdir(parents=True, exist_ok=True)
    file_exists = out_path.exists()

    with out_path.open("a" if file_exists else "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["id","name","type","ip","host","port","owner","vendor","env","criticality","expires","last_change"])
        if not file_exists:
            w.writeheader()
        for r in rows:
            w.writerow(r)

    print(f"\n已追加 {len(rows)} 行到 {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
