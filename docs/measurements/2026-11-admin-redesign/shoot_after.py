"""Screenshots every page of a running preview.py (port 8799) into after-*.png.
Rerun: uv run --no-project --with playwright python docs/measurements/2026-11-admin-redesign/shoot_after.py
"""
import sys
from playwright.sync_api import sync_playwright
import pathlib
S = str(pathlib.Path(__file__).parent) + "/after-"
base = "http://127.0.0.1:8799/"
jobs = [("live", 1440, 900, False), ("experiment", 1440, 900, True), ("notebook", 1440, 900, False), ("runs", 1440, 900, False),
        ("prompts", 1440, 900, False), ("events", 1440, 900, False), ("progress", 1440, 900, True),
        ("live", 390, 844, False), ("live", 390, 844, "full"), ("steer", 390, 844, False), ("experiment", 390, 844, "full")]
with sync_playwright() as p:
    b = p.chromium.launch(channel="chrome")
    for page, w, h, full in jobs:
        ctx = b.new_context(viewport={"width": w, "height": h}, device_scale_factor=2 if w < 800 else 1)
        pg = ctx.new_page()
        errs = []
        pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto(base + "#/" + page); pg.wait_for_timeout(4000)
        if full == "full":
            pg.add_style_tag(content=".tabbar{position:absolute}")
        sw = pg.evaluate("document.documentElement.scrollWidth")
        name = f"{page}-{w}{'-full' if full == 'full' else ''}.png"
        pg.screenshot(path=S + name, full_page=bool(full))
        print(name, "scrollWidth", sw, "errors", errs[:3])
        ctx.close()
    b.close()
