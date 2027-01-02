"""คุมฟาร์มจากเครื่องแม่: จับคู่เครื่องลูกอัตโนมัติ · ส่ง flight sheet · คลังค่า OC ตามรุ่นการ์ด · จูนอัตโนมัติ

บทบาท
  เครื่องแม่ (Windows) — มี farm_key (สุ่มครั้งแรก) · เห็นเครื่องลูกที่ยังไม่จับคู่ → ส่งกุญแจให้เอง
  เครื่องลูก (แฟลช USB) — รับกุญแจได้ "ครั้งเดียว" ตอนยังไม่มีเจ้าของ · จากนั้นยอมรับคำขอที่มี X-Farm-Key ตรงกัน
                          แทนรหัสผ่านเว็บ (ผู้ใช้ไม่ต้องรู้รหัสที่แฟลชสุ่มไว้)

ประกาศ (beacon) มี "pair" = ลายนิ้วมือของกุญแจ (sha256 10 ตัวแรก) ไม่ใช่ตัวกุญแจ
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import secrets
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path


def fingerprint(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()[:10] if key else ""


def new_key() -> str:
    return secrets.token_hex(24)


def key_ok(settings: dict, given: str) -> bool:
    key = settings.get("farm_key") or ""
    return bool(key) and len(key) >= 32 and bool(given) and hmac.compare_digest(key, given)


def is_lan(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip)
        return a.is_private or a.is_loopback or a.is_link_local
    except ValueError:
        return False


# ---------- เรียก API ของเครื่องลูก ----------
def call(peer: dict, path: str, body: dict | None = None, key: str = "", password: str = "", timeout: float = 20):
    """คืน (status, json) · ใช้กุญแจฟาร์มถ้ามี ไม่งั้นรหัสผ่าน"""
    import base64
    headers = {"Content-Type": "application/json", "X-Hive": "1"}
    if key:
        headers["X-Farm-Key"] = key
    elif password:
        headers["Authorization"] = "Basic " + base64.b64encode(f"rig:{password}".encode()).decode()
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"http://{peer['ip']}:{peer['port']}{path}", data=data, headers=headers,
                                 method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except ValueError:
            return e.code, {"error": f"HTTP {e.code}"}
    except Exception as e:  # noqa: BLE001
        return 0, {"error": str(e)}


# ---------- คลังค่า OC ของฟาร์ม (เครื่องแม่) ----------
OC_FIELDS = ("CLOCK", "LCLOCK", "MEM", "LMEM", "FAN", "PLIMIT")


class OcLibrary:
    """{"<algo>|<รุ่นการ์ด>": {CLOCK.. PLIMIT: ค่าเดียว, hashrate, watts, rig, updated}} — ค่าต่อการ์ด 1 ใบ"""

    def __init__(self, path: Path):
        self.path = path
        try:
            self.items: dict = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.items = {}

    @staticmethod
    def model(name: str) -> str:
        return (name or "").replace("NVIDIA ", "").replace("GeForce ", "").strip()

    def save(self):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.items, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    def learn(self, algo: str, gpu_names: list[str], profile: dict, rig: str, hashrate: float = 0, watts: float = 0):
        """เก็บค่าต่อการ์ดจากโปรไฟล์ของเครื่องหนึ่ง (ค่าคั่นช่องว่าง = ต่อการ์ด) แยกตามรุ่น"""
        learned = []
        for i, name in enumerate(gpu_names):
            m = self.model(name)
            if not m or not algo:
                continue
            vals = {}
            for k in OC_FIELDS:
                parts = str(profile.get(k) or "").split()
                vals[k] = (parts[i] if i < len(parts) else parts[-1]) if parts else ""
            n = max(1, len(gpu_names))
            self.items[f"{algo.lower()}|{m}"] = {**vals, "hashrate": hashrate / n, "watts": watts / n, "rig": rig,
                                                 "updated": time.time()}
            learned.append(m)
        if learned:
            self.save()
        return sorted(set(learned))

    def merged_profile(self, algo: str, gpu_names: list[str], fallback: dict) -> tuple[dict, list[str]]:
        """ต่อการ์ด: รุ่นที่คลังรู้จัก → ค่าจากคลัง · ไม่รู้จัก → ค่าจาก fallback (สูตร Auto set ของเครื่องนั้น)
        fallback = ค่าคั่นช่องว่างต่อการ์ด (หรือค่าเดียวใช้ทุกใบ) · คืน (โปรไฟล์, รุ่นที่ใช้ค่าจากคลัง)"""
        def nth(v, i):
            parts = str(v or "").split()
            return (parts[i] if i < len(parts) else parts[-1]) if parts else ""
        cols = {k: [] for k in OC_FIELDS}
        known = []
        for i, n in enumerate(gpu_names):
            row = self.items.get(f"{(algo or '').lower()}|{self.model(n)}")
            if row:
                known.append(self.model(n))
            for k in OC_FIELDS:
                cols[k].append(str(row.get(k) or "") if row else nth(fallback.get(k), i))
        prof = {k: " ".join(x or "0" for x in v) if any(v) else "" for k, v in cols.items()}
        return prof, sorted(set(known))

    def profile_for(self, algo: str, gpu_names: list[str]) -> dict | None:
        """โปรไฟล์ต่อการ์ดของเครื่องหนึ่งจากคลัง · ต้องรู้จักการ์ดทุกใบ ไม่งั้นคืน None"""
        rows = [self.items.get(f"{(algo or '').lower()}|{self.model(n)}") for n in gpu_names]
        if not gpu_names or not all(rows):
            return None
        return {k: " ".join(str(r.get(k) or "0") for r in rows) if any(r.get(k) for r in rows) else ""
                for k in OC_FIELDS}

    def table(self) -> list[dict]:
        out = []
        for key, v in sorted(self.items.items()):
            algo, model = key.split("|", 1)
            out.append({"algo": algo, "model": model, **v})
        return out


# ---------- ตัวช่วยเครื่องแม่ ----------
class Parent:
    def __init__(self, state, data_dir: Path):
        self.s = state
        self.lib = OcLibrary(data_dir / "farm_oc.json")
        self.tried: dict[str, float] = {}
        self.lock = threading.Lock()

    @property
    def key(self) -> str:
        return self.s.settings.get("farm_key") or ""

    def auth_for(self, peer: dict) -> tuple[str, str]:
        """(key, password) ที่ใช้กับเครื่องลูกนี้"""
        if peer.get("pair") and peer.get("pair") == fingerprint(self.key):
            return self.key, ""
        return "", (self.s.settings.get("farm_secrets") or {}).get(peer["id"], "")

    def auto_pair(self):
        """เรียกเป็นระยะ: เครื่องลูกที่ยังไม่มีเจ้าของ → ส่งกุญแจให้ (ครั้งละไม่เกิน 1 ครั้ง/นาที/เครื่อง)"""
        farm = getattr(self.s, "farm", None)
        if not farm or not self.key:
            return
        now = time.time()
        for pid, p in list(farm.peers.items()):
            if p.get("pair") or now - p["seen"] > 60 or p.get("platform") == "windows":
                continue
            if now - self.tried.get(pid, 0) < 60:
                continue
            self.tried[pid] = now
            code, j = call(p, "/api/farm/pair", {"key": self.key}, timeout=8)
            name = p.get("worker") or p["ip"]
            if code == 200 and j.get("ok"):
                p["pair"] = fingerprint(self.key)
                self.s.event("info", f"ฟาร์ม: จับคู่ {name} แล้ว — คุมจากเครื่องนี้ได้โดยไม่ต้องใช้รหัสผ่าน")
            elif code in (401, 403, 404):  # แฟลชรุ่นเก่ายังไม่มีระบบจับคู่ → ไม่ต้องลองถี่ (ใช้รหัสผ่านที่จำไว้แทน)
                self.tried[pid] = now + 1800
            elif code:
                self.s.event("warn", f"ฟาร์ม: จับคู่ {name} ไม่ได้ ({j.get('error') or code})")

    def push_fs(self, fs: dict, rig_ids: list[str], with_oc: bool = True) -> list[dict]:
        """ส่ง flight sheet (wallet แปลงเป็นค่าจริงแล้ว) ไปเครื่องลูก แล้วสั่งใช้ · แนบ OC จากคลังถ้ารู้จักการ์ด"""
        farm = self.s.farm
        rfs = self.s.resolve_fs(fs)
        body = {k: rfs.get(k, "") for k in ("name", "coin", "miner", "algo", "pool", "wallet", "password", "extra",
                                            "install_url")}
        body.update(id=f"farm-{fs['id']}", wallet_id="", exe_path="")
        # ท้ายกระเป๋าเป็นชื่อ worker ตายตัว (เช่น .Ketngam จาก HiveOS) → ใช้ชื่อของแต่ละเครื่องแทน ไม่งั้น pool รวมสถิติทุกเครื่องเป็นชื่อเดียว
        w = body.get("wallet") or ""
        if "%WORKER_NAME%" not in w and "." in w and "@" not in w:
            body["wallet"] = w.rsplit(".", 1)[0] + ".%WORKER_NAME%"
        results = []
        for rid in rig_ids:
            p = farm.peers.get(rid)
            if not p or time.time() - p["seen"] > 120:
                results.append({"id": rid, "ok": False, "msg": "ออฟไลน์"})
                continue
            name = p.get("worker") or p["ip"]
            key, pw = self.auth_for(p)
            if not key and not pw:
                results.append({"id": rid, "rig": name, "ok": False, "msg": "ยังไม่ได้จับคู่ / ไม่รู้รหัสผ่าน"})
                continue
            notes = []
            if with_oc:
                code, st = call(p, "/api/state", key=key, password=pw)
                gpus = [g.get("name") for g in (st.get("gpus") or [])] if code == 200 else []
                prof = self.lib.profile_for(fs.get("algo") or "", gpus)
                if prof and fs.get("coin"):
                    code, j = call(p, "/api/oc/profile/save", {**prof, "id": f"farm-{fs['coin'].lower()}",
                                                               "coin": fs["coin"], "name": f"{fs['coin']} (จากฟาร์ม)"},
                                   key=key, password=pw)
                    notes.append("OC จากคลังฟาร์ม" if code == 200 and j.get("ok") is not False else
                                 f"ส่ง OC ไม่ได้: {j.get('error')}")
                elif gpus:
                    notes.append("ยังไม่มีค่า OC ของการ์ดรุ่นนี้ในคลัง — กด 'จูน' ที่เครื่องนี้")
            code, j = call(p, "/api/fs/save", body, key=key, password=pw)
            if code != 200 or j.get("ok") is False:
                results.append({"id": rid, "rig": name, "ok": False, "msg": f"บันทึกไม่ได้: {j.get('error') or code}"})
                continue
            code, j = call(p, "/api/fs/apply", {"id": body["id"]}, key=key, password=pw)
            ok = code == 200 and j.get("ok") is not False
            if ok:  # เครื่องที่ยังไม่ได้ขุด (เช่น เครื่องใหม่ไม่มี flight sheet) → สั่งเริ่มขุดด้วย
                c2, st2 = call(p, "/api/state", key=key, password=pw)
                if c2 == 200 and not (st2.get("miner") or {}).get("running"):
                    call(p, "/api/miner/start", {}, key=key, password=pw)
                    notes.append("เริ่มขุดแล้ว")
            results.append({"id": rid, "rig": name, "ok": ok,
                            "msg": ("ใช้ \"" + fs["name"] + "\" แล้ว" if ok else f"สั่งใช้ไม่ได้: {j.get('error') or code}")
                            + (" · " + " · ".join(notes) if notes else "")})
        ok = sum(1 for r in results if r["ok"])
        self.s.event("info", f"ฟาร์ม: ส่ง flight sheet \"{fs['name']}\" ให้ {ok}/{len(results)} เครื่อง")
        return results

    def ai_setup(self, rid: str) -> dict:
        """สั่งเครื่องลูกเริ่ม ✨ AI ตั้งค่า OC · แนบค่าจากคลังถ้ารู้จักการ์ดทุกใบของเครื่องนั้น"""
        p = self.s.farm.peers.get(rid)
        if not p:
            raise ValueError("ไม่พบเครื่องนี้")
        key, pw = self.auth_for(p)
        code, st = call(p, "/api/state", key=key, password=pw)
        if code != 200:
            raise ValueError(st.get("error") or "อ่านข้อมูลเครื่องลูกไม่ได้")
        algo = (st.get("stats") or {}).get("algo") or (st.get("fs") or {}).get("algo") or ""
        coin = (st.get("fs") or {}).get("coin") or ""
        names = [g.get("name") for g in st.get("gpus") or []]
        code, sug = call(p, "/api/oc/suggest?coin=" + urllib.request.quote(coin), key=key, password=pw)
        fallback = (sug.get("values") or {}) if code == 200 else {}
        prof, known = self.lib.merged_profile(algo, names, fallback)
        code, j = call(p, "/api/ai/oc", {"profile": prof if (known or fallback) else None}, key=key, password=pw)
        if code != 200 or j.get("ok") is False:
            raise ValueError(j.get("error") or f"HTTP {code}")
        return {"from_library": bool(known), "library_models": known, "profile": prof}

    SAFE_FAN = {"ENABLED": "1", "TARGET_TEMP": "68", "MIN_FAN": "40", "MAX_FAN": "100", "CRITICAL_TEMP": "85"}

    def rig_wallet(self, p: dict, st: dict | None = None) -> str:
        """ที่อยู่กระเป๋าที่เครื่องลูกใช้ขุดจริง (ตัดชื่อ worker ทิ้ง) · '' = ยังไม่มี flight sheet"""
        key, pw = self.auth_for(p)
        if st is None:
            code, st = call(p, "/api/state", key=key, password=pw, timeout=8)
            if code != 200:
                return "?"
        w = str((st.get("fs") or {}).get("wallet") or "")
        if not w:
            return ""
        if "%WAL%" in w:   # flight sheet ที่นำเข้าจาก HiveOS: ค่าจริงอยู่ในคำสั่ง miner
            code, cfg = call(p, "/api/config", key=key, password=pw, timeout=8)
            cmd = cfg.get("miner_cmd") or [] if code == 200 else []
            w = cmd[cmd.index("--wallet") + 1] if "--wallet" in cmd else "?"
        return w.split(".")[0]

    def setup_rig(self, rid: str, with_ai: bool = True) -> dict:
        """31/12/2026 กฎเหล็กของเจ้าของ: กระเป๋าทุกเครื่อง = เครื่องแม่ · ปุ่มเดียวตั้งเครื่องลูกให้พร้อมขุด
        ส่ง flight sheet ที่เครื่องแม่ใช้อยู่ (OC จากคลังถ้ามี) → เปิด autofan + จุดตัด 85°C → ✨ AI ตั้ง OC"""
        fs = self.s.active_fs()
        if not fs:
            raise ValueError("เครื่องแม่ยังไม่ได้เลือก flight sheet")
        p = self.s.farm.peers.get(rid)
        if not p:
            raise ValueError("ไม่พบเครื่องนี้")
        res = self.push_fs(fs, [rid], True)[0]
        if not res.get("ok"):
            raise ValueError(res.get("msg") or "ส่ง flight sheet ไม่สำเร็จ")
        key, pw = self.auth_for(p)
        call(p, "/api/watchdog/save", self.SAFE_FAN, key=key, password=pw)
        out = {"fs": fs["name"], "push": res.get("msg"), "ai": None}
        if with_ai:
            for _ in range(15):   # รอ miner ขึ้นก่อนเริ่ม ✨ AI (มันวัดแรงขุดจริง)
                code, st = call(p, "/api/state", key=key, password=pw, timeout=8)
                if code == 200 and (st.get("miner") or {}).get("running"):
                    break
                time.sleep(2)
            out["ai"] = self.ai_setup(rid)
        self.s.event("info", f"ฟาร์ม: ตั้ง {p.get('worker') or p['ip']} ให้พร้อมขุด (\"{fs['name']}\" + autofan"
                             + (" + ✨ AI" if with_ai else "") + ")")
        return out

    def update_rigs(self, rig_ids: list[str]) -> list[dict]:
        """ส่งโปรแกรมรุ่นของเครื่องแม่ไปเครื่องลูกที่จับคู่แล้ว · เครื่องลูกรีสตาร์ตตัวเองหลังติดตั้ง"""
        import base64
        from .plat import BASE
        files = {k: base64.b64encode(v).decode() for k, v in bundle_files(BASE).items()}
        ver = bundle_version(BASE)
        out = []
        for rid in rig_ids:
            p = self.s.farm.peers.get(rid)
            if not p or time.time() - p["seen"] > 120:
                out.append({"id": rid, "ok": False, "msg": "ออฟไลน์"})
                continue
            name = p.get("worker") or p["ip"]
            key, pw = self.auth_for(p)
            if not key and not pw:
                out.append({"id": rid, "rig": name, "ok": False, "msg": "ยังไม่ได้จับคู่"})
                continue
            code, j = call(p, "/api/system/update", {"files": files, "version": ver}, key=key, password=pw, timeout=60)
            ok = code == 200 and j.get("ok") is not False
            out.append({"id": rid, "rig": name, "ok": ok, "version": ver,
                        "msg": f"ติดตั้งรุ่น {ver} แล้ว · กำลังรีสตาร์ต" if ok else
                        ("แฟลชรุ่นนี้ยังไม่มีระบบอัปเดต — เขียนแฟลชใหม่ครั้งเดียว" if code in (404, 401, 403) else
                         f"ไม่สำเร็จ: {j.get('error') or code}")})
        self.s.event("info", f"ฟาร์ม: อัปเดตโปรแกรมรุ่น {ver} ให้ {sum(r['ok'] for r in out)}/{len(out)} เครื่อง")
        return out

    def learn_from(self, rid: str) -> list[str]:
        """เก็บค่า OC ที่เครื่องลูกใช้อยู่ (โปรไฟล์ของเหรียญที่ขุด) เข้าคลัง ตามรุ่นการ์ด"""
        p = self.s.farm.peers.get(rid)
        if not p:
            raise ValueError("ไม่พบเครื่องนี้")
        key, pw = self.auth_for(p)
        code, st = call(p, "/api/state", key=key, password=pw)
        code2, prof = call(p, "/api/oc/profiles", key=key, password=pw)
        if code != 200 or code2 != 200:
            raise ValueError("อ่านข้อมูลเครื่องลูกไม่ได้")
        active = next((x for x in prof.get("items", []) if x["id"] == prof.get("for_active")), None)
        algo = (st.get("stats") or {}).get("algo") or ((st.get("fs") or {}).get("algo") or "")
        if not active or not algo:
            raise ValueError("เครื่องลูกยังไม่ได้ขุด หรือไม่มีโปรไฟล์ OC")
        gpus = [g.get("name") for g in st.get("gpus") or []]
        power = sum((g.get("power_draw") or 0) for g in st.get("gpus") or [])
        models = self.lib.learn(algo, gpus, active, p.get("worker") or p["ip"],
                                (st.get("stats") or {}).get("total", 0), power)
        self.s.event("info", f"ฟาร์ม: เรียนค่า OC {algo} ของ {', '.join(models)} จาก {p.get('worker')} เข้าคลังแล้ว")
        return models


# ---------- จูนอัตโนมัติ (เครื่องที่ขุดอยู่ ทำกับการ์ดของตัวเอง) ----------
TUNE_FACTORS = (1.0, 0.92, 0.85, 0.78, 0.72, 0.66)
TUNE_WARMUP, TUNE_MEASURE = 40, 90


def tune_run(state, report):
    """ลด Power limit ทีละขั้น วัด hashrate/ไฟจริง · เลือกค่าที่ได้ hashrate/วัตต์ดีที่สุดโดยแรงไม่ต่ำกว่า 97% ของขั้นแรง
    ปลอดภัย: ไม่ดัน clock · ถ้า miner ล้ม/ร้อน/มี error → หยุดและใช้ขั้นก่อนหน้า"""
    s = state
    fs = s.active_fs()
    p = s.oc_profile_for(fs)
    old = dict(p)
    gpus = s.gpus
    if not gpus or not s.miner.running:
        raise RuntimeError("ต้องกำลังขุดอยู่และอ่านการ์ดได้")
    base = [g.get("power_limit") or g.get("power_default_limit") or 0 for g in gpus]
    lo = [g.get("power_min_limit") or 0 for g in gpus]
    hi = [g.get("power_max_limit") or b for g, b in zip(gpus, base)]
    start = [min(h, max(b, float(x))) for b, h, x in zip(base, hi, (str(p.get("PLIMIT") or "").split() or base))]
    results = []
    for step, f in enumerate(TUNE_FACTORS):
        pl = [int(max(l, s0 * f)) for l, s0 in zip(lo, start)]
        report(f"ขั้น {step + 1}/{len(TUNE_FACTORS)}: Power limit {' '.join(map(str, pl))} W · รอการ์ดนิ่ง", step / len(TUNE_FACTORS))
        with s.lock:
            s.apply_oc_profile({**p, "PLIMIT": " ".join(map(str, pl))})
        proc0, hw0 = s.miner.proc, s.stats.get("hw_errors", 0)
        time.sleep(TUNE_WARMUP)
        hs, ws, fail = [], [], None
        t_end = time.time() + TUNE_MEASURE
        while time.time() < t_end:
            time.sleep(3)
            if not s.miner.running or s.miner.proc is not proc0:
                fail = "miner ปิดตัว"
            elif any((g.get("temperature_gpu") or 0) >= 85 for g in s.gpus):
                fail = "ร้อนเกิน 85°C"
            elif s.stats.get("hw_errors", 0) > hw0:
                fail = "มี error"
            if fail:
                break
            if s.stats.get("total", 0) > 0:
                hs.append(s.stats["total"])
                ws.append(sum((g.get("power_draw") or 0) for g in s.gpus))
        if fail or not hs:
            report(f"ขั้น {step + 1}: {fail or 'ไม่มี hashrate'} — หยุดลดต่อ", (step + 1) / len(TUNE_FACTORS))
            break
        h, w = sum(hs) / len(hs), sum(ws) / len(ws)
        results.append({"pl": pl, "h": h, "w": w, "eff": h / w if w else 0})
        report(f"ขั้น {step + 1}: แรง {h:.4g} · ไฟ {w:.0f} W · คุ้มไฟ {h / w if w else 0:.4g}/W", (step + 1) / len(TUNE_FACTORS))
        if results[0]["h"] and h < results[0]["h"] * 0.97:
            break  # แรงตกเกิน 3% แล้ว ลดต่อไม่คุ้ม
    good = [r for r in results if r["h"] >= results[0]["h"] * 0.97] if results else []
    if not good:
        with s.lock:
            s.apply_oc_profile(old)
        raise RuntimeError("จูนไม่สำเร็จ — คืนค่าเดิม")
    best = max(good, key=lambda r: r["eff"])
    new = {**p, "PLIMIT": " ".join(map(str, best["pl"]))}
    with s.lock:
        for x in s.oc_profiles:
            if x["id"] == p["id"]:
                x.update(PLIMIT=new["PLIMIT"])
        s.save_oc_profiles()
        s.apply_oc_profile(new)
    saved = (1 - best["w"] / results[0]["w"]) * 100 if results[0]["w"] else 0
    return {"plimit": new["PLIMIT"], "hashrate": best["h"], "watts": best["w"], "saved_pct": round(saved, 1),
            "loss_pct": round((1 - best["h"] / results[0]["h"]) * 100, 1), "steps": results,
            "algo": (s.stats.get("algo") or (fs or {}).get("algo") or ""),
            "gpus": [g.get("name") for g in gpus], "profile": {k: new.get(k, "") for k in OC_FIELDS}}


# ---------- เลือก pool ที่ตอบไวที่สุด (วัดจากเครื่องนี้ · ทุกเครื่องในบ้านใช้เน็ตเดียวกัน) ----------
REGIONS = ("sg", "hk", "kr", "jp", "in", "au", "tr", "de", "fi", "ca", "us", "us2", "br")
TWO_MINERS = ("asia-", "us-", "")


def pool_candidates(pool: str) -> list[str]:
    """sg.pearl.herominers.com:1200 → ทุกภูมิภาคของ HeroMiners · asia-rvn.2miners.com → asia-/us-/eu"""
    hostport = pool.split("://")[-1]
    host, _, port = hostport.partition(":")
    labels = host.split(".")
    out = [hostport]
    if len(labels) >= 3 and labels[0] in REGIONS:
        out += [".".join([r] + labels[1:]) + (f":{port}" if port else "") for r in REGIONS]
    elif "2miners.com" in host:
        coin = labels[0].split("-")[-1]
        out += [f"{pre}{coin}.2miners.com" + (f":{port}" if port else "") for pre in TWO_MINERS]
    return list(dict.fromkeys(out))


def pool_latency(pool: str) -> list[dict]:
    import socket
    from concurrent.futures import ThreadPoolExecutor

    def probe(hp):
        host, _, port = hp.partition(":")
        try:
            ip = socket.gethostbyname(host)
        except OSError:
            return None
        hp_ip[hp] = ip
        best = None
        for _ in range(3):
            t = time.time()
            try:
                with socket.create_connection((ip, int(port or 80)), timeout=2):
                    ms = (time.time() - t) * 1000
                    best = ms if best is None else min(best, ms)
            except OSError:
                pass
        return {"pool": hp, "ms": round(best, 1)} if best is not None else None

    hp_ip: dict[str, str] = {}
    cands = pool_candidates(pool)
    with ThreadPoolExecutor(16) as ex:
        rows = [r for r in ex.map(probe, cands) if r]
    # ชื่อต่างกันแต่ IP เดียวกัน = เซิร์ฟเวอร์เดียวกัน → เก็บตัวที่ใช้อยู่ (ตัวแรก) ไว้
    seen, uniq = set(), []
    for r in sorted(rows, key=lambda r: (hp_ip.get(r["pool"]) != hp_ip.get(cands[0]) or r["pool"] != cands[0], r["ms"])):
        ip = hp_ip.get(r["pool"])
        if ip in seen:
            continue
        seen.add(ip)
        uniq.append(r)
    uniq.sort(key=lambda r: r["ms"])
    cur = next((r for r in uniq if r["pool"] == cands[0]), None)
    best = uniq[0] if uniq else None
    pick = cur if cur and best and cur["ms"] <= best["ms"] + 5 else best   # ต่างไม่ถึง 5 ms = เน็ตแกว่ง ไม่ต้องเปลี่ยน
    for r in uniq:
        r["pick"] = r is pick
    return uniq


# ---------- อัปเดตโปรแกรมเครื่องลูกจากเครื่องแม่ (OTA) ----------
# ส่งเฉพาะโปรแกรมของ Rig Dashboard (app/*.py + หน้าเว็บ) — kernel/ไดรเวอร์/ระบบ ยังต้องเขียนแฟลชใหม่
OTA_WEB = ("index.html", "app.js", "style.css")


def bundle_files(base: Path) -> dict[str, bytes]:
    files = {f"app/{f.name}": f.read_bytes() for f in sorted((base / "app").glob("*.py"))}
    files.update({f"web/{n}": (base / "web" / n).read_bytes() for n in OTA_WEB if (base / "web" / n).exists()})
    return files


def bundle_version(base: Path) -> str:
    h = hashlib.sha256()
    for name, data in sorted(bundle_files(base).items()):
        h.update(name.encode() + b"\0" + data.replace(b"\r\n", b"\n"))
    return h.hexdigest()[:10]


def apply_bundle(base: Path, files: dict[str, str]) -> list[str]:
    """เครื่องลูก: ตรวจทุกไฟล์ก่อน (ชื่อที่อนุญาต + Python คอมไพล์ผ่าน) แล้วค่อยแทนที่ทั้งหมด"""
    import base64
    import re
    ok_name = re.compile(r"^(app/[a-z_][a-z0-9_]*\.py|web/(index\.html|app\.js|style\.css))$")
    decoded = {}
    for name, b64 in files.items():
        if not ok_name.match(name):
            raise ValueError(f"ไฟล์ไม่อนุญาต: {name}")
        data = base64.b64decode(b64)
        if name.endswith(".py"):
            compile(data, name, "exec")   # พังตั้งแต่ตรงนี้ = ไม่แตะไฟล์ใดเลย
        decoded[name] = data
    if "app/server.py" not in decoded:
        raise ValueError("ชุดอัปเดตไม่ครบ")
    for name, data in decoded.items():
        dst = base / name
        tmp = dst.with_suffix(dst.suffix + ".new")
        tmp.write_bytes(data)
        tmp.replace(dst)
    return sorted(decoded)


# ---------- รายได้/ค่าไฟของฟาร์ม (ประมาณ) ----------
# รายได้/วัน = (แรงขุดเรา ÷ แรงขุดทั้งเครือข่าย) × บล็อกต่อวัน × รางวัลต่อบล็อก × (1 − ค่าธรรมเนียม pool)
# ข้อมูลเครือข่าย/ราคาจาก API ของ HeroMiners (pool ที่ใช้อยู่) · อัตรา USD→THB จาก Frankfurter (ECB) สำรองด้วย open.er-api
_cache: dict[str, tuple[float, object]] = {}


def _get_json(url: str, ttl: float = 300):
    hit = _cache.get(url)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    req = urllib.request.Request(url, headers={"User-Agent": "rig-dashboard"})
    with urllib.request.urlopen(req, timeout=15) as r:
        data = json.loads(r.read())
    _cache[url] = (time.time(), data)
    return data


def usd_thb() -> float:
    for url, pick in (("https://api.frankfurter.dev/v1/latest?base=USD&symbols=THB", lambda j: j["rates"]["THB"]),
                      ("https://open.er-api.com/v6/latest/USD", lambda j: j["rates"]["THB"])):
        try:
            return float(pick(_get_json(url, 3600)))
        except Exception:  # noqa: BLE001
            continue
    raise RuntimeError("ดึงอัตราแลกเปลี่ยนไม่ได้")


def herominers_api(pool: str) -> str | None:
    """sg.pearl.herominers.com:1200 → https://pearl.herominers.com/api/stats"""
    host = pool.split("://")[-1].split(":")[0]
    parts = host.split(".")
    if "herominers" not in host or len(parts) < 3:
        return None
    coin = parts[1] if parts[0] in REGIONS else parts[0]
    return f"https://{coin}.herominers.com/api/stats"


