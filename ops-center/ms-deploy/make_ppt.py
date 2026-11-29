"""运维交接班汇报 PPT 生成器。

从 build_state() 的真实数据（发现/告警/备份/资产/主机指标）生成一份 .pptx。
数字全部来自工具返回值，不手填、不编造；可选交给 magpie 大模型润色每页口播。

用法：
    C:/Python313/python.exe make_ppt.py                 # 生成默认输出
    C:/Python313/python.exe make_ppt.py --out foo.pptx
"""

from __future__ import annotations

import json
import os
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

CST = timezone(timedelta(hours=8))
BASE_DIR = Path(__file__).resolve().parent
DEFAULT_OUT = BASE_DIR / "data" / "交接班汇报.pptx"

SEV_CN = {"blocker": "阻断", "warning": "警告", "info": "提示"}
SRC_CN = {"alert": "告警", "backup": "备份", "asset": "资产",
          "host": "主机", "finding": "规则"}


def _load_dotenv() -> None:
    env_file = BASE_DIR / ".env"
    if not env_file.exists():
        return
    try:
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip().strip('"').strip("'")
            if k and k not in os.environ:
                os.environ[k] = v
    except Exception:
        pass


_load_dotenv()


def _llm_narrate(page_title: str, bullets: list[str]) -> str | None:
    """可选：让 magpie 把要点组织成一句口播。失败返回 None（降级为空）。"""
    base = os.environ.get("OPS_LLM_BASE_URL")
    if not base:
        return None
    try:
        payload = {
            "model": os.environ.get("OPS_LLM_MODEL", "gpt-4o-mini"),
            "messages": [
                {"role": "system", "content":
                    "你是运维值班汇报助手。把给定要点浓缩成一句不超过 40 字的中文口播，"
                    "先结论后依据，不编造数字。只输出这一句话。"},
                {"role": "user", "content": f"页标题：{page_title}\n要点：\n" + "\n".join(bullets)},
            ],
            "temperature": 0.2,
            "max_tokens": 120,
        }
        req = urllib.request.Request(
            base.rstrip("/") + "/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        key = os.environ.get("OPS_LLM_API_KEY")
        if key:
            req.add_header("Authorization", f"Bearer {key}")
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        text = (data["choices"][0]["message"].get("content") or "").strip()
        return text or None
    except Exception:
        return None


# ---- 页面数据构建（全部来自真实 state） --------------------------------------

def build_slides(state: dict, use_llm: bool = True) -> list[dict]:
    """把真实 state 整理成 PPT 页面。每页：title / bullets / narration。"""
    c = state["counts"]
    gen = state["generated_at"][:16].replace("T", " ")
    slides: list[dict] = []

    # 1) 封面
    slides.append({
        "title": "运维交接班汇报",
        "bullets": [
            f"参考时：{gen}",
            f"数据源：{state['source']}",
            f"阻断 {c['blocker']} · 警告 {c['warning']} · 提示 {c['info']}",
        ],
        "kind": "cover",
    })

    # 2) 总体概况
    a, b, al = state["assets"], state["backups"], state["alerts"]
    slides.append({
        "title": "值班概况",
        "bullets": [
            f"资产 {a['total']} 项，30 天内到期 {a['expiring']} 项",
            f"告警：原始 {al['raw']} → 合并 {al['merged']}",
            f"备份：正常 {b['ok']} / 警告 {b['warning']} / 阻断 {b['blocker']}",
        ],
        "kind": "bullets",
    })

    # 3) 阻断项（每条一页，最多 4 页）
    blockers = [f for f in state["findings"] if f["severity"] == "blocker"]
    for f in blockers[:4]:
        bullets = [
            f"级别：{SEV_CN.get(f['severity'], f['severity'])}　来源：{SRC_CN.get(f['source'], f['source'])}",
            f"详情：{f['detail'][:120]}",
            f"建议：{f['suggestion'][:120]}",
        ]
        if f.get("owner"):
            bullets.append(f"负责人：{f['owner']}")
        slides.append({"title": f"[{f['id']}] {f['title'][:40]}",
                       "bullets": bullets, "kind": "finding"})

    # 4) 待观察（警告合并成一页）
    warns = [f for f in state["findings"] if f["severity"] == "warning"]
    if warns:
        slides.append({
            "title": f"待观察（警告 {len(warns)} 项）",
            "bullets": [f"[{f['id']}] {f['title'][:50]}" for f in warns[:6]],
            "kind": "bullets",
        })

    # 5) 主机指标
    metrics = state.get("metrics_list") or []
    if metrics:
        mlines = []
        for m in metrics[:4]:
            host = m.get("host", "")
            ip = m.get("ip", "")
            label = f"{host}({ip})" if ip and ip != "127.0.0.1" else host
            mlines.append(f"{label}：CPU {m.get('cpu_pct','?')}% · "
                          f"内存 {m.get('mem_used_pct','?')}%")
        slides.append({"title": "主机负载", "bullets": mlines, "kind": "bullets"})

    # 6) 口播（可选 LLM）
    if use_llm:
        for s in slides:
            if s["kind"] in ("bullets", "finding"):
                s["narration"] = _llm_narrate(s["title"], s["bullets"]) or ""

    return slides


def render_pptx(slides: list[dict], out: Path) -> Path:
    from pptx import Presentation
    from pptx.util import Inches, Pt
    from pptx.dml.color import RGBColor

    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    blank = prs.slide_layouts[6]
    DARK = RGBColor(0x0B, 0x0F, 0x1E)
    ACCENT = RGBColor(0x2F, 0x81, 0xF7)
    RED = RGBColor(0xF8, 0x51, 0x71)
    WHITE = RGBColor(0xFF, 0xFF, 0xFF)
    GREY = RGBColor(0x8B, 0x94, 0xA3)

    def _bg(slide, color):
        slide.background.fill.solid()
        slide.background.fill.fore_color.rgb = color

    for s in slides:
        slide = prs.slides.add_slide(blank)
        _bg(slide, DARK)
        is_cover = s.get("kind") == "cover"
        # 标题
        tb = slide.shapes.add_textbox(Inches(0.8), Inches(0.6), Inches(11.7), Inches(1.2))
        tf = tb.text_frame
        tf.word_wrap = True
        p = tf.paragraphs[0]
        p.text = s["title"]
        p.runs[0].font.size = Pt(40 if is_cover else 30)
        p.runs[0].font.bold = True
        p.runs[0].font.color.rgb = RED if (not is_cover and s["title"].startswith("[")
                                           and "阻断" in s["title"]) else ACCENT
        # 要点
        body = slide.shapes.add_textbox(Inches(0.9), Inches(2.0), Inches(11.5), Inches(4.4))
        btf = body.text_frame
        btf.word_wrap = True
        for i, line in enumerate(s["bullets"]):
            para = btf.paragraphs[0] if i == 0 else btf.add_paragraph()
            para.text = ("• " if not is_cover else "") + line
            para.runs[0].font.size = Pt(22 if is_cover else 18)
            para.runs[0].font.color.rgb = WHITE if is_cover else RGBColor(0xE6, 0xED, 0xF3)
            para.space_after = Pt(10)
        # 口播
        if s.get("narration"):
            nb = slide.shapes.add_textbox(Inches(0.9), Inches(6.4), Inches(11.5), Inches(0.9))
            nt = nb.text_frame
            nt.word_wrap = True
            nt.paragraphs[0].text = "口播：" + s["narration"]
            nt.paragraphs[0].runs[0].font.size = Pt(14)
            nt.paragraphs[0].runs[0].font.italic = True
            nt.paragraphs[0].runs[0].font.color.rgb = GREY

    out.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(out))
    return out


def main() -> int:
    import argparse
    import ops_center as oc
    parser = argparse.ArgumentParser(description="生成运维交接班汇报 PPT")
    parser.add_argument("--out", default=None, help="输出 .pptx 路径")
    parser.add_argument("--no-llm", action="store_true", help="不调用大模型润色口播")
    args = parser.parse_args()

    state = oc.build_state()
    slides = build_slides(state, use_llm=not args.no_llm)
    out = Path(args.out) if args.out else DEFAULT_OUT
    render_pptx(slides, out)
    print(f"已生成 {len(slides)} 页：{out}")
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
