"""HiveOS-style dashboard — server หลัก (Python stdlib ล้วน ไม่ต้องติดตั้งเพิ่ม) · Windows และ Linux (แฟลชไดร์ฟ Rig USB)

รัน:  py -3 -m app.server         (Windows หรือดับเบิลคลิก start.bat)
      python3 -m app.server --no-browser   (Linux · บนแฟลชไดร์ฟ systemd เปิดให้เอง)
"""
from __future__ import annotations

import base64
import collections
import hmac
import json
import mimetypes
import os
import socket
import subprocess
import sys
import threading
import time
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from . import gpu as gpumod
from . import hiveconf, oc_presets, oc_task
from . import plat
from . import farmctl
from . import coins as coinsmod
from .farm import OFFLINE_AFTER as FARM_OFFLINE_AFTER, Farm
from .plat import USB, WINDOWS
from .miner import Miner, bus_key, clean_extra, migrate_flight_sheet, version_from_url

BASE = Path(__file__).resolve().parent.parent
WEB = BASE / "web"
HIVE = plat.HIVE
DATA = plat.DATA
DATA.mkdir(parents=True, exist_ok=True)
SETTINGS_FILE = DATA / "settings.json"
FS_FILE = DATA / "flightsheets.json"
WALLETS_FILE = DATA / "wallets.json"
OC_FILE = DATA / "oc_profiles.json"
OC_KEYS = ("CLOCK", "LCLOCK", "MEM", "LMEM", "FAN", "PLIMIT")
AUTOTEST_WARMUP = 45     # วินาที หลังตั้ง OC ก่อนเริ่มวัด
AUTOTEST_SECONDS = 240   # วินาทีที่วัดความเสถียร/hashrate
AUTOTEST_TEMP = 85       # °C ใช้เมื่อไม่ได้ตั้ง CRITICAL_TEMP
WAL = "%WAL%"  # ใน flight sheet: แทนด้วย address ของ wallet ที่เลือก (แบบ HiveOS)

UNITS = {"H": 1, "kH": 1e3, "MH": 1e6, "GH": 1e9}

# ---------- หน้าที่ของการ์ดแต่ละใบ (ขุด / AI / แบ่งเวลา) ----------
# mine = ขุดตลอด (Create-ai ไม่ใช้) · ai = ไว้รัน AI อย่างเดียว ไม่ขุด
# auto = แบ่งเวลา: ขุดตอน AI ว่าง · Create-ai เริ่มงาน → หยุดขุดทันที · AI ว่างครบ RESUME_DELAY → ขุดต่อ
ROLES = {"mine": "⛏️ ขุด", "ai": "🤖 AI", "auto": "🔁 แบ่งเวลา"}
ROLES_FILE = DATA / "gpu_roles.json"  # Create-ai อ่านไฟล์นี้ (แสดงเฉพาะการ์ด ai/auto ให้เลือก)
CREATE_AI = Path(os.environ.get("CREATE_AI_DIR", r"E:\TM_Code\Create-ai" if WINDOWS else "/nonexistent/create-ai"))
COMFY_QUEUE = "http://127.0.0.1:8188/queue"  # (เดิม · คงไว้ให้โค้ดอื่นที่อ้างถึง)
COMFY_PORTS = range(8188, 8196)  # ComfyUI ของ Create-ai: การ์ด N = พอร์ต 8188+N (รองรับสูงสุด 8 การ์ด)
JOB_STALE = 600  # วินาทีที่งาน Create-ai ไม่มีความคืบหน้าแล้วถือว่าค้าง (ปล่อยการ์ดให้ขุด)
IDENTIFY_SECONDS = 30   # ปุ่ม "หาการ์ดใบนี้": พัดลมใบนั้น 100% ใบอื่นช้าสุด นานเท่านี้แล้วคืนค่าเอง
FARM_SLOTS_FILE = DATA / "farm_slots.json"   # เครื่องแม่จำการ์ดของแต่ละเครื่องลูก {farm id: {bus: ชื่อรุ่น}} → ใบที่หายขึ้นแดง
SLOTS_FILE = DATA / "gpu_slots.json"   # ชื่อการ์ดตาม PCI bus ที่เคยเห็น → ใบที่หลุดยังขึ้นชื่อรุ่นในแผนผังหลังเปิดโปรแกรมใหม่
HEAT_MARGIN = 3        # °C ต่ำกว่า CRITICAL_TEMP: ใบไหนถึงตรงนี้ ลดไฟใบนั้นเอง (ไม่ต้องรอตัดทั้งเครื่อง)
HEAT_STEP = 10         # วัตต์ที่ลดต่อครั้ง · ห่างกันอย่างน้อย HEAT_EVERY วินาทีต่อใบ
HEAT_STEP_HOT = 30     # ถึง CRITICAL_TEMP-1 แล้ว (ร้อนเร็ว เช่น เพิ่งเปิดเครื่อง) → ลดทีเดียว 30 W
HEAT_EVERY = 15
COOL_RESUME = 120      # ถูกตัดเพราะร้อนแล้ว เย็นกว่า CRITICAL_TEMP-15 ต่อเนื่องเท่านี้ → กลับมาขุดเอง
COOL_MAX_RESUMES = 3   # ตัดซ้ำเกินนี้ใน 1 ชม. = หยุดจริง รอคนดู
LOST_RETRY = 120     # วินาที: มีการ์ดหลุดแล้ว miner ปิดตัว → ลองเริ่มใหม่ด้วยใบที่เหลือทุกเท่านี้ (แม้ปิด watchdog ไว้)
OFFLINE_ALERT = 300  # วินาที: เครื่องลูกเงียบนานเท่านี้ → แจ้ง Telegram (เครื่องแม่เท่านั้น)
RESUME_DELAY = 60  # วินาทีที่ AI ต้องว่างต่อเนื่องก่อนกลับมาขุด (งาน AI มีช่วงเว้นสั้นๆ ระหว่างขั้น)


def _pid_alive(pid) -> bool:
    """โปรเซสยังอยู่ไหม (Windows · ห้ามใช้ os.kill(pid, 0) บน Windows เพราะจะฆ่าโปรเซสนั้น)"""
    if not WINDOWS:
        try:
            os.kill(int(pid), 0)
            return True
        except (OSError, ValueError, TypeError):
            return False
    try:
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    except Exception:  # noqa: BLE001
        return True


def ai_busy() -> str:
    """Create-ai กำลังใช้การ์ดจอไหม คืนเหตุผล ('' = ว่าง)
    ① งานสร้างคลิปกำลังทำ (cache/job_status.json) ② ComfyUI มีคิว ③ ไฟล์จองการ์ดชั่วคราว (cache/gpu_busy.json)"""
    if USB:  # แฟลชไดร์ฟ = เครื่องขุดล้วน ไม่มีงาน AI
        return ""
    try:
        j = json.loads((CREATE_AI / "cache" / "job_status.json").read_text(encoding="utf-8"))
        # 30/11/2026: งานที่ไม่มีความคืบหน้าเกิน JOB_STALE วิ = ค้าง ไม่นับว่าใช้การ์ด (งาน Shopee รอ ComfyUI ค้างจนหมดเวลา
        # การ์ดว่าง 0% แต่ไม่กลับมาขุด · เดิม 1800 วิ) · ช่วงเรนเดอร์จริงดูจากคิว ComfyUI ด้านล่างอยู่แล้ว
        if j.get("state") == "running" and time.time() - float(j.get("updated") or 0) < JOB_STALE \
                and _pid_alive(j.get("pid")):
            return f"Create-ai: {j.get('label') or j.get('kind') or 'กำลังสร้างงาน'}"
    except (OSError, ValueError, TypeError):
        pass
    # ComfyUI ทุกการ์ด (29/11/2026): Create-ai เปิดการ์ดละตัว พอร์ต 8188+เลขการ์ด → 3090 อยู่ 8189 · เดิมดูแค่ 8188
    import urllib.request
    for port in COMFY_PORTS:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/queue", timeout=1.0) as r:
                q = json.loads(r.read().decode("utf-8", "replace"))
            if q.get("queue_running") or q.get("queue_pending"):
                return f"ComfyUI (พอร์ต {port}) กำลังทำงาน"
        except Exception:  # noqa: BLE001  พอร์ตนี้ไม่มี ComfyUI = ไม่ได้ใช้
            continue
    try:
        b = json.loads((CREATE_AI / "cache" / "gpu_busy.json").read_text(encoding="utf-8"))
        if float(b.get("until") or 0) > time.time():
            return f"Create-ai: {b.get('what') or 'ใช้การ์ดจอ'}"
    except (OSError, ValueError, TypeError):
        pass
    return ""

# ---- 26/12/2026 (เจ้าของ): พักขุดเฉพาะการ์ดที่ AI ใช้จริง — เดิม ai_busy() ตอบรวมทั้งเครื่อง → การ์ด auto หยุดทุกใบ
# แม้งานใช้การ์ดใบเดียว (เช่น คลิปปักตะกร้าใช้ 3060 Ti แต่ 3090 + 3060 สองใบว่างก็ไม่ขุด)
GPU_ROLES_FILE = Path(r"E:\TM_Code\gpu_roles.json" if WINDOWS else "/nonexistent/gpu_roles.json")
CREATE_AI_ROLES = ("big", "helper")   # การ์ดของงาน Create-ai (วิดีโอ 3090 · ตรวจ/พากย์ 3060 Ti) — จองตอนมีงาน/ถือ gpu_hold
AI_PROCESS_NAMES = ("blender.exe", "ffmpeg")   # โปรแกรม AI/เรนเดอร์ที่ใช้การ์ดตรงๆ (นอก ComfyUI)
GPU_HOLDS = Path(r"E:\TM_Code\gpu_holds" if WINDOWS else "/nonexistent/gpu_holds")  # ใบจองรายการ์ด (31/12)


