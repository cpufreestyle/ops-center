# -*- coding: utf-8 -*-
"""补拍首屏视口截图（非整页长图），更适合做推文头图。
运行: python take_screens_viewport.py  → 产物 screenshots/viewport/
"""
import os, asyncio
from playwright.async_api import async_playwright

BASE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(BASE, "screenshots", "viewport")
URL = "http://127.0.0.1:8893/"
os.makedirs(OUT, exist_ok=True)
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
if not os.path.exists(CHROME):
    CHROME = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"

# 首屏页: (data-tab, 文件名) —— 只截视口，不整页
SHOTS = [
    (None,       "A_主界面_首屏"),   # 发现页首屏
    ("metrics",  "B_主机监控_首屏"),
    ("chat",     "C_小浣熊_首屏"),
    ("handover", "D_交接班_首屏"),
]

async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path=CHROME, headless=True)
        pg = await b.new_page(viewport={"width": 1600, "height": 1000}, device_scale_factor=2)
        await pg.goto(URL, wait_until="networkidle", timeout=25000)
        await pg.wait_for_timeout(1800)
        # A 主界面首屏
        await pg.screenshot(path=os.path.join(OUT, "A_主界面_首屏.png"))
        print("OK A_主界面_首屏")
        for tab, name in SHOTS[1:]:
            try:
                await pg.click(f'.tab[data-tab="{tab}"]')
                await pg.wait_for_timeout(1200)
                if tab == "chat":
                    # 小浣熊：真实发一条问题并等回答
                    await pg.fill("#chatInput", "证书快到期了吗")
                    await pg.click("#chatSend")
                    await pg.wait_for_function(
                        "document.querySelector('#chatSend').textContent === '发送'",
                        timeout=30000)
                    await pg.wait_for_timeout(800)
                await pg.screenshot(path=os.path.join(OUT, f"{name}.png"))
                print(f"OK {name}")
            except Exception as e:
                print(f"FAIL {name}: {e}")
        await b.close()

asyncio.run(main())
print("DONE")