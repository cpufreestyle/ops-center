# -*- coding: utf-8 -*-
"""值班台真实界面截图：逐页签截真实数据界面，小浣熊页真实发送一条问题。
运行: python take_screens.py
产物目录: 同目录 screenshots/
"""
import os, sys, asyncio
from playwright.async_api import async_playwright

BASE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(BASE, "screenshots")
URL = "http://127.0.0.1:8893/"
os.makedirs(OUT, exist_ok=True)

# 页签: (data-tab值, 文件名)
TABS = [
    ("findings", "02_发现"),
    ("alerts",   "03_告警"),
    ("backups",  "04_备份"),
    ("assets",   "05_资产台账"),
    ("metrics",  "06_主机监控"),
    ("handover", "07_交接班"),
    ("tools",    "08_本地工具"),
]

async def shot_tab(pg, tab, name):
    await pg.click(f'.tab[data-tab="{tab}"]')
    await pg.wait_for_timeout(1200)
    await pg.screenshot(path=os.path.join(OUT, f"{name}.png"), full_page=True)
    print(f"OK {name}")

CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
if not os.path.exists(CHROME):
    CHROME = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"

async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path=CHROME, headless=True)
        pg = await b.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=2)
        await pg.goto(URL, wait_until="networkidle", timeout=25000)
        await pg.wait_for_timeout(1800)
        await pg.screenshot(path=os.path.join(OUT, "01_主界面_发现.png"), full_page=True)
        print("OK 01_主界面_发现")
        for tab, name in TABS:
            try:
                await shot_tab(pg, tab, name)
            except Exception as e:
                print(f"FAIL {name}: {e}")
        # 小浣熊对话: 真实发一条问题并等回答
        try:
            await pg.click('.tab[data-tab="chat"]')
            await pg.wait_for_timeout(600)
            await pg.fill("#chatInput", "证书快到期了吗")
            await pg.click("#chatSend")
            # 等回答渲染（思考中→回复出现）
            await pg.wait_for_function(
                "document.querySelector('#chatSend').textContent === '发送'",
                timeout=30000)
            await pg.wait_for_timeout(800)
            await pg.screenshot(path=os.path.join(OUT, "09_小浣熊对话_证书.png"), full_page=True)
            print("OK 09_小浣熊对话_证书")
        except Exception as e:
            print(f"FAIL 小浣熊对话: {e}")
        await b.close()

asyncio.run(main())
print("DONE")