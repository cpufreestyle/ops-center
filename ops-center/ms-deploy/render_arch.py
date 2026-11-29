# -*- coding: utf-8 -*-
"""把 architecture.html 渲染为 PNG 架构图。运行: python render_arch.py"""
import os, asyncio
from playwright.async_api import async_playwright

BASE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(BASE, "architecture.html")
OUT = os.path.join(BASE, "screenshots", "00_架构图_数据流.png")
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
if not os.path.exists(CHROME):
    CHROME = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"

async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path=CHROME, headless=True)
        pg = await b.new_page(viewport={"width": 1680, "height": 760}, device_scale_factor=2)
        await pg.goto("file:///" + SRC.replace("\\", "/"), wait_until="networkidle")
        await pg.wait_for_timeout(600)
        el = await pg.query_selector(".canvas")
        await el.screenshot(path=OUT)
        await b.close()
    print("OK", OUT)

asyncio.run(main())