def coin_daily(pool: str) -> dict:
    """ต่อ 1 H/s: เหรียญต่อวัน · ราคา USD · ข้อมูลเครือข่าย"""
    url = herominers_api(pool)
    if not url:
        raise RuntimeError("pool นี้ยังไม่รองรับการคำนวณรายได้ (รองรับ HeroMiners)")
    j = _get_json(url)
    cfg, net, ch = j["config"], j["network"], j.get("charts") or {}
    units = float(cfg.get("coinUnits") or 1e8)
    reward = float((j.get("lastblock") or {}).get("reward") or 0) / units
    block_s = float(net.get("difficultyTarget") or cfg.get("coinDifficultyTarget") or 120)
    net_hs = float(net.get("networkHashps") or 0)
    fee = float(cfg.get("fee") or 0) / 100
    price = float(ch.get("price_1h") or ch.get("price_1d") or 0)
    if not (reward and net_hs):
        raise RuntimeError("ข้อมูลเครือข่ายไม่ครบ")
    per_hs = reward * (86400 / block_s) / net_hs * (1 - fee)
    return {"per_hs_day": per_hs, "price_usd": price, "symbol": cfg.get("symbol") or "", "fee_pct": fee * 100,
            "net_hs": net_hs, "block_s": block_s, "reward": reward, "source": url}


