"""Renders the mockups to PNG with the installed Chrome.
Rerun: uv run --no-project --with playwright python docs/measurements/2026-11-admin-redesign/render.py
"""
import pathlib
from playwright.sync_api import sync_playwright
HERE = pathlib.Path(__file__).parent
JOBS = [("a.html", 1440, 900, True), ("a.html", 390, 844, True),
        ("b-live.html", 1440, 900, False), ("b-live.html", 390, 844, False), ("b-live.html", 390, 844, "full"),
        ("b-experiment.html", 1440, 900, True), ("b-experiment.html", 390, 844, False), ("b-experiment.html", 390, 844, "full")]
with sync_playwright() as p:
    b = p.chromium.launch(channel="chrome")
    for name, w, h, full in JOBS:
        pg = b.new_page(viewport={"width": w, "height": h}, device_scale_factor=2 if w < 800 else 1)
        pg.goto((HERE / name).as_uri()); pg.wait_for_timeout(300)
        sw = pg.evaluate("document.documentElement.scrollWidth")
        out = HERE / f"{name[:-5]}-{w}{'-full' if full == 'full' else ''}.png"
        if full == "full":  # a fixed bar would be painted at the first screen's bottom; pin it to the page end
            pg.add_style_tag(content=".tabbar{position:absolute}")
        pg.screenshot(path=out, full_page=bool(full))
        print(out.name, "scrollWidth", sw, "height", pg.evaluate("document.documentElement.scrollHeight"))
        pg.close()
    b.close()