def _smi(args: list[str]) -> list[list[str]]:
    import subprocess
    try:
        out = subprocess.run(["nvidia-smi", *args, "--format=csv,noheader,nounits"], capture_output=True, text=True,
                             timeout=8, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        return [[c.strip() for c in l.split(",")] for l in out.splitlines() if l.strip()]
    except Exception:  # noqa: BLE001
        return []


def ai_busy_buses() -> tuple[set, str]:
    """(PCI bus ของการ์ดที่ AI ใช้/จองอยู่ตอนนี้, เหตุผล) · ว่างทั้งหมด = (set(), '')
    ① คิว ComfyUI พอร์ต 8188+เลขการ์ด → การ์ดใบนั้น ② งาน Create-ai กำลังทำ / gpu_hold → การ์ดหน้าที่ big + helper
       และการ์ดที่ pid ของงานอยู่ ③ โปรแกรม blender/ffmpeg ที่เปิดบนการ์ด → การ์ดใบนั้น"""
    if USB:  # แฟลชไดร์ฟ = เครื่องขุดล้วน ไม่มีงาน AI
        return set(), ""
    import urllib.request
    rows = _smi(["--query-gpu=index,uuid,pci.bus_id"])
    by_index = {r[0]: bus_key(r[2]) for r in rows if len(r) >= 3}
    by_uuid = {r[1]: bus_key(r[2]) for r in rows if len(r) >= 3}
    busy, why = set(), []
    for port in COMFY_PORTS:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/queue", timeout=3.0) as r:
                q = json.loads(r.read().decode("utf-8", "replace"))
            if (q.get("queue_running") or q.get("queue_pending")) and str(port - 8188) in by_index:
                busy.add(by_index[str(port - 8188)]); why.append(f"ComfyUI {port}")
        except Exception as e:  # noqa: BLE001
            # 26/12: a ComfyUI that is there but does not answer in time is working hard (TRELLIS) — treat its card as
            # busy; only "connection refused" (no server on that port) means free. (Mining resumed on a card mid-TRELLIS.)
            refused = isinstance(getattr(e, "reason", e), ConnectionRefusedError) or isinstance(e, ConnectionRefusedError)
            if not refused and str(port - 8188) in by_index:
                busy.add(by_index[str(port - 8188)]); why.append(f"ComfyUI {port} (ไม่ตอบ = กำลังทำงานหนัก)")
            continue
    job_pid, job = None, ""
    try:
        j = json.loads((CREATE_AI / "cache" / "job_status.json").read_text(encoding="utf-8"))
        if j.get("state") == "running" and time.time() - float(j.get("updated") or 0) < JOB_STALE and _pid_alive(j.get("pid")):
            job_pid, job = str(j.get("pid")), f"Create-ai: {j.get('label') or j.get('kind') or 'งาน'}"
    except (OSError, ValueError, TypeError):
        pass
    try:
        b = json.loads((CREATE_AI / "cache" / "gpu_busy.json").read_text(encoding="utf-8"))
        if float(b.get("until") or 0) > time.time():
            job = job or f"Create-ai: {b.get('what') or 'ใช้การ์ดจอ'}"
    except (OSError, ValueError, TypeError):
        pass
    if job:
        try:
            cards = json.loads(GPU_ROLES_FILE.read_text(encoding="utf-8")).get("cards", {})
            for u, c in cards.items():
                if c.get("role") in CREATE_AI_ROLES and u in by_uuid:
                    busy.add(by_uuid[u])
        except (OSError, ValueError):
            busy.update(by_index.values())   # อ่านตารางหน้าที่ไม่ได้ → ปลอดภัยไว้ก่อน: จองทุกใบ
        why.append(job)
    # 31/12/2026: ใบจองรายการ์ดของโปรเจกต์อื่น (เช่น car-train) · E:\TM_Code\gpu_holds\<ชื่อ>.json
    # {"uuid": ..., "until": epoch, "what": ..., "pid": ...} · หมดอายุ/โปรเซสตาย = ไม่นับ → กลับไปขุด
    for f in GPU_HOLDS.glob("*.json") if GPU_HOLDS.is_dir() else ():
        try:
            h = json.loads(f.read_text(encoding="utf-8"))
            if float(h.get("until") or 0) > time.time() and (not h.get("pid") or _pid_alive(h.get("pid")))                     and h.get("uuid") in by_uuid:
                busy.add(by_uuid[h["uuid"]]); why.append(f"{f.stem}: {h.get('what') or 'ใช้การ์ดจอ'}")
        except (OSError, ValueError, TypeError):
            continue
    for r in _smi(["--query-compute-apps=gpu_bus_id,pid,process_name"]):
        if len(r) < 3:
            continue
        name = r[2].lower().replace("\\", "/").rsplit("/", 1)[-1]
        if (job_pid and r[1] == job_pid) or any(name.startswith(n) for n in AI_PROCESS_NAMES):
            busy.add(bus_key(r[0])); why.append(name)
    return busy, " · ".join(dict.fromkeys(why))


DEFAULT_SETTINGS = {
    "host": "127.0.0.1",
    "port": 8080,
    "web_password": "",            # ตั้งเมื่อเปิดให้เข้าจากเครื่องอื่นใน LAN
    "autostart_miner": False,      # เริ่มขุดทันทีเมื่อเปิดโปรแกรม (เหมือน HiveOS ตอนบูต)
    "apply_oc_on_start": True,
    "active_fs": None,
    "wd_minhash": 0,               # 0 = ไม่ตรวจ hashrate ต่ำ
    "wd_minhash_unit": "MH",
    "wd_reboot_enabled": False,    # รีบูต Windows เมื่อ hashrate ต่ำนานเกิน WD_REBOOT นาที
    "wd_restart_on_crash": True,
    "gpu_roles": {},               # {PCI bus: mine/ai/auto} · ไม่ได้ตั้ง = ขุด (แบบเดิม)
}


def load_json(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(p: Path, data) -> None:
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)


def _fmt_hash(h: float) -> str:
    for u in ("H/s", "kH/s", "MH/s", "GH/s"):
        if h < 1000:
            return f"{h:.2f} {u}"
        h /= 1000
    return f"{h:.2f} TH/s"


def apply_oc(state: "State") -> list[str]:
    """Admin: ใช้ nvidia-smi ตรง ๆ · ไม่ใช่ Admin (เปิดจาก RTX 3090 Manager): ผ่าน Scheduled Task"""
    if gpumod.is_admin():
        gpus = state.gpus or gpumod.query()
        return gpumod.apply_oc(state.oc(), len(gpus), gpus)
    return oc_task.run_via_task("apply")


class State:
    def __init__(self):
        self.settings = {**DEFAULT_SETTINGS, **load_json(SETTINGS_FILE, {})}
        self.flightsheets: list[dict] = load_json(FS_FILE, [])
        self.miner = Miner(BASE)
        self.gpus: list[dict] = []
        self.stats: dict = self.miner.stats()
        self.history = collections.deque(maxlen=8640)  # 24 ชม. ทุก 10 วินาที
        self.events = collections.deque(maxlen=200)
        self.low_since: float | None = None
        self.critical_stop = False
        self.boot = time.time()
        self.lock = threading.RLock()
        self.oc_ready = gpumod.is_admin() or oc_task.task_exists()
        self.autotest: dict = {"running": False}
        self.tune: dict = {"running": False}
        self.mine_wanted = False      # ผู้ใช้สั่งขุดไว้ (ปุ่มเริ่มขุด/autostart) · หยุดเอง = False
        self.role_stopped = False     # ระบบหยุด miner เองเพราะไม่มีการ์ดให้ขุด (AI ใช้อยู่) → ว่างแล้วเริ่มให้เอง
        self.ai_reason = ""
        self.ai_last_busy = 0.0
        self.ai_bus_last = {}          # PCI bus → เวลาที่ AI ใช้การ์ดใบนั้นล่าสุด (พักขุดรายใบ)
        self.ai_buses = set()
        self.oc_reset_for_ai = False  # คืนค่า OC ให้ AI แล้ว → ตอนกลับมาขุดต้องใส่ OC ใหม่
        self.gpus_seen = False
        self.lost: dict[str, str] = {}        # การ์ดที่หลุดอยู่ตอนนี้ {bus: ข้อความจาก nvidia-smi}
        self.gpu_names: dict[str, str] = load_json(SLOTS_FILE, {})  # ชื่อการ์ดตาม bus ที่เคยเห็น (ใบที่หลุดไม่มีชื่อใน nvidia-smi แล้ว)
        self.identify: dict = {}              # {"bus": "04:00.0", "until": epoch} ระหว่างกดหาการ์ด
        self.lost_try = 0.0
        self.notified: dict[str, float] = {}
        self.peer_alert: dict[str, dict] = {}
        self.last_farm_alert = 0.0
        self._import_hive_flightsheet()
        if any([migrate_flight_sheet(f) for f in self.flightsheets if f.get("miner") == "srbminer"]):
            self.save_fs()
        self.wallets: list[dict] = load_json(WALLETS_FILE, None)
        if self.wallets is None:
            self._seed_wallets()
        self.oc_profiles: list[dict] = load_json(OC_FILE, None)
        if not self.oc_profiles:
            cur = self.oc()
            self.oc_profiles = [{"id": "default", "name": "ค่าเริ่มต้น", "coin": "",
                                 **{k: cur.get(k, "") for k in OC_KEYS}}]
            self.save_oc_profiles()

    # ---------- OC profiles (ต่อเหรียญ) ----------
    def save_oc_profiles(self):
        save_json(OC_FILE, self.oc_profiles)

    def oc_profile_for(self, fs: dict | None) -> dict:
        coin = ((fs or {}).get("coin") or "").strip().upper()
        match = next((p for p in self.oc_profiles if coin and p.get("coin") == coin), None)
        return match or next(p for p in self.oc_profiles if p["id"] == "default")

    # ---------- Auto set: ค่าแนะนำ + ทดสอบความเสถียร ----------
    def algo_for_coin(self, coin: str) -> str:
        coin = (coin or "").upper()
        fs = self.active_fs()
        if fs and coin and (fs.get("coin") or "").upper() == coin:
            return fs.get("algo") or ""
        f = next((f for f in self.flightsheets if (f.get("coin") or "").upper() == coin and f.get("algo")), None)
        return (f or {}).get("algo") or oc_presets.COIN_ALGO.get(coin, "")

    def oc_suggest(self, coin: str) -> dict:
        if not coin:  # โปรไฟล์ค่าเริ่มต้น → ใช้เหรียญของ flight sheet ที่ใช้อยู่
            coin = ((self.active_fs() or {}).get("coin") or "").upper()
        algo = self.algo_for_coin(coin)
        gpus = self.gpus or gpumod.query()
        if not gpus:
            raise RuntimeError("อ่านข้อมูล GPU ไม่ได้ (nvidia-smi)")
        per = [oc_presets.suggest(algo, g) for g in gpus]
        join = lambda k: " ".join(str(x[k]) for x in per) if any(x[k] for x in per) else ""
        vals = {k: join(k) for k in ("LCLOCK", "LMEM", "PLIMIT")}
        for k, v in vals.items():  # ทุกการ์ดค่าเดียวกัน → เก็บค่าเดียว
            if v and len(set(v.split())) == 1:
                vals[k] = v.split()[0]
        return {"coin": coin, "algo": algo, "values": {**vals, "CLOCK": "", "MEM": "", "FAN": ""},
                "kind": per[0]["kind"], "note": per[0]["note"], "known": per[0]["known"],
                "gpus": [g.get("name") for g in gpus]}

    def autotest_start(self, pid: str, vals: dict) -> None:
        if self.autotest.get("running"):
            raise RuntimeError("กำลังทดสอบอยู่แล้ว")
        p = next((x for x in self.oc_profiles if x["id"] == pid), None)
        if not p:
            raise RuntimeError("บันทึกโปรไฟล์ก่อนแล้วค่อยทดสอบ")
        fs = self.active_fs()
        if self.oc_profile_for(fs)["id"] != pid:
            raise RuntimeError(f"ทดสอบได้เฉพาะโปรไฟล์ของ flight sheet ที่กำลังใช้ — 🚀 สลับไปขุด {p.get('coin') or 'เหรียญนั้น'} ก่อน")
        if not self.miner.running:
            raise RuntimeError("ต้องกำลังขุดอยู่จึงจะทดสอบได้ — กด ▶ เริ่มขุดก่อน")
        if not self.oc_ready:
            raise RuntimeError("ยังตั้ง OC ไม่ได้ — รัน setup-oc-task.bat แบบ Run as administrator ก่อน")
        self.autotest = {"running": True, "profile": pid, "phase": "เริ่ม", "progress": 0, "log": [],
                         "result": None, "started": time.time()}
        threading.Thread(target=self._autotest_run, args=(p, {k: vals.get(k, "") for k in OC_KEYS}),
                         daemon=True).start()

    def ai_oc_start(self, profile: dict | None = None) -> None:
        """✨ AI ตั้งค่า OC ทีละการ์ด: ค่าจากคลังฟาร์ม (ถ้าเครื่องแม่ส่งมา) หรือสูตร Auto set → ทดสอบเสถียร 4 นาที
        → จูนประหยัดไฟ (ลด Power limit ทีละขั้น) · ไม่ผ่านขั้นไหน = คืนค่าเดิม"""
        if self.tune.get("running") or self.autotest.get("running"):
            raise RuntimeError("กำลังจูน/ทดสอบอยู่แล้ว")
        fs = self.active_fs()
        if not fs or not self.miner.running:
            raise RuntimeError("ต้องกำลังขุดอยู่จึงจะตั้งค่าได้")
        if not self.oc_ready:
            raise RuntimeError("ยังตั้ง OC ไม่ได้บนเครื่องนี้")
        coin = (fs.get("coin") or "").upper()
        if not coin:
            raise RuntimeError("flight sheet ยังไม่ได้ระบุเหรียญ")
        if profile:
            vals, src = {k: str(profile.get(k) or "") for k in OC_KEYS}, "คลังฟาร์ม (การ์ดรุ่นเดียวกันที่จูนแล้ว)"
        else:
            sug = self.oc_suggest(coin)
            vals, src = sug["values"], ("ค่าที่ทดสอบแล้ว" if sug["known"] else "สูตร Auto set ตามรุ่นการ์ด")
        p = next((x for x in self.oc_profiles if (x.get("coin") or "").upper() == coin), None)
        if not p:
            p = {"id": f"ai-{coin.lower()}", "name": f"{coin} (AI)", "coin": coin, **{k: "" for k in OC_KEYS}}
            self.oc_profiles.append(p)
            self.save_oc_profiles()
        self.tune = {"running": True, "phase": f"ใช้ค่าจาก{src}", "progress": 0.02, "log": [f"ค่าเริ่มต้นจาก{src}: {vals}"],
                     "result": None, "started": time.time(), "mode": "ai"}

        def report(msg, prog):
            self.tune["log"].append(msg)
            self.tune.update(phase=msg, progress=round(0.35 + prog * 0.65, 2))

        def run():
            try:
                self.autotest = {"running": True, "profile": p["id"], "phase": "เริ่ม", "progress": 0, "log": [],
                                 "result": None, "started": time.time()}
                self.tune.update(phase="ทดสอบความเสถียร 4 นาที (แบบ Auto set)…", progress=0.05)
                self._autotest_run(p, {k: vals.get(k, "") for k in OC_KEYS})
                if self.autotest.get("result") != "ok":
                    raise RuntimeError("ทดสอบเสถียรไม่ผ่าน: " + str(self.autotest.get("message")) + " — คืนค่าเดิมแล้ว")
                self.tune["log"] += self.autotest.get("log", [])
                res = farmctl.tune_run(self, report)
                self.tune.update(running=False, result="ok", progress=1, detail=res,
                                 phase=f"✅ AI ตั้งค่าเสร็จ: Power limit {res['plimit']} W · ไฟลด {res['saved_pct']}% · แรงลด {res['loss_pct']}%")
            except Exception as e:  # noqa: BLE001
                self.tune.update(running=False, result="fail", progress=1, phase=f"❌ {e}")
            self.event("oc", "AI ตั้งค่า OC: " + self.tune["phase"])

        threading.Thread(target=run, daemon=True).start()

    def tune_start(self) -> None:
        """จูนประหยัดไฟอัตโนมัติ (ลด Power limit ทีละขั้น วัดจริง) · ใช้เวลาราว 10–15 นาที"""
        if self.tune.get("running") or self.autotest.get("running"):
            raise RuntimeError("กำลังจูน/ทดสอบอยู่แล้ว")
        if not self.miner.running:
            raise RuntimeError("ต้องกำลังขุดอยู่จึงจะจูนได้")
        if not self.oc_ready:
            raise RuntimeError("ยังตั้ง OC ไม่ได้บนเครื่องนี้")
        self.tune = {"running": True, "phase": "เริ่มจูน", "progress": 0, "log": [], "result": None,
                     "started": time.time()}

        def report(msg, prog):
            self.tune["log"].append(msg)
            self.tune.update(phase=msg, progress=round(prog, 2))

        def run():
            try:
                res = farmctl.tune_run(self, report)
                self.tune.update(running=False, result="ok", progress=1, detail=res,
                                 phase=f"✅ จูนเสร็จ: Power limit {res['plimit']} W · ไฟลด {res['saved_pct']}% · แรงลด {res['loss_pct']}%")
            except Exception as e:  # noqa: BLE001
                self.tune.update(running=False, result="fail", progress=1, phase=f"❌ {e}")
            self.event("oc", "จูนอัตโนมัติ: " + self.tune["phase"])

        threading.Thread(target=run, daemon=True).start()

    def _autotest_run(self, p: dict, new: dict):
        st = self.autotest
        say = lambda m: (st["log"].append(m), st.update(phase=m))
        old = {k: p.get(k, "") for k in OC_KEYS}
        now = time.time()
        base = [h[1] for h in self.history if h[0] >= now - 600 and h[1] > 0]
        baseline = sum(base) / len(base) if base else 0.0
        try:
            crit = float(self.autofan().get("CRITICAL_TEMP") or 0) or AUTOTEST_TEMP
        except ValueError:
            crit = AUTOTEST_TEMP
        crit = min(crit, AUTOTEST_TEMP)
        fail, samples = None, []
        try:
            with self.lock:
                say(f"ตั้งค่าใหม่: Lock Core {new['LCLOCK'] or 'เดิม'} · Lock Mem {new['LMEM'] or 'เดิม'} · PL {new['PLIMIT']}W")
                self.apply_oc_profile({**p, **new})
            proc0, hw0 = self.miner.proc, self.stats.get("hw_errors", 0)
            say(f"รอการ์ดนิ่ง {AUTOTEST_WARMUP} วินาที…")
            t_end_warm = time.time() + AUTOTEST_WARMUP
            while time.time() < t_end_warm:
                time.sleep(1)
                st["progress"] = (time.time() - st["started"]) / (AUTOTEST_WARMUP + AUTOTEST_SECONDS)
            say(f"กำลังวัด hashrate / อุณหภูมิ / error {AUTOTEST_SECONDS // 60} นาที…")
            t_end = time.time() + AUTOTEST_SECONDS
            while time.time() < t_end and not fail:
                time.sleep(3)
                st["progress"] = min(0.99, (time.time() - st["started"]) / (AUTOTEST_WARMUP + AUTOTEST_SECONDS))
                if not self.miner.running or self.miner.proc is not proc0:
                    fail = "miner ปิดตัวหรือถูกรีสตาร์ทระหว่างทดสอบ (การ์ดไม่เสถียร)"
                elif not self.gpus:
                    fail = "GPU หายจากระบบ (ไดรเวอร์ crash)"
                elif any((g.get("temperature_gpu") or 0) >= crit for g in self.gpus):
                    fail = f"GPU ร้อนเกิน {crit:.0f}°C"
                elif self.stats.get("hw_errors", 0) > hw0:
                    fail = f"มี hardware/compute error {self.stats['hw_errors'] - hw0} ครั้ง (OC แรงเกินไป)"
                else:
                    samples.append(self.stats.get("total", 0.0))
            nz = [x for x in samples if x > 0]
            avg = sum(nz) / len(nz) if nz else 0.0
            if not fail and not nz:
                fail = "ไม่มี hashrate ในช่วงทดสอบเลย (EPIC สลับ algorithm ทุก block — ลองกดทดสอบอีกครั้ง)"
            if not fail and baseline and avg < baseline * 0.97:
                fail = f"เสถียรแต่แรงน้อยกว่าเดิม ({_fmt_hash(avg)} < เดิม {_fmt_hash(baseline)})"
        except Exception as e:  # noqa: BLE001
            fail = f"ผิดพลาด: {e}"
        if fail:
            say(f"❌ ไม่ผ่าน: {fail} — คืนค่า OC เดิม")
            try:
                with self.lock:
                    self.apply_oc_profile({**p, **old})
                    if not self.miner.running and not self.critical_stop:
                        ids, any_gpu = self.mining_targets()
                        if any_gpu:
                            self.miner.start(self.resolve_fs(self.active_fs()), self.worker(), ids)
                            self.event("start", "เริ่ม miner ใหม่หลังทดสอบ OC ไม่ผ่าน")
            except Exception as e:  # noqa: BLE001
                say(f"⚠ คืนค่าเดิมไม่สำเร็จ: {e}")
            st.update(running=False, result="fail", message=fail, progress=1)
        else:
            with self.lock:
                for x in self.oc_profiles:
                    if x["id"] == p["id"]:
                        x.update(new)
                self.save_oc_profiles()
            msg = f"ผ่าน — hashrate เฉลี่ย {_fmt_hash(avg)}" + (f" (เดิม {_fmt_hash(baseline)})" if baseline else "")
            say("✅ " + msg + " · บันทึกลงโปรไฟล์แล้ว")
            st.update(running=False, result="ok", message=msg, progress=1)
        self.event("oc", f"Auto set OC: {st['phase']}")

    def apply_oc_profile(self, p: dict) -> None:
        """เขียนโปรไฟล์ลง nvidia-oc.conf (ไฟล์ที่ OC task อ่าน) แล้วสั่งใช้"""
        hiveconf.write_conf(HIVE / "nvidia-oc.conf", {k: p.get(k, "") for k in OC_KEYS})
        self.settings["oc_applied"] = p["id"]
        self.save_settings()
        self.event("oc", f"ใช้โปรไฟล์ OC \"{p['name']}\"")
        for line in apply_oc(self):
            self.event("oc", line)

    # ---------- wallets ----------
    def save_wallets(self):
        save_json(WALLETS_FILE, self.wallets)

    def _seed_wallets(self):
        """ครั้งแรก: ดึง wallet ที่พิมพ์ไว้ใน flight sheet มาเป็นรายการ Wallets แล้วผูก flight sheet ด้วย %WAL%"""
        self.wallets = []
        changed = False
        for f in self.flightsheets:
            w = (f.get("wallet") or "").strip()
            if not w or f.get("wallet_id") or "%" in w:
                continue
            # ชื่อ worker = หลังจุดสุดท้าย (address แบบ es…@epicbox.stackwallet.com มีจุดในตัว)
            addr, dot, suffix = w.rpartition(".")
            if not addr:
                addr, suffix = w, ""
            coin = (f.get("coin") or "").upper()
            found = next((x for x in self.wallets if x["address"] == addr and x["coin"] == coin), None)
            if not found:
                found = {"id": uuid.uuid4().hex[:8], "coin": coin, "name": f.get("name") or coin, "address": addr}
                self.wallets.append(found)
            f["wallet_id"] = found["id"]
            f["wallet"] = WAL + dot + suffix
            changed = True
        self.save_wallets()
        if changed:
            self.save_fs()

    def wallet_by_id(self, wid) -> dict | None:
        return next((w for w in self.wallets if w["id"] == wid), None) if wid else None

    def resolve_fs(self, fs: dict) -> dict:
        """คืน flight sheet ที่แทน %WAL% ด้วย address จริงแล้ว (ใช้ตอนสั่ง miner)"""
        out = dict(fs)
        tpl = out.get("wallet") or ""
        if WAL in tpl:
            w = self.wallet_by_id(out.get("wallet_id"))
            if not w:
                raise RuntimeError(f"flight sheet \"{fs.get('name')}\" ยังไม่ได้เลือก wallet (หรือ wallet ถูกลบไปแล้ว)")
            out["wallet"] = tpl.replace(WAL, w["address"])
        return out

    def fs_using_wallet(self, wid) -> list[dict]:
        return [f for f in self.flightsheets if f.get("wallet_id") == wid and WAL in (f.get("wallet") or "")]

    # ---------- config ----------
    def rig(self) -> dict:
        return hiveconf.read_conf(HIVE / "rig.conf")

    def oc(self) -> dict:
        return hiveconf.read_conf(HIVE / "nvidia-oc.conf")

    def autofan(self) -> dict:
        return hiveconf.read_conf(HIVE / "autofan.conf")

    def worker(self) -> str:
        return self.rig().get("WORKER_NAME") or socket.gethostname()

    def save_settings(self):
        save_json(SETTINGS_FILE, self.settings)

    def save_fs(self):
        save_json(FS_FILE, self.flightsheets)

    def _import_hive_flightsheet(self):
        wallet_path = HIVE / "wallet.conf"
        wallet = hiveconf.read_conf(wallet_path)
        if wallet.get("CUSTOM_MINER") and not any(f.get("id") == "imported" for f in self.flightsheets):
            fs = hiveconf.flight_sheet_from_wallet(wallet, wallet_path)
            self.flightsheets.insert(0, fs)
            self.save_fs()
            if not self.settings.get("active_fs"):
                self.settings["active_fs"] = fs["id"]
                self.save_settings()
            self.event("info", f"นำเข้า flight sheet \"{fs['name']}\" จาก HiveOS wallet.conf")

    def active_fs(self) -> dict | None:
        fid = self.settings.get("active_fs")
        return next((f for f in self.flightsheets if f["id"] == fid), None)

    def event(self, level: str, msg: str):
        self.events.appendleft({"t": time.time(), "level": level, "msg": msg})
        # 31/12/2026: 14:51 ดิสก์ E: หลุดชั่วคราว → stdout ของโปรแกรมเขียนไม่ได้ → print โยน error ใส่ผู้เรียก
        # ฟาร์มเลยบันทึก "กลับมาออนไลน์" ทุก 10 วิแต่ไม่อัปเดตตาราง (ค้างข้อมูลเก่า 1 ชม.) → print พังต้องไม่ลามไปที่อื่น
        try:
            print(f"[{level}] {msg}", flush=True)
        except Exception:  # noqa: BLE001
            pass

    # ---------- แจ้งเตือน Telegram (เครื่องแม่ Windows ผ่านระบบ dual-brain ของ Create-ai) ----------
    def notify(self, key: str, msg: str, cooldown: float = 1800) -> None:
        """ส่งข้อความเข้า Telegram เจ้าของ (เบื้องหลัง ไม่บล็อก loop) · key เดิมภายใน cooldown วินาที = ไม่ส่งซ้ำ
        เครื่องแฟลชไม่มี token → เครื่องแม่เป็นคนแจ้งแทน (ดู _farm_alerts)"""
        if not WINDOWS or not getattr(self, "parent", None):
            return
        now = time.time()
        if cooldown and now - self.notified.get(key, 0.0) < cooldown:
            return
        self.notified[key] = now
        text = f"⛏️ ระบบขุด {time.strftime('%d/%m %H:%M')}\n{msg}"

        def send():
            tmp = DATA / f"_tg_{uuid.uuid4().hex[:8]}.txt"
            try:
                tmp.write_text(text, encoding="utf-8")
                code = ("import sys;sys.path.insert(0,sys.argv[1]);sys.stdout.reconfigure(encoding='utf-8');"
                        "import dual_brain as d;print(d.telegram(open(sys.argv[2],encoding='utf-8').read()))")
                r = subprocess.run([sys.executable, "-I", "-c", code, str(CREATE_AI), str(tmp)], capture_output=True,
                                   text=True, encoding="utf-8", errors="replace", timeout=120,
                                   creationflags=plat.NO_WINDOW)
                ok = "True" in (r.stdout or "")
                self.event("info" if ok else "warn", "แจ้ง Telegram แล้ว" if ok else
                           f"แจ้ง Telegram ไม่สำเร็จ: {(r.stderr or r.stdout or '').strip()[-160:]}")
            except Exception as e:  # noqa: BLE001
                self.event("warn", f"แจ้ง Telegram ไม่สำเร็จ: {e}")
            finally:
                try:
                    tmp.unlink()
                except OSError:
                    pass
        threading.Thread(target=send, daemon=True).start()

    # ---------- การ์ดหลุด (GPU is lost / Xid 79) ----------
    def _lost_gpus(self) -> None:
        """31/12/2026 (เจ้าของ): การ์ดหลุด 1 ใบ ทั้งเครื่องไม่ควรหยุดขุด → ซ่อนใบนั้นจาก miner แล้วขุดต่อด้วยใบที่เหลือ
        + แจ้ง Telegram · การ์ดกลับมา (หลังรีบูต/ซ่อม) → ขุดครบทุกใบเหมือนเดิมเอง"""
        names = {bus_key(g.get("pci_bus_id")): str(g.get("name", "")).replace("NVIDIA GeForce ", "") for g in self.gpus}
        if any(self.gpu_names.get(b) != n for b, n in names.items()):
            self.gpu_names.update(names)
            try:
                save_json(SLOTS_FILE, self.gpu_names)
            except OSError:
                pass
        lost = dict(gpumod.LOST) if not getattr(self, "gpus_fail", 0) else self.lost  # อ่านไม่ได้รอบนี้ = ใช้ค่าเดิม
        # 31/12/2026 (Ergo2 จริง): การ์ดที่หลุดบัสทำให้ OpenCL ของไดรเวอร์พังทั้งชุด ซ่อนด้วย CUDA_VISIBLE_DEVICES แล้วก็ยัง
        # exit 1 · ลองถอดใบนั้นออกจาก PCI (nvidia-smi drain + sysfs remove) → ถอดได้แต่ไดรเวอร์ค้าง โปรเซสค้างในเคอร์เนล
        # loop ค้างทั้งตัว (ถือ lock) → เลิกถอดอัตโนมัติ · เหลือ: แจ้งทันที + ลองขุดด้วยใบที่เหลือ · แก้จริง = รีบูต/ซ่อมการ์ด
        prev, self.lost = self.lost, lost
        new, back = sorted(set(lost) - set(prev)), sorted(set(prev) - set(lost))
        label = lambda b: f"{self.gpu_names.get(b) or 'การ์ด'} (PCI {b})"  # noqa: E731
        if new:
            names = ", ".join(label(b) for b in new)
            self.event("danger", f"การ์ดหลุด: {names} — {lost[new[0]]} · ขุดต่อด้วย {len(self.gpus)} ใบที่เหลือ")
            self.notify("lost:" + ",".join(new),
                        f"🔴 {self.worker()}: การ์ดหลุด {names}\nnvidia-smi: {lost[new[0]]}\n"
                        f"ระบบสั่งขุดต่อด้วย {len(self.gpus)} ใบที่เหลือแล้ว (ถ้าขุดไม่ติดจะแจ้งอีกครั้ง)\n"
                        "👉 รีบูตเครื่อง · ถ้าหลุดซ้ำให้เช็ค riser / สายไฟของใบนั้น", cooldown=3600)
        if back:
            self.event("info", f"การ์ดกลับมาแล้ว: {', '.join(label(b) for b in back)} — ขุดครบทุกใบ")
            if not lost:
                self.notify("lost-ok", f"✅ {self.worker()}: การ์ดกลับมาครบ {len(self.gpus)} ใบ — ขุดทุกใบแล้ว", cooldown=0)
        healthy = [str(g["uuid"]) for g in self.gpus if str(g.get("uuid") or "").startswith("GPU-")]
        if not self.miner.set_visible(healthy if lost and healthy else None):
            # ชุดการ์ดไม่เปลี่ยน แต่ miner ตายระหว่างมีการ์ดหลุด (watchdog อาจปิดอยู่) → ลองใหม่เป็นระยะ
            if not (lost and self.mine_wanted and not self.miner.running and not self.role_stopped
                    and time.time() - self.lost_try >= LOST_RETRY):
                return
        if not self.mine_wanted or self.critical_stop or self.autotest.get("running") or not self.active_fs():
            return
        if lost and self.lost_try and not self.miner.running:
            # ลองไปแล้วรอบก่อนแต่ miner ไม่ติด = การ์ดหลุดบัสจนไดรเวอร์พังทั้งชุด (Ergo2 31/12) → ต้องมีคนไปที่เครื่อง
            self.notify("lost-fail", f"🔴 {self.worker()}: ขุดด้วยใบที่เหลือไม่ได้ — การ์ดที่หลุดทำให้ไดรเวอร์ใช้งานไม่ได้ทั้งเครื่อง\n"
                        "👉 ต้องไปที่เครื่อง: ปิดสวิตช์ค้าง 5 วิ → ถอด/เสียบ riser และสายไฟของใบที่หลุดใหม่ (หรือถอดใบนั้นออก) → เปิดเครื่อง",
                        cooldown=3600)
        self.lost_try = time.time()
        ids, any_gpu = self.mining_targets()
        if not any_gpu:
            if self.miner.running:
                self.miner.stop()
            self.role_stopped = True
            return
        what = f"ซ่อนการ์ดที่หลุด ขุดด้วย {len(healthy)} ใบ" if lost else "ขุดทุกใบ"
        try:
            if self.miner.running:
                self.event("restart", f"เริ่ม miner ใหม่: {what}")
                self.miner.restart(self.resolve_fs(self.active_fs()), self.worker(), ids)
            else:
                self.event("start", f"เริ่มขุด: {what}")
                self.miner.start(self.resolve_fs(self.active_fs()), self.worker(), ids)
        except Exception as e:  # noqa: BLE001
            self.event("danger", f"เริ่ม miner หลังการ์ดหลุดไม่ได้: {e}")

    # ---------- แผนผังการ์ด + หาการ์ด ----------
    @staticmethod
    def _bus_order(bus: str) -> tuple:
        try:
            return tuple(int(x, 16) for x in bus.replace(".", ":").split(":"))
        except ValueError:
            return (999,)

    def layout(self, gpus: list[dict]) -> list[dict]:
        """การ์ดทุกใบเรียงตาม PCI bus (ปกติ = ลำดับช่องจาก CPU ออกไป) รวมใบที่หลุด (ไม่มีในผล nvidia-smi แล้ว)"""
        slots = {}
        for g in gpus:
            b = bus_key(g.get("pci_bus_id"))
            slots[b] = {"bus": b, "index": g.get("index"), "name": str(g.get("name", "")).replace("NVIDIA GeForce ", ""),
                        "temp": g.get("temperature_gpu"), "fan": g.get("fan_speed"), "power": g.get("power_draw"),
                        "plimit": g.get("power_limit"), "hashrate": g.get("hashrate", 0.0), "role": g.get("role"),
                        "lost": False}
        for b, why in self.lost.items():
            slots.setdefault(b, {"bus": b, "index": None, "name": self.gpu_names.get(b) or "การ์ด", "lost": True, "why": why})
        return [slots[b] for b in sorted(slots, key=self._bus_order)]

    def identify_start(self, bus: str) -> None:
        if WINDOWS:
            raise ValueError("Windows สั่งพัดลมผ่าน nvidia-smi ไม่ได้ — ใช้ได้บนเครื่องแฟลช (Linux)")
        if not gpumod.is_admin():
            raise ValueError("ต้องรันด้วยสิทธิ์ root จึงจะสั่งพัดลมได้")
        bus = bus_key(bus)
        g = next((x for x in self.gpus if bus_key(x.get("pci_bus_id")) == bus), None)
        if not g:
            raise ValueError("ไม่พบการ์ดใบนี้ (ใบที่หลุดสั่งพัดลมไม่ได้ — หาใบนี้ได้หลังรีบูตก่อนเริ่มขุด)")
        from . import nvml_oc
        for x in self.gpus:
            nvml_oc.set_fan_quiet(x["pci_bus_id"], 100 if bus_key(x.get("pci_bus_id")) == bus else 30)
        self.identify = {"bus": bus, "until": time.time() + IDENTIFY_SECONDS}
        self.event("info", f"หาการ์ด: พัดลม {g.get('name', '').replace('NVIDIA GeForce ', '')} (PCI {bus}) หมุน 100% "
                           f"ใบอื่นช้าสุด {IDENTIFY_SECONDS} วินาที")

    def _identify_end(self) -> None:
        """คืนพัดลม: ให้การ์ดคุมเอง แล้วถ้าตั้ง FAN ใน OC ไว้ ใส่ค่า OC กลับ · autofan รอบถัดไปคุมต่อเอง"""
        from . import nvml_oc
        self.identify = {}
        for x in self.gpus:
            nvml_oc.set_fan_quiet(x["pci_bus_id"], None)
        getattr(self, "fan_cmd", {}).clear()
        if str(self.oc().get("FAN") or "").strip():
            for line in apply_oc(self):
                self.event("oc", line)
        self.event("info", "หาการ์ดเสร็จ — คืนพัดลมตามเดิมแล้ว")

    @property
    def farm_slots(self) -> dict:
        if not hasattr(self, "_farm_slots"):
            self._farm_slots = load_json(FARM_SLOTS_FILE, {})
            self._farm_slots_lock = threading.Lock()
        return self._farm_slots

    def forget_slot(self, rid: str, bus: str) -> None:
        """ปุ่ม "ลืมใบนี้": การ์ดที่ถอดออกจากเครื่องลูกโดยตั้งใจ → ไม่ขึ้นแดงอีก"""
        _ = self.farm_slots
        with self._farm_slots_lock:
            if (self.farm_slots.get(rid) or {}).get("cards", {}).pop(bus_key(bus), None) is None:
                raise ValueError("ไม่พบการ์ดใบนี้ในรายการที่จำไว้")
            save_json(FARM_SLOTS_FILE, self.farm_slots)
        self._layouts_cache = None
        self.event("info", f"ฟาร์ม: ลืมการ์ด PCI {bus_key(bus)} ของเครื่อง {rid} แล้ว (ถอดออกแล้ว)")

    def farm_layouts(self) -> dict:
        """แผนผังการ์ดของทุกเครื่องในฟาร์ม (ภาพรวมของเครื่องแม่) · เครื่องลูกรุ่นเก่าที่ยังไม่มี "layout" → สร้างจากรายการ gpus
        ถามเครื่องลูกพร้อมกันทุกเครื่อง (timeout 6 วิ) · จำผลไว้ 8 วิ (หน้าเว็บถามทุก 10 วิ หลายหน้าก็ไม่ถามซ้ำ)"""
        cache = getattr(self, "_layouts_cache", None)
        if cache and time.time() - cache[0] < 8:
            return cache[1]
        farm, parent = getattr(self, "farm", None), getattr(self, "parent", None)
        _ = self.farm_slots   # โหลดไฟล์ + lock ก่อนแยกเธรด
        snap = self.snapshot()
        rows = [{"id": farm.id if farm else "", "worker": self.worker(), "self": True, "online": True,
                 "state": self.farm_summary()["state"], "platform": plat.PLATFORM, "ip": "",
                 "can_find": not WINDOWS and gpumod.is_admin(), "layout": snap["layout"], "identify": snap["identify"]}]
        peers = []
        if farm:
            with farm.lock:
                peers = [dict(x) for x in farm.peers.values()]

        def one(pr: dict) -> dict:
            row = {"id": pr["id"], "worker": pr.get("worker") or pr["ip"], "self": False, "ip": pr["ip"], "ver": pr.get("ver") or "",
                   "platform": pr.get("platform"), "state": pr.get("state"), "layout": [], "identify": None,
                   "online": time.time() - pr["seen"] <= FARM_OFFLINE_AFTER, "can_find": False}
            if not row["online"]:
                row["error"] = "ออฟไลน์"
                return row
            key, pw = parent.auth_for(pr) if parent else ("", (self.settings.get("farm_secrets") or {}).get(pr["id"], ""))
            if not key and not pw:
                row["error"] = "ยังไม่ได้จับคู่ — เปิดหน้าเครื่องนี้แล้วใส่รหัสครั้งแรก"
                return row
            code, j = farmctl.call(pr, "/api/state", key=key, password=pw, timeout=6)
            if code != 200 or not isinstance(j, dict):
                row["error"] = "ถามเครื่องนี้ไม่ตอบ (หน้าควบคุมอาจค้าง)" if code == 0 else f"ถามไม่ได้ ({code})"
                return row
            lay = j.get("layout")
            if lay is None:   # แฟลชรุ่นเก่า: ไม่มี layout/ใบที่หลุด → เรียงจาก gpus เท่าที่เห็น
                gl = sorted(j.get("gpus") or [], key=lambda g: self._bus_order(bus_key(g.get("pci_bus_id"))))
                lay = [{"bus": bus_key(g.get("pci_bus_id")), "index": g.get("index"),
                        "name": str(g.get("name", "")).replace("NVIDIA GeForce ", ""), "temp": g.get("temperature_gpu"),
                        "fan": g.get("fan_speed"), "power": g.get("power_draw"), "hashrate": g.get("hashrate", 0.0),
                        "role": g.get("role"), "lost": False} for g in gl]
                row["old"] = True
            # ใบที่เคยเห็นแต่หายไป (หลุดจนไดรเวอร์มองไม่เห็น / ถอดออก / แฟลชรุ่นเก่าที่ไม่ส่งใบหลุด) → แดง "ไม่พบ"
            # 31/12/2026 (Ergo2 จริง): ถอดการ์ดออกแล้วรีบูต → BIOS ไล่เลข PCI ใหม่ ใบถัดไปเลื่อนเลขลงหมด
            # → เครื่องลูกรีบูตมา (เวลาบูตเปลี่ยน) = เริ่มจำชุดการ์ดใหม่ · "ไม่พบ" ใช้เฉพาะการ์ดที่หายระหว่างเครื่องยังเปิดอยู่
            #   (ใบที่หลุดตอนบูต เครื่องลูกรุ่นใหม่รายงานเองผ่าน nvidia-smi อยู่แล้ว)
            boot = time.time() - float((j.get("rig") or {}).get("uptime") or 0)
            with self._farm_slots_lock:
                rec, old_rec = self.farm_slots.get(pr["id"]), self.farm_slots.get(pr["id"])
                if not isinstance(rec, dict) or "cards" not in rec:   # ยังไม่เคยจำ / ไฟล์รูปแบบเดิม (ไม่รู้เวลาบูต) → เริ่มใหม่
                    rec = {"boot": boot, "cards": {}}
                if abs(float(rec.get("boot") or 0) - boot) > 120:
                    rec = {"boot": boot, "cards": {}}
                self.farm_slots[pr["id"]] = rec
                known = rec["cards"]
                before = dict(known)
                known.update({x["bus"]: x["name"] for x in lay if x.get("name")})
                if known != before or rec is not old_rec:
                    try:
                        save_json(FARM_SLOTS_FILE, self.farm_slots)
                    except OSError:
                        pass
            present = {x["bus"] for x in lay}
            lay = sorted(lay + [{"bus": b, "index": None, "name": n, "lost": True, "missing": True,
                                 "why": "ไม่พบการ์ดใบนี้ — หลุดจากบัส หรือถอดออกแล้ว"}
                                for b, n in known.items() if b not in present],
                         key=lambda x: self._bus_order(x["bus"]))
            rig = j.get("rig") or {}
            row.update(layout=lay, identify=j.get("identify"), running=(j.get("miner") or {}).get("running"),
                       can_find=rig.get("platform") not in (None, "windows") and bool(rig.get("admin")) and "layout" in j)
            return row

        if peers:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=min(8, len(peers))) as ex:
                rows += sorted(ex.map(one, peers), key=lambda r: (r["worker"] or "").lower())
        out = {"rows": rows, "parent": bool(parent)}
        self._layouts_cache = (time.time(), out)
        return out

    # ---------- เหรียญคุ้มค่าไฟ ----------
    def best_coins(self) -> dict:
        lay = self.farm_layouts()
        farm = getattr(self, "farm", None)
        table = [r for r in farm.table()["rows"] if r.get("online")] if farm else [{**self.farm_summary(), "self": True}]
        algo_of = {("self" if r.get("self") else r.get("id")): (r.get("algo") or "") for r in table}
        counts: dict[str, int] = {}
        sums: dict[str, dict[str, list]] = {}
        for r in lay["rows"]:
            algo = algo_of.get("self" if r.get("self") else r.get("id"), "")
            srb = next((v[1] for v in coinsmod.SUPPORTED.values() if v[1] == algo), algo)
            for g in r.get("layout") or []:
                if g.get("lost") or not g.get("name"):
                    continue
                k = coinsmod.model_key(g["name"])
                counts[k] = counts.get(k, 0) + 1
                if srb and r.get("running", r.get("self") and self.miner.running) and (g.get("hashrate") or 0) > 0:
                    sums.setdefault(srb, {}).setdefault(k, []).append(float(g["hashrate"]))
        measured = {a: {k: sum(v) / len(v) for k, v in m.items()} for a, m in sums.items()}
        # ค่าไฟ: เครื่องที่ขุดอยู่ใช้วัตต์จริง · เครื่องที่ยังไม่ขุด ประมาณจากรุ่นการ์ด (รายได้นับการ์ดทุกใบ ค่าไฟต้องนับครบด้วย)
        running = {("self" if r.get("self") else r.get("id")) for r in table if r.get("running")}
        watts, est_rigs = 0.0, []
        for r in lay["rows"]:
            key = "self" if r.get("self") else r.get("id")
            row = next((t for t in table if ("self" if t.get("self") else t.get("id")) == key), {})
            if key in running or not r.get("layout"):
                watts += float(row.get("power") or 0)
            else:
                watts += sum(coinsmod.WATT_TABLE.get(coinsmod.model_key(g["name"]), 150)
                             for g in r["layout"] if not g.get("lost") and g.get("name"))
                est_rigs.append(r.get("worker"))
        out = coinsmod.best(counts, measured, watts, float(self.settings.get("farm_kwh_thb", 5)),
                            float(self.settings.get("farm_overhead_pct", 10)))
        wal = {}
        for w in self.wallets:
            wal.setdefault(str(w.get("coin", "")).upper(), w.get("name") or w.get("id"))
        cur = (self.active_fs() or {}).get("coin", "").upper()
        for r in out["rows"]:
            r["wallet"] = wal.get(r["tag"].upper(), "")
            r["current"] = r["tag"].upper() == cur
        out["current"] = cur
        out["rigs"] = len(table)
        out["est_power_rigs"] = est_rigs
        return out

    def apply_coin(self, tag: str) -> dict:
        """ปุ่ม "ส่งให้ทุกเครื่อง": สร้าง flight sheet ของเหรียญนี้ (HeroMiners + wallet ที่มี) → ใช้ที่เครื่องนี้ + ส่งทุกเครื่องลูก"""
        tag = tag.upper()
        if tag not in coinsmod.SUPPORTED:
            raise ValueError(f"ยังไม่รองรับเหรียญ {tag}")
        w = next((x for x in self.wallets if str(x.get("coin", "")).upper() == tag), None)
        if not w:
            raise ValueError(f"ยังไม่มี wallet ของ {tag} — เพิ่มในแท็บ Wallets ก่อน")
        pool = coinsmod.pool_for(tag)
        cur = self.active_fs() or {}
        suffix = cur.get("wallet", "").split(".", 1)[1] if "." in cur.get("wallet", "") else "%WORKER_NAME%"
        fid = f"auto-{tag.lower()}"
        fs = {"id": fid, "name": f"{tag} - HeroMiners (เหรียญคุ้มค่าไฟ)", "coin": tag, "miner": "srbminer",
              "algo": coinsmod.SUPPORTED[tag][1], "pool": pool, "wallet": f"{WAL}.{suffix}", "wallet_id": w["id"],
              "password": "x", "extra": "--disable-cpu", "exe_path": "", "install_url": cur.get("install_url", "")}
        old = next((f for f in self.flightsheets if f["id"] == fid), None)
        if old:
            old.update(fs)
        else:
            self.flightsheets.append(fs)
        self.save_fs()
        self.settings["active_fs"] = fid
        self.save_settings()
        self.write_hive_wallet(fs)
        self.event("info", f"เหรียญคุ้มค่าไฟ: เปลี่ยนเป็น {tag} ({pool}) ทุกเครื่อง")
        if self.miner.running:
            self.restart_mining(f"เปลี่ยนเหรียญเป็น {tag}")
        elif self.mine_wanted or self.settings.get("autostart_miner"):
            try:
                self.start_mining(f"เปลี่ยนเหรียญเป็น {tag}")
            except Exception as e:  # noqa: BLE001
                self.event("warn", f"เริ่มขุด {tag} ไม่ได้: {e}")
        results = [{"rig": self.worker(), "ok": True, "msg": f"ใช้ {tag} แล้ว"}]
        parent, farm = getattr(self, "parent", None), getattr(self, "farm", None)
        if parent and farm:
            rigs = [pid for pid, pr in farm.peers.items() if pr.get("platform") != "windows" and time.time() - pr["seen"] < 120]
            results += parent.push_fs(fs, rigs, True)
        self._layouts_cache = None
        return {"ok": True, "coin": tag, "pool": pool, "results": results}

    def enforce_wallets(self) -> None:
        """31/12/2026 กฎเหล็กของเจ้าของ: กระเป๋าของทุกเครื่องลูกต้องเหมือนเครื่องแม่เสมอ (เรียกทุก 60 วิจาก pair_loop)
        เครื่องที่ยังไม่มี flight sheet หรือขุดเข้ากระเป๋าอื่น → ส่ง flight sheet ของเครื่องแม่ + autofan ให้ทันที + แจ้ง Telegram
        เครื่องที่กำลัง ✨ AI ตั้ง OC อยู่ข้ามไปก่อน · ส่งไม่สำเร็จ = ลองใหม่ทุก 10 นาที"""
        parent, farm, fs = getattr(self, "parent", None), getattr(self, "farm", None), self.active_fs()
        if not (parent and farm and fs):
            return
        try:
            mine = str(self.resolve_fs(fs).get("wallet") or "").split(".")[0]
        except Exception:  # noqa: BLE001
            return
        if not mine:
            return
        tried = getattr(self, "_wallet_tried", {})
        self._wallet_tried = tried
        with farm.lock:
            peers = [dict(x) for x in farm.peers.values()]
        for pr in peers:
            if pr.get("platform") == "windows" or time.time() - pr["seen"] > 60 or time.time() - tried.get(pr["id"], 0) < 600:
                continue
            key, pw = parent.auth_for(pr)
            if not key and not pw:
                continue
            code, st = farmctl.call(pr, "/api/state", key=key, password=pw, timeout=8)
            if code != 200 or (st.get("autotest") or {}).get("running"):
                continue
            theirs = parent.rig_wallet(pr, st)
            if theirs == mine or theirs == "?":
                continue
            name = pr.get("worker") or pr["ip"]
            tried[pr["id"]] = time.time()
            why = "ยังไม่มี flight sheet" if not theirs else f"ขุดเข้ากระเป๋าอื่น ({theirs[:10]}…)"
            try:
                parent.setup_rig(pr["id"], with_ai=False)
                self.event("warn", f"กฎกระเป๋า: {name} {why} → ตั้ง flight sheet ของเครื่องแม่ให้แล้ว")
                self.notify(f"wallet:{pr['id']}", f"🔧 {name}: {why}\nตั้ง \"{fs['name']}\" (กระเป๋าเครื่องแม่) + autofan ให้แล้ว · เริ่มขุดเอง\n"
                            "👉 กด ✨ AI ตั้ง OC ในแท็บฟาร์มเพื่อจูนแรงขุด/ไฟ", cooldown=0)
            except Exception as e:  # noqa: BLE001
                self.event("danger", f"กฎกระเป๋า: ตั้ง {name} ไม่สำเร็จ: {e}")

    def _farm_alerts(self) -> None:
        """เครื่องแม่: เครื่องลูกเงียบเกิน OFFLINE_ALERT / ประกาศว่ามีการ์ดหลุด → แจ้ง Telegram (ครั้งเดียวต่อเหตุการณ์)"""
        farm = getattr(self, "farm", None)
        if not farm or not getattr(self, "parent", None) or time.time() - self.last_farm_alert < 15:
            return
        self.last_farm_alert = now = time.time()
        with farm.lock:
            peers = [dict(p) for p in farm.peers.values()]
        for p in peers:
            pid, name = p["id"], p.get("worker") or p.get("ip")
            st = self.peer_alert.setdefault(pid, {"off": False, "lost": []})
            age = now - p["seen"]
            if age > OFFLINE_ALERT and not st["off"]:
                st["off"] = True
                self.notify(f"off:{pid}", f"🔴 {name} ({p.get('ip')}) ออฟไลน์ {int(age // 60)} นาที\n"
                            "เครื่องค้าง/ดับ/เน็ตหลุด 👉 ไปดูที่เครื่อง ถ้าจอค้างให้กดปิดค้าง 5 วิแล้วเปิดใหม่", cooldown=0)
            elif age <= FARM_OFFLINE_AFTER and st["off"]:
                st["off"] = False
                self.notify(f"on:{pid}", f"✅ {name} กลับมาออนไลน์แล้ว ({p.get('state')})", cooldown=0)
            lost = sorted(p.get("lost") or [])
            if age <= FARM_OFFLINE_AFTER and lost != st["lost"]:
                added = [x for x in lost if x not in st["lost"]]
                if added:
                    self.notify(f"plost:{pid}:{','.join(added)}",
                                f"🔴 {name}: การ์ดหลุด {', '.join(added)}\nเครื่องนั้นสั่งขุดต่อด้วยใบที่เหลือแล้ว (ตอนนี้: {p.get('state')})\n"
                                "👉 รีบูตเครื่อง · ถ้าหลุดซ้ำให้เช็ค riser / สายไฟของใบนั้น", cooldown=3600)
                elif not lost:
                    self.notify(f"plost-ok:{pid}", f"✅ {name}: การ์ดกลับมาครบแล้ว", cooldown=0)
                st["lost"] = lost
                st["lost_since"] = now if lost else 0
            # การ์ดหลุดแล้วเกิน 3 นาทียังขุดไม่ติด = ขุดด้วยใบที่เหลือไม่ได้ → ต้องมีคนไปที่เครื่อง (ครั้งเดียวต่อชั่วโมง)
            if lost and age <= FARM_OFFLINE_AFTER and p.get("state") != "mining" and now - st.get("lost_since", now) > 180:
                self.notify(f"plost-fail:{pid}", f"🔴 {name}: ขุดด้วยใบที่เหลือไม่ได้ — การ์ดที่หลุดทำให้ไดรเวอร์ใช้งานไม่ได้ทั้งเครื่อง\n"
                            "👉 ต้องไปที่เครื่อง: ปิดสวิตช์ค้าง 5 วิ → ถอด/เสียบ riser และสายไฟของใบที่หลุดใหม่ (หรือถอดใบนั้นออก) → เปิดเครื่อง",
                            cooldown=3600)

    def write_hive_wallet(self, fs: dict):
        """เขียน flight sheet ที่ใช้งานกลับเป็น wallet.conf รูปแบบ HiveOS"""
        if fs.get("miner") != "srbminer":
            return
        try:
            fs = self.resolve_fs(fs)
        except RuntimeError:
            return
        hiveconf.write_conf(HIVE / "wallet.conf", {
            "CUSTOM_MINER": "srbminer_custom",
            "CUSTOM_INSTALL_URL": fs.get("install_url", ""),
            "CUSTOM_ALGO": fs.get("algo", ""),
            "CUSTOM_TEMPLATE": fs.get("wallet", ""),
            "CUSTOM_URL": fs.get("pool", ""),
            "CUSTOM_PASS": fs.get("password", "x"),
            "CUSTOM_USER_CONFIG": fs.get("extra", ""),
        }, header=f'### FLIGHT SHEET "{fs.get("name", "")}" ###')

    # ---------- หน้าที่ของการ์ด ----------
    def role_of(self, g: dict) -> str:
        if USB:
            return "mine"
        return (self.settings.get("gpu_roles") or {}).get(bus_key(g.get("pci_bus_id")), "mine")

    def set_role(self, pci_bus_id: str, role: str) -> None:
        if USB:
            raise ValueError("แฟลชไดร์ฟเป็นเครื่องขุดล้วน — การ์ดทุกใบขุดเสมอ")
        if role not in ROLES:
            raise ValueError("หน้าที่ไม่ถูกต้อง")
        roles = dict(self.settings.get("gpu_roles") or {})
        roles[bus_key(pci_bus_id)] = role
        self.settings["gpu_roles"] = roles
        self.save_settings()
        self.write_roles_file()
        g = next((x for x in self.gpus if bus_key(x.get("pci_bus_id")) == bus_key(pci_bus_id)), {})
        self.event("info", f"GPU{g.get('index', '?')} {str(g.get('name', '')).replace('NVIDIA GeForce ', '')}: "
                           f"ตั้งหน้าที่เป็น {ROLES[role]}")
        self.apply_roles()

    def write_roles_file(self) -> None:
        """ไฟล์ให้ Create-ai อ่าน: การ์ดไหนขุดตลอด (ไม่ให้ AI ใช้) การ์ดไหนให้ AI ใช้ได้"""
        if USB:
            return
        try:
            gpus = {bus_key(g.get("pci_bus_id")): {"index": g.get("index"), "name": g.get("name"),
                                                   "role": self.role_of(g)} for g in self.gpus}
            save_json(ROLES_FILE, {"roles": self.settings.get("gpu_roles") or {}, "gpus": gpus,
                                   "updated": time.time()})
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    def write_mining_status(self) -> None:
        """การ์ดที่กำลังขุดอยู่จริงตอนนี้ (PCI bus) → Create-ai รอจนการ์ดของมันไม่อยู่ในรายการก่อนโหลดโมเดล"""
        if USB:  # ไม่มี Create-ai · ไม่เขียนไฟล์ทุก 3 วินาที (แฟลชสึก)
            return
        buses: list[str] = []
        if self.miner.running:
            if self.miner.gpu_ids is None:
                buses = [bus_key(g.get("pci_bus_id")) for g in self.gpus]
            else:
                inv = {v: k for k, v in self.miner.list_devices().items()}
                buses = [inv[i] for i in self.miner.gpu_ids if i in inv]
        try:
            # ai_ready (30/11/2026): AI ขอการ์ดแล้ว + miner หยุดบนการ์ดแบ่งเวลา + คืนค่า OC เสร็จ (oc_for_ai ทำในรอบเดียวกันก่อน
            # เขียนไฟล์นี้) → Create-ai รอค่านี้ก่อนโหลดโมเดล (เดิมโหลดทันทีขณะ miner ยังขุด + ล็อก clock → 3090 ค้าง)
            auto_bus = {bus_key(g.get("pci_bus_id")) for g in self.gpus if self.role_of(g) == "auto"}
            save_json(DATA / "mining_status.json", {"mining_buses": buses, "updated": time.time(),
                                                    "ai_busy": self.ai_reason,
                                                    "ai_buses": sorted(self.ai_buses),
                                                    "ai_ready": bool(self.ai_reason) and not (set(buses) & auto_bus & set(self.ai_buses))
                                                    and not (self.miner.running and not self.gpus)})
        except Exception:  # noqa: BLE001
            pass

    def mining_targets(self) -> tuple[list[int] | None, bool]:
        """(รหัสการ์ด SRBMiner ที่ให้ขุด หรือ None = ทุกใบ, มีการ์ดให้ขุดไหม)
        ขุด = หน้าที่ mine + หน้าที่ auto ตอน AI ว่าง · ai = ไม่ขุดเลย"""
        paused = time.time() - self.ai_last_busy < RESUME_DELAY
        if not self.gpus:  # อ่านการ์ดไม่ได้: AI ใช้อยู่ = ไม่ขุด (เดิมขุดทุกใบทับงาน AI) · AI ว่าง = ขุดทุกใบ
            return ([], False) if paused else (None, True)
        def card_paused(g):   # 26/12/2026: พักเฉพาะการ์ดที่ AI ใช้ภายใน RESUME_DELAY วินาทีล่าสุด
            return time.time() - self.ai_bus_last.get(bus_key(g.get("pci_bus_id")), 0.0) < RESUME_DELAY
        want = [g for g in self.gpus if self.role_of(g) == "mine" or (self.role_of(g) == "auto" and not card_paused(g))]
        if not want:
            return [], False
        if len(want) == len(self.gpus):
            return None, True
        devs = self.miner.list_devices()
        ids = sorted({devs[bus_key(g.get("pci_bus_id"))] for g in want if bus_key(g.get("pci_bus_id")) in devs})
        if not ids:  # จับคู่การ์ดกับ SRBMiner ไม่ได้ → ปลอดภัยไว้ก่อน: ไม่ขุด (ไม่แย่งการ์ด AI)
            return [], False
        return ids, True

    def apply_roles(self) -> None:
        """เรียกทุกรอบ loop: AI เริ่มใช้การ์ด → หยุดขุดการ์ดแบ่งเวลา · AI ว่างครบ RESUME_DELAY → ขุดต่อ"""
        if not self.gpus or any(self.role_of(g) == "auto" for g in self.gpus):
            buses, reason = ai_busy_buses()
            if reason and not buses:            # มีงานแต่ระบุการ์ดไม่ได้ → ปลอดภัยไว้ก่อน: ทุกใบ
                buses = {bus_key(g.get("pci_bus_id")) for g in self.gpus}
        else:
            buses, reason = set(), ""
        now = time.time()
        for b in buses:
            self.ai_bus_last[b] = now
        self.ai_buses = buses
        if reason:
            if not self.ai_reason:
                self.event("info", f"AI เริ่มใช้การ์ด ({reason}) — พักการขุดบนการ์ดแบ่งเวลา")
            self.ai_last_busy = time.time()
        elif self.ai_reason:
            self.event("info", f"AI ว่างแล้ว — จะกลับมาขุดใน {RESUME_DELAY} วินาที ถ้ายังว่างอยู่")
        self.ai_reason = reason
        if not self.mine_wanted or self.critical_stop or self.autotest.get("running"):
            return
        fs = self.active_fs()
        if not fs:
            return
        ids, any_gpu = self.mining_targets()
        if not any_gpu:
            if self.miner.running:
                self.miner.stop()
                self.event("stop", "พักขุด: ไม่มีการ์ดที่ตั้งให้ขุดตอนนี้ (AI ใช้อยู่ / ตั้งเป็น AI ทั้งหมด)")
                self.oc_for_ai()
            self.role_stopped = True
            return
        if self.miner.running and ids != self.miner.gpu_ids:
            self.event("restart", "เปลี่ยนการ์ดที่ขุด: " + ("ทุกใบ" if ids is None else f"SRBMiner GPU {ids}"))
            self.miner.restart(self.resolve_fs(fs), self.worker(), ids)
        elif not self.miner.running and self.role_stopped:
            self.role_stopped = False
            if self.oc_reset_for_ai and self.settings.get("apply_oc_on_start"):  # ใส่ OC ขุดกลับก่อนเริ่ม miner
                self.oc_reset_for_ai = False
                try:
                    self.apply_oc_profile(self.oc_profile_for(fs))
                except Exception as e:  # noqa: BLE001
                    self.event("warn", f"ใส่ OC กลับไม่สำเร็จ: {e}")
            self.miner.start(self.resolve_fs(fs), self.worker(), ids)
            self.event("start", "กลับมาขุดต่อ (AI ว่างแล้ว)")

    def oc_for_ai(self) -> None:
        """29/11/2026: OC ขุดล็อกแรม 3090 ที่ 5001 MHz (ปกติ 9751) + core 1650 → งานวิดีโอ AI ช้าลงมาก
        AI ใช้การ์ด = คืนค่าปกติ (clock/แรม/power limit เดิม) · กลับมาขุด = ใส่ OC ขุดกลับ (apply_roles)"""
        if not self.settings.get("oc_applied"):
            return
        try:
            log = gpumod.reset_oc(self.gpus) if gpumod.is_admin() else oc_task.run_via_task("reset")
            self.oc_reset_for_ai = True
            self.event("oc", "คืนค่า OC ปกติให้งาน AI: " + " · ".join(log))
        except Exception as e:  # noqa: BLE001
            self.event("warn", f"คืนค่า OC ให้ AI ไม่สำเร็จ: {e}")

    # ---------- การขุด ----------
    def start_mining(self, reason="ผู้ใช้สั่ง"):
        fs = self.active_fs()
        if not fs:
            raise RuntimeError("ยังไม่ได้เลือก flight sheet")
        rfs = self.resolve_fs(fs)
        if self.settings.get("apply_oc_on_start"):
            self.apply_oc_profile(self.oc_profile_for(fs))
        self.critical_stop = False
        self.low_since = None
        self.mine_wanted = True
        ids, any_gpu = self.mining_targets()
        if not any_gpu:  # การ์ดทุกใบตั้งเป็น AI หรือ AI กำลังใช้การ์ดแบ่งเวลา → รอ แล้วเริ่มให้เอง
            self.role_stopped = True
            self.event("info", f"รอเริ่มขุด ({reason}): ตอนนี้ไม่มีการ์ดที่ให้ขุด — จะเริ่มเองเมื่อ AI ว่าง")
            return
        self.role_stopped = False
        self.miner.start(rfs, self.worker(), ids)
        self.event("start", f"เริ่มขุด \"{fs['name']}\" ({reason})"
                            + ("" if ids is None else f" · เฉพาะ SRBMiner GPU {ids}"))

    def stop_mining(self, reason="ผู้ใช้สั่ง"):
        was = self.miner.running
        self.miner.stop()
        self.low_since = None
        self.mine_wanted = False
        self.role_stopped = False
        if was:
            self.event("stop", f"หยุดขุด ({reason})")

    def restart_mining(self, reason="ผู้ใช้สั่ง"):
        fs = self.active_fs()
        if not fs:
            raise RuntimeError("ยังไม่ได้เลือก flight sheet")
        rfs = self.resolve_fs(fs)
        self.event("restart", f"รีสตาร์ท miner ({reason})")
        prof = self.oc_profile_for(fs)
        if self.settings.get("apply_oc_on_start") and self.settings.get("oc_applied") != prof["id"]:
            self.miner.stop()  # เปลี่ยนเหรียญ → เปลี่ยน OC ก่อนเริ่ม miner ใหม่
            self.apply_oc_profile(prof)
        self.mine_wanted = True
        ids, any_gpu = self.mining_targets()
        if not any_gpu:
            self.miner.stop()
            self.role_stopped = True
            return
        self.miner.restart(rfs, self.worker(), ids)

    # ---------- loop ----------
    def loop(self):
        last_hist = 0.0
        was_running = False
        while True:
            try:
                # 30/11/2026: nvidia-smi ใต้โหลดช้า ~8 วิ เกิน timeout → ได้รายการว่าง → ไม่มีการ์ด "แบ่งเวลา" → ai_busy ว่าง
                # → ขุดทุกการ์ดทับงาน AI จน 3090 ค้าง (nvlddmkm 153) · อ่านไม่ได้ = ใช้รายการล่าสุดที่อ่านได้
                fresh = gpumod.query()
                if fresh:
                    self.gpus, self.gpus_fail = fresh, 0
                else:
                    self.gpus_fail = getattr(self, 'gpus_fail', 0) + 1
                self.stats = self.miner.stats()
                now = time.time()
                if now - last_hist >= 10:
                    last_hist = now
                    power = sum((g.get("power_draw") or 0) for g in self.gpus)
                    self.history.append([int(now), round(self.stats["total"], 3), round(power, 1)])
                self._autofan()
                self._watchdog(was_running)
                with self.lock:
                    self._lost_gpus()
                    self.apply_roles()
                    self.write_mining_status()
                    if not self.gpus_seen and self.gpus:
                        self.gpus_seen = True
                        self.write_roles_file()  # ชื่อ/ลำดับการ์ดล่าสุดให้ Create-ai
                was_running = self.miner.running
                self._farm_alerts()
            except Exception:
                traceback.print_exc()
            time.sleep(3)

    def _autofan(self):
        af = self.autofan()
        if not WINDOWS:
            self._fan_control(af)
        try:
            crit = float(af.get("CRITICAL_TEMP") or 0)
        except ValueError:
            crit = 0
        if not crit:
            return
        if not self.miner.running:
            self._cool_resume(crit)
            return
        self._heat_throttle(crit)
        hot = [g for g in self.gpus if (g.get("temperature_gpu") or 0) >= crit]
        if hot:
            self.critical_stop = True
            self.cool_since = None
            self.stop_mining(f"GPU{hot[0]['index']} ร้อนถึง {hot[0]['temperature_gpu']:.0f}°C ≥ CRITICAL_TEMP {crit:.0f}°C")
            stops = [t for t in getattr(self, "heat_stops", []) if time.time() - t < 3600] + [time.time()]
            self.heat_stops = stops
            if len(stops) > COOL_MAX_RESUMES:
                self.event("danger", f"ตัดเพราะร้อน {len(stops)} ครั้งใน 1 ชม. — หยุดจริง รอคนดูที่เครื่อง (กดเริ่มขุดเองเมื่อแก้แล้ว)")
                self.notify("heatstop", f"🔥 {self.worker()}: ตัดเพราะร้อน {len(stops)} ครั้งใน 1 ชม. หยุดขุดไว้ก่อน\n"
                            "👉 เช็คการระบายอากาศ/ฝุ่น/พัดลมของการ์ด", cooldown=3600)
            else:
                self.event("danger", f"หยุดขุดเพราะอุณหภูมิวิกฤต — จะกลับมาขุดเองเมื่อเย็นกว่า {crit - 15:.0f}°C ครบ {COOL_RESUME // 60} นาที")

    def _heat_throttle(self, crit: float) -> None:
        """31/12/2026: ฟาร์มนี้ร้อนวนทีละใบ (แก้ใบหนึ่ง อีกใบขึ้น 85°C ตัดทั้งเครื่อง) → ใบไหนถึง CRITICAL_TEMP-3
        ลด power limit ใบนั้นลง 10 W (ไม่ต่ำกว่าค่าต่ำสุดของการ์ด) แล้วจำลงโปรไฟล์ OC ที่ใช้อยู่ · ต้องเป็น root/Admin"""
        if not gpumod.is_admin():
            return
        last = getattr(self, "heat_last", {})
        self.heat_last = last
        for g in self.gpus:
            t, i = g.get("temperature_gpu") or 0, g.get("index")
            pl, lo = g.get("power_limit"), g.get("power_min_limit") or 100
            if t < crit - HEAT_MARGIN or not pl or time.time() - last.get(i, 0) < HEAT_EVERY:
                continue
            # 31/12/2026 (Keekimaru จริง): เปิดเครื่องใหม่ 4 ใบไต่จาก 60 → 85°C ใน 30 วิ ลดทีละ 10 W ไม่ทัน → ใกล้จุดตัดลดแรงกว่า
            new = int(max(lo, pl - (HEAT_STEP_HOT if t >= crit - 1 else HEAT_STEP)))
            if new >= pl:
                # 01/01/2027 (Saiwasun ใบ …a13af6130e9f): power limit ชนค่าต่ำสุดของการ์ดแล้ว (3060 Ti 100 W / 2060 125 W) ยังร้อน
                # → ลดความเร็ว core ที่ล็อกไว้ลงทีละ 100 MHz (ไม่ต่ำกว่า 900) แล้วจำลงโปรไฟล์
                clk = int(g.get("clocks_gr") or 0)
                if clk <= 1000:
                    continue
                newc = max(900, (clk - 100) // 25 * 25)
                last[i] = time.time()
                ok, msg = gpumod._run(["-i", str(i), "-lgc", f"0,{newc}"])
                if not ok:
                    self.event("warn", f"ลด core GPU{i} ไม่สำเร็จ: {msg[:120]}")
                    continue
                self.event("oc", f"GPU{i} ร้อน {t:.0f}°C · power limit ต่ำสุดแล้ว → ล็อก core {clk} → {newc} MHz")
                prof = next((x for x in self.oc_profiles if x["id"] == self.settings.get("oc_applied")), None)
                if prof is not None:
                    n = max(len(self.gpus), i + 1)
                    vals = str(prof.get("LCLOCK") or "").split()
                    vals = (vals + [vals[-1] if vals else "0"] * n)[:n] if len(vals) < n else vals
                    vals[i] = str(newc)
                    prof["LCLOCK"] = " ".join(vals)
                    self.save_oc_profiles()
                    try:
                        hiveconf.write_conf(HIVE / "nvidia-oc.conf", {"LCLOCK": prof["LCLOCK"]})
                    except OSError:
                        pass
                continue
            last[i] = time.time()
            ok, msg = gpumod._run(["-i", str(i), "-pl", str(new)])
            if not ok:
                self.event("warn", f"ลดไฟ GPU{i} ไม่สำเร็จ: {msg[:120]}")
                continue
            self.event("oc", f"GPU{i} ร้อน {t:.0f}°C → ลด power limit {pl:.0f} → {new} W (กันตัดทั้งเครื่องที่ {crit:.0f}°C)")
            prof = next((x for x in self.oc_profiles if x["id"] == self.settings.get("oc_applied")), None)
            if prof is not None:   # จำค่าใหม่ ให้รีสตาร์ต/เปิดเครื่องใหม่แล้วไม่กลับไปร้อนอีก
                vals = str(prof.get("PLIMIT") or "").split()
                n = max(len(self.gpus), i + 1)
                vals = (vals + [vals[-1] if vals else str(int(pl))] * n)[:n] if len(vals) < n else vals
                vals[i] = str(new)
                prof["PLIMIT"] = " ".join(vals)
                self.save_oc_profiles()
                try:
                    hiveconf.write_conf(HIVE / "nvidia-oc.conf", {"PLIMIT": prof["PLIMIT"]})
                except OSError:
                    pass

    def _cool_resume(self, crit: float) -> None:
        """ถูกตัดเพราะร้อน → เย็นกว่า CRITICAL_TEMP-15 ต่อเนื่อง COOL_RESUME วินาที → เริ่มขุดเอง (ไม่เกิน COOL_MAX_RESUMES ครั้ง/ชม.)"""
        if not self.critical_stop or len([t for t in getattr(self, "heat_stops", []) if time.time() - t < 3600]) > COOL_MAX_RESUMES:
            return
        temps = [g.get("temperature_gpu") or 0 for g in self.gpus]
        if not temps or max(temps) >= crit - 15:
            self.cool_since = None
            return
        if not getattr(self, "cool_since", None):
            self.cool_since = time.time()
            return
        if time.time() - self.cool_since >= COOL_RESUME:
            self.cool_since = None
            try:
                self.start_mining(f"เย็นลงแล้ว (สูงสุด {max(temps):.0f}°C)")
            except Exception as e:  # noqa: BLE001
                self.event("danger", f"กลับมาขุดหลังเย็นลงไม่ได้: {e}")

    def _fan_control(self, af: dict) -> None:
        """Linux: คุมพัดลมตามอุณหภูมิเป้าหมายแบบ HiveOS autofan (ENABLED/TARGET_TEMP/MIN_FAN/MAX_FAN ใน autofan.conf)
        ทุกรอบ loop (3 วิ) ขยับทีละนิด: ร้อนกว่าเป้า → เพิ่มเร็ว · เย็นกว่าเป้า → ลดช้า ๆ (กันพัดลมแกว่ง)"""
        from . import nvml_oc
        if self.identify:
            if time.time() < self.identify["until"]:
                return                      # กำลังหาการ์ด: ปล่อยพัดลมตามที่ตั้งไว้ ไม่ให้ autofan แย่ง
            self._identify_end()
        def num(k, d):
            try:
                return float(af.get(k) or d)
            except ValueError:
                return d
        on = af.get("ENABLED") == "1" and num("TARGET_TEMP", 0) > 0 and gpumod.is_admin()
        fans = getattr(self, "fan_cmd", {})
        self.fan_cmd = fans
        if not on:
            if fans:  # เพิ่งปิด autofan → คืนพัดลมให้การ์ดคุมเอง
                for bus in list(fans):
                    nvml_oc.set_fan_quiet(bus, None)
                fans.clear()
                self.event("info", "ปิด autofan — คืนพัดลมให้การ์ดคุมเอง")
            return
        target, lo, hi = num("TARGET_TEMP", 60), num("MIN_FAN", 30), num("MAX_FAN", 100)
        lo, hi = max(30, min(lo, 100)), max(30, min(hi, 100))
        for g in self.gpus:
            t, bus = g.get("temperature_gpu"), g.get("pci_bus_id")
            if not isinstance(t, (int, float)) or not bus:
                continue
            cur = fans.get(bus)
            if cur is None:
                cur = g.get("fan_speed") if isinstance(g.get("fan_speed"), (int, float)) else lo
            err = t - target
            step = max(-2.0, min(8.0, err * (1.5 if err > 0 else 0.5))) if abs(err) >= 1 else 0
            new = max(lo, min(hi, cur + step))
            if bus not in fans or abs(new - cur) >= 1:
                if nvml_oc.set_fan_quiet(bus, int(round(new))):
                    if bus not in fans:
                        self.event("info", f"autofan คุมพัดลม GPU{g['index']} (เป้า {target:.0f}°C · {lo:.0f}–{hi:.0f}%)")
                    fans[bus] = new
                elif bus not in fans:
                    fans[bus] = new  # ตั้งไม่ได้ (การ์ดไม่รองรับ) → ไม่ลองซ้ำทุกรอบให้ log รก

    def _watchdog(self, was_running: bool):
        rig = self.rig()
        s = self.settings
        if rig.get("WD_ENABLED") != "1":
            return
        fs = self.active_fs()
        # miner ปิดตัวเอง
        crashed = was_running and self.miner.proc is not None and not self.miner.running
        now = time.time()
        if crashed and fs and s.get("wd_restart_on_crash") and not self.critical_stop:
            # 28/12: บน rig ที่ยังไม่มีเน็ต miner ปิดตัวทุก 3 วิ → เปิดใหม่ถี่จน log ท่วม
            # → นัดเปิดใหม่แบบเว้นระยะทวีคูณ 5 วิ → สูงสุด 5 นาที (ทำงานนานเกิน 5 นาทีแล้วปิด = เริ่มนับใหม่)
            ran = now - (self.miner.started_at or now)
            self.crash_streak = 1 if ran > 300 else getattr(self, "crash_streak", 0) + 1
            wait = min(300, 5 * 2 ** (self.crash_streak - 1))
            self.crash_next = now + wait
            tail = " | ".join(l.split("] ", 1)[-1] for l in self.miner.tail(3))[-300:]
            self.event("warn", f"Watchdog: miner ปิดตัวเอง (ครั้งที่ {self.crash_streak}) — เริ่มใหม่ใน {wait} วินาที"
                       + (f" · ล่าสุด: {tail}" if tail else ""))
            return
        due = getattr(self, "crash_next", 0)
        if due and now >= due and not self.miner.running:
            self.crash_next = 0
            if not fs or not s.get("wd_restart_on_crash") or self.critical_stop or not self.mine_wanted:
                return
            try:
                ids, any_gpu = self.mining_targets()
                if any_gpu:
                    self.miner.restarts += 1
                    self.miner.start(self.resolve_fs(fs), self.worker(), ids)
                else:
                    self.role_stopped = True
            except Exception as e:  # noqa: BLE001
                self.event("danger", f"Watchdog เริ่ม miner ไม่ได้: {e}")
            return
        minhash = float(s.get("wd_minhash") or 0) * UNITS.get(s.get("wd_minhash_unit", "MH"), 1)
        if not minhash or not self.miner.running or not self.miner.started_at:
            self.low_since = None
            return
        if time.time() - self.miner.started_at < 120:  # ให้เวลาวอร์มอัพ
            return
        if self.stats["total"] >= minhash:
            self.low_since = None
            return
        if self.low_since is None:
            self.low_since = time.time()
            self.event("warn", f"Watchdog: hashrate ต่ำกว่าเกณฑ์ ({self.stats['total']:.2f} H/s)")
        low_min = (time.time() - self.low_since) / 60
        try:
            wd_reboot = float(rig.get("WD_REBOOT") or 0)
            wd_miner = float(rig.get("WD_MINER") or 0)
        except ValueError:
            wd_reboot, wd_miner = 0, 0
        if wd_reboot and low_min >= wd_reboot and s.get("wd_reboot_enabled"):
            self.event("danger", f"Watchdog: hashrate ต่ำนาน {low_min:.0f} นาที — รีบูตเครื่องใน 60 วินาที")
            self.stop_mining("watchdog reboot")
            if WINDOWS:
                subprocess.run(["shutdown", "/r", "/t", "60", "/c", "HiveOS-Win watchdog reboot"], capture_output=True)
            else:
                subprocess.run(["shutdown", "-r", "+1", "Rig watchdog reboot"], capture_output=True)
            self.low_since = None
        elif wd_miner and low_min >= wd_miner and (time.time() - self.miner.started_at) / 60 >= wd_miner:
            self.restart_mining(f"watchdog: hashrate ต่ำนาน {low_min:.0f} นาที")
            # นับเวลาต่อสำหรับ reboot (ไม่รีเซ็ต low_since)

    # ---------- ฟาร์ม (สรุปสถานะที่ประกาศให้ rig เครื่องอื่นใน LAN) ----------
    def farm_summary(self) -> dict:
        st, mi, fs = self.stats, self.miner, self.active_fs() or {}
        temps = [g["temperature_gpu"] for g in self.gpus if isinstance(g.get("temperature_gpu"), (int, float))]
        if mi.running:
            state = "mining"
        elif self.critical_stop:
            state = "hot"
        elif self.mine_wanted and self.role_stopped:
            state = "waiting"
        elif not fs:
            state = "no_fs"
        else:
            state = "stopped"
        return {
            "worker": self.worker(), "port": int(self.settings.get("port") or 8080), "platform": plat.PLATFORM,
            "running": mi.running, "state": state, "hashrate": st["total"] if mi.running else 0.0,
            "algo": st.get("algo") or fs.get("algo") or "", "coin": fs.get("coin") or "",
            "gpus": len(self.gpus), "max_temp": max(temps) if temps else None,
            # 02/01/2027: จำนวนการ์ดที่กำลังขุดจริง (แบ่งเวลากับ AI = บางใบพัก) → ช่อง "การ์ดจอทำงาน" ในแท็บฟาร์ม
            "mining_gpus": (len(mi.gpu_ids) if mi.gpu_ids is not None else len(self.gpus)) if mi.running else 0,
            "power": round(sum((g.get("power_draw") or 0) for g in self.gpus), 1),
            "accepted": st["accepted"], "rejected": st["rejected"],
            "mining_for": time.time() - mi.started_at if mi.running and mi.started_at else 0,
            "uptime": time.time() - self.boot,
            "pair": farmctl.fingerprint(self.settings.get("farm_key") or ""),
            "ver": APP_VERSION,
            # 31/12/2026: การ์ดที่หลุดอยู่ → เครื่องแม่แจ้ง Telegram แทน (เครื่องแฟลชไม่มี token)
            "lost": [f"{self.gpu_names.get(b) or 'การ์ด'} (PCI {b})" for b in sorted(self.lost)][:8],
        }

    # ---------- snapshot ----------
    def snapshot(self) -> dict:
        rig = self.rig()
        st = self.stats
        gpus = []
        for g in self.gpus:
            hr = 0.0
            for gid, info in st["per_gpu"].items():
                if info.get("bus") is not None and info["bus"] == g.get("bus"):
                    hr = info["hashrate"]
                    break
            else:
                if g["index"] in st["per_gpu"]:
                    hr = st["per_gpu"][g["index"]]["hashrate"]
                elif len(self.gpus) == 1 and st["per_gpu"]:
                    hr = next(iter(st["per_gpu"].values()))["hashrate"]
            gpus.append({**g, "hashrate": hr, "role": self.role_of(g)})
        fs = self.active_fs()
        return {
            "rig": {
                "worker": self.worker(), "rig_id": rig.get("RIG_ID", ""), "farm_id": rig.get("FARM_ID", ""),
                "timezone": rig.get("TIMEZONE", ""), "hostname": socket.gethostname(),
                "repo_ver": (HIVE / "RepoVer").read_text().strip() if (HIVE / "RepoVer").exists() else "",
                "admin": gpumod.is_admin(), "oc_ready": self.oc_ready, "uptime": time.time() - self.boot,
                "platform": plat.PLATFORM, "ips": local_ips(),
            },
            "miner": {
                "running": self.miner.running, "started_at": self.miner.started_at,
                "restarts": self.miner.restarts, "installed": str(self.miner.find_srbminer() or ""),
                "download": self.miner.download_state, "critical_stop": self.critical_stop,
                "wanted": self.mine_wanted, "role_stopped": self.role_stopped, "gpu_ids": self.miner.gpu_ids,
            },
            "ai": {"busy": self.ai_reason, "resume_in": max(0, int(RESUME_DELAY - (time.time() - self.ai_last_busy)))
                   if self.ai_last_busy else 0, "roles": ROLES},
            "stats": st,
            "gpus": gpus,
            "layout": self.layout(gpus),
            "identify": {"bus": self.identify["bus"], "left": max(0, int(self.identify["until"] - time.time()))}
            if self.identify else None,
            "power": sum((g.get("power_draw") or 0) for g in self.gpus),
            "fs": fs,
            "watchdog": {"enabled": rig.get("WD_ENABLED") == "1", "low_since": self.low_since},
            "events": list(self.events)[:30],
        }


STATE: State
APP_VERSION = farmctl.bundle_version(BASE)   # ลายนิ้วมือของโปรแกรม (app + หน้าเว็บ) — เครื่องแม่ใช้ดูว่าเครื่องลูกล้าสมัยไหม


def system_diag() -> dict:
    """สรุปสุขภาพเครื่อง: การ์ดที่ระบบเห็น · ข้อความ kernel เรื่อง NVIDIA/Xid/PCIe/เน็ต · บริการที่ล้ม"""
    def run(cmd, limit=6000):
        try:
            return subprocess.run(cmd, capture_output=True, text=True, timeout=20).stdout[-limit:]
        except Exception as e:  # noqa: BLE001
            return f"({e})"
    if WINDOWS:
        return {"ok": False, "error": "ใช้ได้เฉพาะเครื่องแฟลช (Linux)"}
    return {"ok": True,
            "gpus_pci": run(["sh", "-c", "lspci -nn | grep -iE 'vga|3d controller'"]),
            "nvidia_smi": run(["nvidia-smi", "-L"]),
            "kernel": run(["sh", "-c", "dmesg | grep -iE 'nvrm|xid|nvidia|pcie|aer|fallen|r8169|link is|oom' | tail -n 80"]),
            "failed": run(["systemctl", "--failed", "--no-pager"]),
            "uptime": run(["uptime"])}


def local_ips() -> list[str]:
    """IP ของเครื่องใน LAN (ไว้บอกผู้ใช้ว่าเปิดจากมือถือ/เครื่องอื่นที่ไหน)"""
    ips = []
    try:
        u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        u.connect(("10.255.255.255", 1))  # ไม่ได้ส่งจริง แค่ให้ OS เลือก interface
        ips.append(u.getsockname()[0])
        u.close()
    except OSError:
        pass
    return [ip for ip in dict.fromkeys(ips) if not ip.startswith("127.")]


class Handler(BaseHTTPRequestHandler):
    server_version = "HiveOS-Win/1.0"

    def log_message(self, fmt, *args):
        pass

    # ---------- helpers ----------
    def _send(self, code: int, body: bytes, ctype="application/json; charset=utf-8", extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data, code=200):
        self._send(code, json.dumps(data, ensure_ascii=False).encode("utf-8"))

    def _is_local(self) -> bool:
        """เปิดจากเครื่องนี้ตรง ๆ (ไม่ผ่าน tailscale serve / proxy)"""
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
        proxied = any(self.headers.get(h) for h in ("X-Forwarded-For", "Forwarded", "Tailscale-User-Login"))
        return self.client_address[0] in ("127.0.0.1", "::1") and host in ("127.0.0.1", "localhost") and not proxied

    def _auth_ok(self) -> bool:
        if self._is_local():
            return True
        if farmctl.key_ok(STATE.settings, self.headers.get("X-Farm-Key", "")):  # เครื่องแม่ที่จับคู่แล้ว
            return True
        pw = STATE.settings.get("web_password") or ""
        if not pw:
            return False
        h = self.headers.get("Authorization", "")
        if h.startswith("Basic "):
            try:
                _, given = base64.b64decode(h[6:]).decode().split(":", 1)
                return hmac.compare_digest(given, pw)
            except Exception:
                return False
        return False

    def _deny(self):
        if STATE.settings.get("web_password"):
            self._send(401, b'{"error":"login required"}', extra={"WWW-Authenticate": 'Basic realm="HiveOS-Win"'})
        else:
            self._send(403, "ยังไม่ได้ตั้งรหัสผ่านเว็บ — เข้าได้จากเครื่อง PC เท่านั้น (ตั้งในแท็บ ตั้งค่า)".encode(), "text/plain; charset=utf-8")

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > 1_000_000:
            raise ValueError("body ใหญ่เกินไป")
        return json.loads(self.rfile.read(n) or b"{}")

    # ---------- เครื่องแม่เปิดหน้าเครื่องลูกให้ (/rig/<farm id>/...) ----------
    # หน้าเว็บ (index/app.js/style.css) เสิร์ฟจากเครื่องนี้ · เฉพาะ /api/ ส่งต่อไปเครื่องลูกในวง LAN พร้อมรหัสที่จำไว้
    # → ผู้ใช้เข้าเครื่องแม่ทาง Tailscale ครั้งเดียวก็ดู/คุมทุก rig ได้ ไม่ต้องใส่รหัสทีละเครื่อง
    RIG_RE = __import__("re").compile(r"^/rig/([0-9a-f]{6,32})(/.*)?$")

    def _rig_proxy(self, method: str) -> bool:
        """คืน True ถ้าจัดการคำขอนี้แล้ว (เป็นเส้นทาง /rig/...)"""
        path = urlparse(self.path).path
        m = self.RIG_RE.match(path)
        if not m:
            return False
        rid, rest = m.group(1), m.group(2)
        farm = getattr(STATE, "farm", None)
        if farm and rid == farm.id:  # ตัวเอง → หน้าหลัก
            self._send(302, b"", "text/plain", {"Location": "/"})
            return True
        if rest is None:
            self._send(302, b"", "text/plain", {"Location": f"/rig/{rid}/"})
            return True
        if rest in ("/", "/index.html", "/app.js", "/style.css"):
            if method != "GET":
                self._json({"error": "bad request"}, 400)
                return True
            f = WEB / ("index.html" if rest == "/" else rest.lstrip("/"))
            ctype = (mimetypes.guess_type(str(f))[0] or "text/plain") + "; charset=utf-8"
            self._send(200, f.read_bytes(), ctype)
            return True
        if not rest.startswith("/api/") or rest.startswith("/api/farm/secret"):
            self._send(404, b"not found", "text/plain")
            return True
        peer = (farm.peers.get(rid) if farm else None)
        if not peer or time.time() - peer["seen"] > 120:
            self._json({"error": "เครื่องนี้ออฟไลน์ หรือยังไม่เห็นในวง LAN"}, 502)
            return True
        parent = getattr(STATE, "parent", None)
        fkey, pw = parent.auth_for(peer) if parent else ("", (STATE.settings.get("farm_secrets") or {}).get(rid))
        name = peer.get("worker") or peer["ip"]
        if not fkey and not pw:
            self._json({"error": f"ใส่รหัสผ่านเว็บของ {name} ครั้งแรกครั้งเดียว", "farm_auth": rid, "rig": name}, 403)
            return True
        import urllib.request
        q = urlparse(self.path).query
        url = f"http://{peer['ip']}:{peer['port']}{rest}" + (f"?{q}" if q else "")
        data = self._body_raw() if method == "POST" else None
        hdr = {"Content-Type": self.headers.get("Content-Type") or "application/json", "X-Hive": "1"}
        if fkey:
            hdr["X-Farm-Key"] = fkey
        else:
            hdr["Authorization"] = "Basic " + base64.b64encode(f"rig:{pw}".encode()).decode()
        req = urllib.request.Request(url, data=data, method=method, headers=hdr)
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                body, code, ctype = r.read(), r.status, r.headers.get("Content-Type") or "application/json"
        except urllib.error.HTTPError as e:
            body, code, ctype = e.read(), e.code, e.headers.get("Content-Type") or "application/json"
            if code == 401:  # รหัสที่จำไว้ใช้ไม่ได้แล้ว (เปลี่ยนรหัสที่เครื่องลูก) → ขอใหม่ · ห้ามส่ง 401 ต่อ (เบราว์เซอร์จะเด้งถามรหัส)
                self._json({"error": f"รหัสผ่านของ {name} เปลี่ยนแล้ว — ใส่ใหม่", "farm_auth": rid, "rig": name}, 403)
                return True
        except Exception as e:  # noqa: BLE001
            self._json({"error": f"ติดต่อ {name} ไม่ได้: {e}"}, 502)
            return True
        self._send(code, body, ctype)
        return True

    def _farm_pair(self):
        """เครื่องลูกรับกุญแจฟาร์มจากเครื่องแม่ "ครั้งเดียว" ตอนยังไม่มีเจ้าของ (ไม่ต้องใช้รหัสผ่าน · เฉพาะวง LAN)
        มีกุญแจแล้ว = ปฏิเสธเสมอ (เปลี่ยนเจ้าของ: ลบ FARM_KEY ใน dashboard.conf บนแฟลช แล้วบูตใหม่)"""
        try:
            if self.headers.get("X-Hive") != "1" or not farmctl.is_lan(self.client_address[0]):
                return self._json({"ok": False, "error": "bad request"}, 400)
            if STATE.settings.get("farm_key"):
                return self._json({"ok": False, "error": "เครื่องนี้จับคู่กับเครื่องแม่แล้ว"}, 409)
            if WINDOWS:
                return self._json({"ok": False, "error": "เครื่อง Windows เป็นเครื่องแม่ ไม่รับการจับคู่"}, 409)
            key = str(self._body().get("key") or "")
            if len(key) < 32 or not all(c in "0123456789abcdef" for c in key):
                return self._json({"ok": False, "error": "กุญแจไม่ถูกต้อง"}, 400)
            with STATE.lock:
                STATE.settings["farm_key"] = key
                STATE.save_settings()
            if USB:
                from . import usb_setup
                usb_setup.save_conf_value("FARM_KEY", key)
            STATE.event("info", f"ฟาร์ม: จับคู่กับเครื่องแม่ {self.client_address[0]} แล้ว")
            return self._json({"ok": True})
        except Exception as e:  # noqa: BLE001
            return self._json({"ok": False, "error": str(e)}, 400)

    def _farm_secret(self):
        """จำรหัสผ่านเว็บของเครื่องลูก (ตรวจกับเครื่องลูกจริงก่อนจำ) · เก็บใน settings.json ของเครื่องนี้ ไม่ส่งกลับหน้าเว็บ"""
        import urllib.request
        try:
            body = self._body()
            rid, pw = str(body.get("id") or ""), str(body.get("password") or "")
            farm = getattr(STATE, "farm", None)
            peer = farm.peers.get(rid) if farm else None
            if not peer:
                raise ValueError("ไม่พบเครื่องนี้ในวง LAN")
            req = urllib.request.Request(f"http://{peer['ip']}:{peer['port']}/api/state", headers={
                "Authorization": "Basic " + base64.b64encode(f"rig:{pw}".encode()).decode()})
            try:
                urllib.request.urlopen(req, timeout=8).read()
            except urllib.error.HTTPError as e:
                raise ValueError("รหัสผ่านไม่ถูกต้อง" if e.code == 401 else f"เครื่องลูกตอบ {e.code}") from e
            with STATE.lock:
                secrets = dict(STATE.settings.get("farm_secrets") or {})
                secrets[rid] = pw
                STATE.settings["farm_secrets"] = secrets
                STATE.save_settings()
            STATE.event("info", f"ฟาร์ม: จำรหัสผ่านของ {peer.get('worker') or peer['ip']} แล้ว — เปิดผ่านเครื่องนี้ได้เลย")
            return self._json({"ok": True})
        except Exception as e:  # noqa: BLE001
            return self._json({"ok": False, "error": str(e)}, 400)

    def _body_raw(self) -> bytes:
        n = int(self.headers.get("Content-Length") or 0)
        if n > 1_000_000:
            raise ValueError("body ใหญ่เกินไป")
        return self.rfile.read(n) if n else b"{}"

    # ---------- GET ----------
    def do_GET(self):
        if not self._auth_ok():
            return self._deny()
        if self._rig_proxy("GET"):
            return
        path = urlparse(self.path).path
        s = STATE
        if path == "/api/state":
            return self._json(s.snapshot())
        if path == "/api/coins/best":
            try:
                return self._json(s.best_coins())
            except Exception as e:  # noqa: BLE001
                return self._json({"ok": False, "error": f"ดึงข้อมูลเหรียญไม่ได้: {e}"})
        if path == "/api/farm/layouts":
            return self._json(s.farm_layouts())
        if path == "/api/farm":
            farm = getattr(s, "farm", None)
            return self._json(farm.table() if farm else {"rows": [], "listening": False, "error": "ปิดฟาร์มอยู่"})
        if path == "/api/oc/tune":
            return self._json(s.tune)
        if path == "/api/diag":   # เครื่องไม่มีจอ: ดู log ระบบจากเครื่องแม่ (การ์ดหลุด / Xid / เน็ต) แทนการถอดแฟลชมาอ่าน
            return self._json(system_diag())
        if path == "/api/ai/pool":
            from urllib.parse import parse_qs
            pool = (parse_qs(urlparse(self.path).query).get("pool") or [""])[0].strip()
            if not pool:
                return self._json({"ok": False, "error": "ไม่ได้ระบุ pool"}, 400)
            return self._json({"ok": True, "items": farmctl.pool_latency(pool)})
        if path == "/api/farm/earnings":
            farm = getattr(s, "farm", None)
            if not farm:
                return self._json({"ok": False, "error": "ปิดฟาร์มอยู่"})
            rows = [r for r in farm.table()["rows"] if r.get("online")]
            pools = {}
            for f in s.flightsheets:  # เหรียญ → pool (ใช้ดึงข้อมูลเครือข่ายจาก pool นั้น)
                if f.get("coin") and f.get("pool"):
                    pools.setdefault(f["coin"].upper(), f["pool"])
            fsa = s.active_fs() or {}
            if fsa.get("coin") and fsa.get("pool"):
                pools[fsa["coin"].upper()] = fsa["pool"]
            return self._json({"ok": True, **farmctl.farm_earnings(
                rows, pools, float(s.settings.get("farm_kwh_thb", 5)), float(s.settings.get("farm_overhead_pct", 10)))})
        if path == "/api/farm/library":
            parent = getattr(s, "parent", None)
            return self._json({"items": parent.lib.table() if parent else [], "parent": bool(parent),
                               "my_pair": farmctl.fingerprint(s.settings.get("farm_key") or ""),
                               "secrets": sorted((s.settings.get("farm_secrets") or {}).keys()),
                               "version": APP_VERSION})
        if path == "/api/history":
            return self._json(list(s.history))
        if path == "/api/log":
            return self._json(s.miner.tail(300))
        if path == "/api/flightsheets":
            items = []
            for f in s.flightsheets:
                try:
                    items.append({**f, "wallet_resolved": s.resolve_fs(f)["wallet"]})
                except RuntimeError:
                    items.append({**f, "wallet_resolved": ""})
            return self._json({"items": items, "active": s.settings.get("active_fs"), "wallets": s.wallets})
        if path == "/api/oc/suggest":
            from urllib.parse import parse_qs
            coin = (parse_qs(urlparse(self.path).query).get("coin") or [""])[0].strip().upper()
            try:
                return self._json(s.oc_suggest(coin))
            except Exception as e:  # noqa: BLE001
                return self._json({"ok": False, "error": str(e)}, 400)
        if path == "/api/oc/autotest":
            return self._json(s.autotest)
        if path == "/api/oc/profiles":
            return self._json({"items": s.oc_profiles, "for_active": s.oc_profile_for(s.active_fs())["id"],
                               "applied": s.settings.get("oc_applied"),
                               "coins": sorted({(f.get("coin") or "").upper() for f in s.flightsheets} - {""})})
        if path == "/api/wallets":
            return self._json({"items": [{**w, "used_by": [f["name"] for f in s.fs_using_wallet(w["id"])]}
                                         for w in s.wallets]})
        if path == "/api/config":
            return self._json({
                "rig": hiveconf.public(s.rig()), "oc": s.oc(), "autofan": s.autofan(),
                "settings": {k: ("***" if k == "web_password" and v else v) for k, v in s.settings.items()
                             if k not in ("farm_secrets", "farm_key")},
                "miner_cmd": s.miner.cmdline,
            })
        if path == "/api/raw":
            return self._json(s.stats)
        # static
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        f = (WEB / rel).resolve()
        if not str(f).startswith(str(WEB.resolve())) or not f.is_file():
            return self._send(404, b"not found", "text/plain")
        ctype = mimetypes.guess_type(str(f))[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype.endswith("javascript"):
            ctype += "; charset=utf-8"
        return self._send(200, f.read_bytes(), ctype)

    # ---------- POST ----------
    def do_POST(self):
        if urlparse(self.path).path == "/api/farm/pair":
            return self._farm_pair()
        if not self._auth_ok():
            return self._deny()
        if self.headers.get("X-Hive") != "1":  # กัน CSRF จากเว็บอื่น
            return self._json({"error": "bad request"}, 400)
        if self._rig_proxy("POST"):
            return
        path = urlparse(self.path).path
        s = STATE
        if path == "/api/farm/secret":
            return self._farm_secret()
        try:
            body = self._body()
            with s.lock:
                if path == "/api/miner/start":
                    s.start_mining()
                elif path == "/api/miner/stop":
                    s.stop_mining()
                elif path == "/api/miner/restart":
                    s.restart_mining()
                elif path == "/api/coins/apply":
                    return self._json(s.apply_coin(str(body.get("tag") or "")))
                elif path == "/api/farm/setup":
                    parent = getattr(s, "parent", None)
                    if not parent:
                        raise ValueError("เครื่องนี้ไม่ใช่เครื่องแม่")
                    return self._json({"ok": True, **parent.setup_rig(str(body.get("id") or ""), True)})
                elif path == "/api/farm/forget_slot":
                    s.forget_slot(str(body.get("rig") or ""), str(body.get("bus") or ""))
                elif path == "/api/gpu/identify":
                    s.identify_start(str(body.get("bus") or ""))
                elif path == "/api/gpu/role":
                    s.set_role(str(body.get("bus") or ""), str(body.get("role") or ""))
                elif path == "/api/miner/install":
                    fs = s.active_fs() or {}
                    ver = version_from_url(fs.get("install_url", "")) or body.get("version") or "3.8.2"
                    s.miner.download_srbminer(ver)
                elif path == "/api/fs/save":
                    fs = {k: str(body.get(k, "")).strip() for k in
                          ("name", "coin", "miner", "algo", "pool", "wallet", "password", "extra", "exe_path",
                           "install_url", "wallet_id")}
                    fs["id"] = body.get("id") or uuid.uuid4().hex[:8]
                    if not fs["name"]:
                        raise ValueError("กรุณาตั้งชื่อ flight sheet")
                    if fs["wallet_id"]:
                        if not s.wallet_by_id(fs["wallet_id"]):
                            raise ValueError("ไม่พบ wallet ที่เลือก")
                        if WAL not in fs["wallet"]:
                            fs["wallet"] = WAL + ".%WORKER_NAME%"
                    elif WAL in fs["wallet"]:
                        raise ValueError("Wallet template มี %WAL% แต่ยังไม่ได้เลือก wallet")
                    if fs["miner"] == "srbminer":
                        if not (fs["algo"] and fs["pool"] and fs["wallet"]):
                            migrate_flight_sheet(fs)  # กรอกมาแค่ใน Extra config → ดึงขึ้นช่อง
                        fs["extra"] = clean_extra(fs["extra"])  # ช่อง Algorithm/Pool/Wallet ชนะเสมอ
                    idx = next((i for i, f in enumerate(s.flightsheets) if f["id"] == fs["id"]), None)
                    if idx is None:
                        s.flightsheets.append(fs)
                    else:
                        s.flightsheets[idx] = {**s.flightsheets[idx], **fs}
                    s.save_fs()
                    if fs["id"] == s.settings.get("active_fs"):
                        s.write_hive_wallet(s.active_fs())
                elif path == "/api/wallet/save":
                    w = {k: str(body.get(k, "")).strip() for k in ("coin", "name", "address")}
                    w["coin"] = w["coin"].upper()
                    w["id"] = body.get("id") or uuid.uuid4().hex[:8]
                    if not (w["coin"] and w["address"]):
                        raise ValueError("กรุณากรอกเหรียญและ address")
                    if any(c.isspace() for c in w["address"]):
                        raise ValueError("address ห้ามมีช่องว่าง")
                    w["name"] = w["name"] or w["coin"]
                    idx = next((i for i, x in enumerate(s.wallets) if x["id"] == w["id"]), None)
                    if idx is None:
                        s.wallets.append(w)
                    else:
                        s.wallets[idx] = {**s.wallets[idx], **w}
                    s.save_wallets()
                    s.event("info", f"บันทึก wallet \"{w['name']}\" ({w['coin']})")
                    act = s.active_fs()
                    if act and act.get("wallet_id") == w["id"]:
                        s.write_hive_wallet(act)
                        if s.miner.running:
                            s.restart_mining(f"เปลี่ยน wallet \"{w['name']}\"")
                elif path == "/api/wallet/delete":
                    used = s.fs_using_wallet(body.get("id"))
                    if used:
                        raise ValueError("ลบไม่ได้ — flight sheet ใช้ wallet นี้อยู่: " + ", ".join(f["name"] for f in used))
                    s.wallets = [w for w in s.wallets if w["id"] != body.get("id")]
                    s.save_wallets()
                elif path == "/api/fs/delete":
                    s.flightsheets = [f for f in s.flightsheets if f["id"] != body.get("id")]
                    s.save_fs()
                elif path == "/api/fs/apply":
                    fid = body.get("id")
                    if not any(f["id"] == fid for f in s.flightsheets):
                        raise ValueError("ไม่พบ flight sheet")
                    s.settings["active_fs"] = fid
                    s.save_settings()
                    s.write_hive_wallet(s.active_fs())
                    s.event("info", f"ใช้ flight sheet \"{s.active_fs()['name']}\"")
                    if s.miner.running:
                        s.restart_mining("เปลี่ยน flight sheet")
                elif path == "/api/oc/save":
                    keys = ("PLIMIT", "LCLOCK", "LMEM", "CLOCK", "MEM", "FAN")
                    hiveconf.write_conf(HIVE / "nvidia-oc.conf", {k: str(body.get(k, "")).strip() for k in keys})
                    s.event("oc", "บันทึก nvidia-oc.conf แล้ว")
                    if body.get("apply"):
                        for line in apply_oc(s):
                            s.event("oc", line)
                elif path == "/api/oc/profile/save":
                    p = {k: " ".join(str(body.get(k, "")).split()) for k in OC_KEYS}
                    for k, v in p.items():
                        if v and not all(part.lstrip("-").isdigit() for part in v.split()):
                            raise ValueError(f"{k} ต้องเป็นตัวเลข (หลายการ์ดคั่นด้วยช่องว่าง)")
                    p["id"] = body.get("id") or uuid.uuid4().hex[:8]
                    p["coin"] = "" if p["id"] == "default" else str(body.get("coin", "")).strip().upper()
                    if p["id"] != "default" and not p["coin"]:
                        raise ValueError("กรุณาระบุเหรียญของโปรไฟล์ OC")
                    if any(x["coin"] == p["coin"] and x["id"] != p["id"] for x in s.oc_profiles if p["coin"]):
                        raise ValueError(f"มีโปรไฟล์ OC ของเหรียญ {p['coin']} อยู่แล้ว")
                    p["name"] = str(body.get("name", "")).strip() or p["coin"] or "ค่าเริ่มต้น"
                    idx = next((i for i, x in enumerate(s.oc_profiles) if x["id"] == p["id"]), None)
                    if idx is None:
                        s.oc_profiles.append(p)
                    else:
                        s.oc_profiles[idx] = {**s.oc_profiles[idx], **p}
                    s.save_oc_profiles()
                    s.event("oc", f"บันทึกโปรไฟล์ OC \"{p['name']}\"")
                    if body.get("apply"):
                        s.apply_oc_profile(p)
                    elif s.settings.get("oc_applied") == p["id"]:
                        s.settings["oc_applied"] = None  # ค่าในโปรไฟล์เปลี่ยน → ยังไม่ได้ใช้จริง
                        s.save_settings()
                elif path == "/api/oc/autotest":
                    s.autotest_start(str(body.get("id") or ""), body)
                elif path == "/api/oc/tune":
                    s.tune_start()
                elif path == "/api/system/update":
                    if WINDOWS:
                        raise ValueError("อัปเดตจากเครื่องแม่ใช้ได้เฉพาะเครื่องแฟลช (Linux)")
                    names = farmctl.apply_bundle(BASE, body.get("files") or {})
                    s.event("info", f"อัปเดตโปรแกรมจากเครื่องแม่ ({len(names)} ไฟล์) — รีสตาร์ตใน 2 วินาที")
                    s.stop_mining("อัปเดตโปรแกรม")
                    threading.Timer(2, lambda: subprocess.run(["systemctl", "restart", "rig-dashboard"], check=False)).start()
                elif path == "/api/farm/update":
                    parent = getattr(s, "parent", None)
                    if not parent:
                        raise ValueError("เครื่องนี้ไม่ใช่เครื่องแม่")
                    rigs = body.get("rigs") or []
                    if rigs == "all":
                        rigs = [pid for pid, p in s.farm.peers.items()
                                if p.get("platform") != "windows" and time.time() - p["seen"] < 120]
                    return self._json({"ok": True, "results": parent.update_rigs(list(rigs)), "version": APP_VERSION})
                elif path == "/api/system/reboot":
                    if WINDOWS:
                        raise ValueError("รีบูตจากหน้าเว็บใช้ได้เฉพาะเครื่องแฟลช (Linux)")
                    s.event("danger", "รีบูตเครื่องตามคำสั่งจากหน้าเว็บ (ใน 5 วินาที)")
                    s.stop_mining("รีบูตเครื่อง")
                    threading.Timer(5, lambda: subprocess.run(["systemctl", "reboot"], check=False)).start()
                elif path == "/api/ai/oc":
                    s.ai_oc_start(body.get("profile") or None)
                elif path == "/api/farm/push":
                    parent = getattr(s, "parent", None)
                    if not parent:
                        raise ValueError("เครื่องนี้ไม่ใช่เครื่องแม่")
                    fs = next((f for f in s.flightsheets if f["id"] == body.get("fs_id")), None)
                    if not fs:
                        raise ValueError("ไม่พบ flight sheet")
                    rigs = body.get("rigs") or []
                    if rigs == "all":
                        rigs = [pid for pid, p in s.farm.peers.items()
                                if p.get("platform") != "windows" and time.time() - p["seen"] < 120]
                    res = parent.push_fs(fs, list(rigs), bool(body.get("oc", True)))
                    return self._json({"ok": True, "results": res})
                elif path == "/api/farm/ai":
                    parent = getattr(s, "parent", None)
                    if not parent:
                        raise ValueError("เครื่องนี้ไม่ใช่เครื่องแม่")
                    return self._json({"ok": True, **parent.ai_setup(str(body.get("id") or ""))})
                elif path == "/api/farm/costs":
                    kwh, oh = float(body.get("kwh_thb", 5)), float(body.get("overhead_pct", 10))
                    if not (0 < kwh < 100 and 0 <= oh < 100):
                        raise ValueError("ค่าไฟต้องมากกว่า 0 และน้อยกว่า 100 บาท · ไฟส่วนเกิน 0–99%")
                    s.settings.update(farm_kwh_thb=kwh, farm_overhead_pct=oh)
                    s.save_settings()
                elif path == "/api/farm/learn":
                    parent = getattr(s, "parent", None)
                    if not parent:
                        raise ValueError("เครื่องนี้ไม่ใช่เครื่องแม่")
                    return self._json({"ok": True, "models": parent.learn_from(str(body.get("id") or ""))})
                elif path == "/api/oc/profile/delete":
                    if body.get("id") == "default":
                        raise ValueError("ลบโปรไฟล์ค่าเริ่มต้นไม่ได้")
                    s.oc_profiles = [x for x in s.oc_profiles if x["id"] != body.get("id")]
                    s.save_oc_profiles()
                elif path == "/api/oc/reset":
                    for line in (gpumod.reset_oc(s.gpus) if gpumod.is_admin() else oc_task.run_via_task("reset")):
                        s.event("oc", line)
                elif path == "/api/watchdog/save":
                    rig_keys = {k: str(body[k]) for k in ("WD_ENABLED", "WD_MINER", "WD_REBOOT") if k in body}
                    if rig_keys:
                        hiveconf.write_conf(HIVE / "rig.conf", rig_keys)
                    af = {k: str(body[k]) for k in ("CRITICAL_TEMP", "ENABLED", "TARGET_TEMP", "MIN_FAN", "MAX_FAN")
                          if k in body}
                    if af:
                        hiveconf.write_conf(HIVE / "autofan.conf", af)
                    for k in ("wd_minhash", "wd_minhash_unit", "wd_reboot_enabled", "wd_restart_on_crash"):
                        if k in body:
                            s.settings[k] = body[k]
                    s.save_settings()
                    s.event("info", "บันทึกการตั้งค่า watchdog แล้ว")
                elif path == "/api/settings/save":
                    for k in ("worker",):
                        if body.get(k):
                            if USB:  # แฟลช: ชื่ออยู่บรรทัดแรกของ dashboard.conf ด้วย → เขียนให้ตรงกัน
                                from . import usb_setup
                                usb_setup.save_name(body[k])
                            else:
                                hiveconf.write_conf(HIVE / "rig.conf", {"WORKER_NAME": body[k]})
                    for k in ("autostart_miner", "apply_oc_on_start"):
                        if k in body:
                            s.settings[k] = bool(body[k])
                    if "lan" in body and not USB:  # แฟลชไดร์ฟ: ต้องเปิด LAN เสมอ (ไม่มีจอ/เบราว์เซอร์บนเครื่องขุด)
                        s.settings["host"] = "0.0.0.0" if body["lan"] else "127.0.0.1"
                    if body.get("web_password") not in (None, "***"):
                        s.settings["web_password"] = body["web_password"]
                    if not self._is_local() and body.get("web_password") == "":
                        raise ValueError("ลบรหัสผ่านได้จากเครื่อง PC เท่านั้น")
                    if USB and body.get("web_password") == "":
                        raise ValueError("แฟลชไดร์ฟต้องมีรหัสผ่านเว็บเสมอ")
                    if USB and body.get("web_password") not in (None, "", "***"):
                        from . import usb_setup  # เขียนกลับลง dashboard.conf บนแฟลช ให้ตรงกันตอนบูตครั้งหน้า
                        usb_setup.save_password(body["web_password"])
                    if s.settings["host"] != "127.0.0.1" and not s.settings.get("web_password"):
                        raise ValueError("เปิดให้เข้าจาก LAN ต้องตั้งรหัสผ่านเว็บก่อน")
                    s.save_settings()
                    s.event("info", "บันทึกการตั้งค่าแล้ว (รหัสผ่านมีผลทันที · การเปิด/ปิด LAN มีผลหลังเปิดโปรแกรมใหม่)")
                else:
                    return self._json({"error": "not found"}, 404)
            return self._json({"ok": True})
        except Exception as e:  # noqa: BLE001
            return self._json({"ok": False, "error": str(e)}, 400)


def main():
    global STATE
    STATE = State()
    host, port = STATE.settings["host"], int(STATE.settings["port"])
    if host != "127.0.0.1" and not STATE.settings.get("web_password"):
        host = "127.0.0.1"
    # พอร์ตว่างแล้วเท่านั้นจึงปิด miner ค้าง (กันกรณีเปิดโปรแกรมซ้อน แล้วไปปิด miner ของตัวที่เปิดอยู่)
    # 04/12/2026: พอร์ตไม่ว่าง = มีตัวเปิดอยู่แล้ว → ออกทันที ก่อนเริ่มลูป/autostart (เดิมเริ่มลูปก่อนแล้วค่อยออก)
    ThreadingHTTPServer.allow_reuse_address = False
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        probe.bind((host, port))
        probe.close()
    except OSError:
        print(f"พอร์ต {port} ถูกใช้อยู่ — Rig Dashboard น่าจะเปิดอยู่แล้ว (ไม่เปิดซ้อน)", flush=True)
        sys.exit(1)
    n = STATE.miner.kill_orphans()
    if n:
        STATE.event("warn", f"ปิด miner ที่ค้างจากรอบก่อน {n} ตัว")
    if WINDOWS and gpumod.is_admin():  # นาฬิกาเพี้ยน (บริการ Windows Time ถูกปิด) = HTTPS ทุกเว็บพัง เช่น pool/vidIQ "cert not yet valid"
        def fix_clock():
            for cmd in (["sc", "config", "w32time", "start=", "auto"], ["net", "start", "w32time"],
                        ["w32tm", "/config", "/manualpeerlist:time.windows.com,0x9 pool.ntp.org,0x9",
                         "/syncfromflags:manual", "/update"], ["w32tm", "/resync", "/force"]):
                subprocess.run(cmd, capture_output=True, creationflags=0x08000000)
            STATE.event("info", "ซิงก์นาฬิกาเครื่องกับเซิร์ฟเวอร์เวลาแล้ว (Windows Time)")
        threading.Thread(target=fix_clock, daemon=True).start()
    threading.Thread(target=STATE.loop, daemon=True).start()
    if STATE.settings.get("farm_enabled", True):  # ประกาศ/ฟัง rig เครื่องอื่นใน LAN (แท็บ ฟาร์ม)
        if STATE.settings.get("farm_parent", WINDOWS):   # เครื่องแม่: มีกุญแจฟาร์ม · จับคู่เครื่องลูกใหม่เอง
            if not STATE.settings.get("farm_key"):
                STATE.settings["farm_key"] = farmctl.new_key()
                STATE.save_settings()
            STATE.parent = farmctl.Parent(STATE, DATA)
        STATE.farm = Farm(DATA, STATE.farm_summary, STATE.event)
        STATE.farm.start()
        if getattr(STATE, "parent", None):
            def pair_loop():
                n = 0
                while True:
                    time.sleep(15)
                    n += 1
                    try:
                        STATE.parent.auto_pair()
                        if n % 4 == 0:   # ทุก 60 วิ: กฎกระเป๋า (ทุกเครื่องลูก = กระเป๋าเครื่องแม่)
                            STATE.enforce_wallets()
                    except Exception:  # noqa: BLE001
                        traceback.print_exc()
            threading.Thread(target=pair_loop, daemon=True).start()
    if STATE.settings.get("autostart_miner") and STATE.active_fs():
        def delayed():
            time.sleep(8)
            try:
                STATE.start_mining("เปิดโปรแกรม (autostart)")
            except Exception as e:  # noqa: BLE001
                STATE.event("danger", f"autostart ไม่สำเร็จ: {e}")
        threading.Thread(target=delayed, daemon=True).start()
    # บน Windows SO_REUSEADDR ทำให้เปิดซ้อนพอร์ตเดียวกันได้ — ปิดไว้เพื่อกันรัน 2 ตัว (miner จะชนกัน)
    ThreadingHTTPServer.allow_reuse_address = False
    try:
        httpd = ThreadingHTTPServer((host, port), Handler)
    except OSError:
        print(f"พอร์ต {port} ถูกใช้อยู่ — Rig Dashboard น่าจะเปิดอยู่แล้ว", flush=True)
        sys.exit(1)
    url = f"http://127.0.0.1:{port}/"
    print(f"Rig dashboard ({plat.PLATFORM}): http://{host}:{port}/  (admin={gpumod.is_admin()})", flush=True)
    if WINDOWS and "--no-browser" not in sys.argv:
        threading.Timer(1.0, lambda: os.startfile(url)).start()
    if not WINDOWS:  # systemctl stop/reboot ส่ง SIGTERM → หยุด miner เรียบร้อยก่อนปิด
        import signal

        def _term(*_):
            raise KeyboardInterrupt
        signal.signal(signal.SIGTERM, _term)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        STATE.stop_mining("ปิดโปรแกรม")


if __name__ == "__main__":
    main()
