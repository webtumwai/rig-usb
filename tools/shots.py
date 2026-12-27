"""ถ่ายภาพหน้าเว็บ Rig Dashboard ที่รันอยู่ในเครื่องจำลอง ให้ Claude ตรวจด้วยตา
   python3 tools/shots.py http://127.0.0.1:18080 out/shots
"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

url, out = sys.argv[1], Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
with sync_playwright() as p:
    b = p.chromium.launch()
    for label, vp in (("desktop", {"width": 1366, "height": 900}), ("phone", {"width": 390, "height": 844})):
        ctx = b.new_context(viewport=vp, http_credentials={"username": "x", "password": "citest"},
                            device_scale_factor=1, locale="th-TH")
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(url + "/", wait_until="networkidle")
        page.wait_for_timeout(2500)
        page.screenshot(path=str(out / f"{label}-overview.png"), full_page=True)
        for tab in ("farm", "oc", "wd", "settings", "fs"):
            page.click(f'#tabs button[data-tab="{tab}"]')
            page.wait_for_timeout(1500)
            page.screenshot(path=str(out / f"{label}-{tab}.png"), full_page=True)
        (out / f"{label}-errors.txt").write_text("\n".join(errors) or "no JS errors")
        print(label, "JS errors:", errors or "none")
        ctx.close()
    b.close()
