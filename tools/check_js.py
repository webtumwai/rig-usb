"""ตรวจ syntax ของ web/app.js ด้วย Chromium (ไม่มี node) — รันก่อน deploy ทุกครั้ง · exit 1 ถ้าพัง
   python tools/check_js.py [web/app.js]
"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

path = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "web" / "app.js")
src = path.read_text(encoding="utf-8")
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page()
    pg.set_content("<html></html>")
    res = pg.evaluate("s => { try { new Function(s); return 'OK'; } catch (e) { return String(e); } }", src)
    b.close()
print(f"{path.name}: {res}")
sys.exit(0 if res == "OK" else 1)