def farm_earnings(rows: list[dict], fs_pools: dict[str, str], kwh_thb: float, overhead_pct: float) -> dict:
    """rows = ตารางฟาร์ม (เฉพาะที่ออนไลน์) · fs_pools = เหรียญ → pool (จาก flight sheet ของเครื่องแม่)"""
    try:
        fx = usd_thb()
    except Exception as e:  # noqa: BLE001
        fx, fx_err = 0.0, str(e)
    else:
        fx_err = ""
    out_rows, coins = [], {}
    t = {"hashrate": {}, "watts": 0.0, "kwh_month": 0.0, "power_thb": 0.0, "income_thb": 0.0}
    for r in rows:
        w = float(r.get("power") or 0) * (1 + overhead_pct / 100)
        kwh = w * 24 * 30 / 1000
        row = {"id": r.get("id"), "worker": r.get("worker"), "coin": r.get("coin") or "", "algo": r.get("algo") or "",
               "hashrate": float(r.get("hashrate") or 0) if r.get("running") else 0.0, "watts": round(w, 1),
               "kwh_month": round(kwh, 1), "power_thb": round(kwh * kwh_thb, 2), "coins_month": 0.0,
               "income_thb": 0.0, "note": "", "gpus": int(r.get("gpus") or 0), "lost": len(r.get("lost") or []),
               # แฟลชรุ่นเก่าไม่ส่ง mining_gpus → ถือว่าขุดทุกใบเมื่อกำลังขุด
               "mining_gpus": r.get("mining_gpus") if r.get("mining_gpus") is not None
               else (int(r.get("gpus") or 0) if r.get("running") else 0)}
        coin = row["coin"].upper()
        if row["hashrate"] and coin:
            try:
                if coin not in coins:
                    coins[coin] = coin_daily(fs_pools.get(coin, ""))
                c = coins[coin]
                row["coins_month"] = round(row["hashrate"] * c["per_hs_day"] * 30, 4)
                row["income_thb"] = round(row["coins_month"] * c["price_usd"] * fx, 2)
            except Exception as e:  # noqa: BLE001
                row["note"] = str(e)
        row["profit_thb"] = round(row["income_thb"] - row["power_thb"], 2)
        out_rows.append(row)
        if row["algo"]:
            t["hashrate"][row["algo"]] = t["hashrate"].get(row["algo"], 0) + row["hashrate"]
        for k in ("watts", "kwh_month", "power_thb", "income_thb"):
            t[k] += row[k]
    t["profit_thb"] = t["income_thb"] - t["power_thb"]
    t = {k: (round(v, 2) if isinstance(v, float) else v) for k, v in t.items()}
    return {"rows": out_rows, "total": t, "coins": coins, "usd_thb": fx, "fx_error": fx_err,
            "kwh_thb": kwh_thb, "overhead_pct": overhead_pct, "updated": time.time()}
