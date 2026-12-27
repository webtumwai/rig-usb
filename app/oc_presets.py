"""ค่า OC เริ่มต้นแบบปลอดภัยต่อ algorithm × สถาปัตยกรรม GPU (NVIDIA) สำหรับปุ่ม "Auto set"

หลักการ (ค่าจาก HiveOS/ชุมชนนักขุดที่ใช้กันทั่วไป ปรับให้อนุรักษ์นิยม):
  - core   : algo หนักคอร์ (blake3, nexapow, kheavyhash …) → ล็อกคอร์สูง ล็อกเมมต่ำ (810) ประหยัดไฟ
  - mem    : algo หนักแรม (etchash, autolykos2) → ล็อกคอร์ต่ำ เมมเดิม (offset เมมต้องตั้งใน Afterburner)
  - balanced: progpow/kawpow/zelhash → ใช้ทั้งคอร์และแรม เมมเดิม คอร์กลาง ๆ
  - PLIMIT คิดเป็นสัดส่วนของ power limit มาตรฐานของการ์ด แล้วบีบให้อยู่ในช่วง min–max ของการ์ดเสมอ
บน Windows ใช้ได้จริงเฉพาะ Lock Core / Lock Mem / Power Limit (nvidia-smi) จึงตั้งเฉพาะ 3 ค่านี้
ค่าเหล่านี้เป็น "จุดเริ่มต้น" — ปุ่มทดสอบความเสถียรจะยืนยันกับการ์ดจริงอีกครั้ง
"""
from __future__ import annotations

# coin → algo (ใช้เมื่อยังไม่มี flight sheet ของเหรียญนั้น)
COIN_ALGO = {
    "EPIC": "progpow_epic", "PRL": "pearlhash", "ETC": "etchash", "RVN": "kawpow", "XNA": "kawpow",
    "CLORE": "kawpow", "ERG": "autolykos2", "ALPH": "blake3", "NEXA": "nexapow", "KAS": "kheavyhash",
    "FLUX": "zelhash", "DNX": "dynexsolve", "FIRO": "firopow", "MEWC": "meowpow", "KLS": "karlsenhash",
    "SDR": "sha256dt", "BTC": "sha256",
}

# algo → (ประเภท, สัดส่วน power limit มาตรฐาน, หมายเหตุ)
ALGO = {
    "progpow_epic": ("balanced", 0.75, "ProgPoW ใช้ทั้งคอร์และแบนด์วิดท์แรม — ห้ามล็อกแรมต่ำ"),
    "progpow":      ("balanced", 0.75, "ProgPoW ใช้ทั้งคอร์และแรม"),
    "kawpow":       ("balanced", 0.80, "KawPoW กินไฟสูง ร้อนง่าย"),
    "firopow":      ("balanced", 0.80, "FiroPoW คล้าย KawPoW"),
    "meowpow":      ("balanced", 0.80, "MeowPoW คล้าย KawPoW"),
    "zelhash":      ("balanced", 0.70, "Equihash 125,4"),
    "etchash":      ("mem", 0.55, "หนักแรม — คอร์ต่ำได้ · เพิ่ม Memory offset ใน MSI Afterburner จะได้แรงขึ้น"),
    "ethash":       ("mem", 0.55, "หนักแรม — เพิ่ม Memory offset ใน MSI Afterburner"),
    "autolykos2":   ("mem", 0.60, "หนักแรม/คอร์กลาง — เพิ่ม Memory offset ใน Afterburner"),
    "blake3":       ("core", 0.65, "หนักคอร์ ไม่ใช้แรม"),
    "nexapow":      ("core", 0.70, "หนักคอร์"),
    "kheavyhash":   ("core", 0.55, "หนักคอร์ ประหยัดไฟได้มาก"),
    "karlsenhash":  ("core", 0.60, "หนักคอร์"),
    "dynexsolve":   ("core", 0.65, "หนักคอร์"),
    "sha256dt":     ("core", 0.65, "หนักคอร์"),
    "sha256":       ("core", 0.65, "หนักคอร์"),
    # Pearl: matrix multiplication (ข้อมูลจาก pool ไม่ระบุ OC) — ใช้ค่าที่ rig นี้ขุดได้จริงอยู่แล้วเป็นฐาน
    "pearlhash":    ("core", 0.68, "Matrix multiplication — ยังไม่มีค่าแนะนำทางการ ใช้ค่าที่ rig นี้ขุดได้เป็นฐาน"),
}

# สถาปัตยกรรม → ล็อกคอร์ (MHz) ต่อประเภท และล็อกเมมสำหรับ algo หนักคอร์
ARCH = {
    "ada":    {"core": 2500, "balanced": 2250, "mem": 1500, "lmem": 810},
    "ampere": {"core": 1850, "balanced": 1650, "mem": 1150, "lmem": 810},
    "turing": {"core": 1750, "balanced": 1550, "mem": 1150, "lmem": None},
    "other":  {"core": 1500, "balanced": 1400, "mem": 1100, "lmem": None},
}


def arch_of(name: str) -> str:
    n = (name or "").upper()
    if any(f"RTX 40{x}" in n for x in "0123456789") or " RTX 4" in n:
        return "ada"
    if any(f"RTX 30{x}" in n for x in "0123456789") or " A2000" in n or " A4000" in n or " A5000" in n:
        return "ampere"
    if "RTX 20" in n or "GTX 16" in n:
        return "turing"
    return "other"


# ค่าที่ทดสอบกับ rig นี้แล้ว (ชนะค่าคำนวณ) — (algo, ส่วนหนึ่งของชื่อการ์ด) → ค่า
KNOWN = {
    ("pearlhash", "3060 TI"): {"LCLOCK": 1560, "LMEM": 810, "PLIMIT": 150},
}


def suggest(algo: str, gpu: dict) -> dict:
    """คืน {LCLOCK, LMEM, PLIMIT, kind, note, known} สำหรับ GPU หนึ่งใบ"""
    algo = (algo or "").lower()
    kind, pl_ratio, note = ALGO.get(algo, ("balanced", 0.70, "ไม่รู้จัก algorithm นี้ — ใช้ค่ากลาง ๆ แบบปลอดภัย"))
    name = (gpu.get("name") or "").upper()
    a = ARCH[arch_of(name)]
    default_pl = gpu.get("power_default_limit") or gpu.get("power_limit") or 200
    lo, hi = gpu.get("power_min_limit") or 0, gpu.get("power_max_limit") or default_pl
    out = {"LCLOCK": a[kind], "LMEM": a["lmem"] if kind == "core" else None,
           "PLIMIT": round(default_pl * pl_ratio / 5) * 5, "kind": kind, "note": note, "known": False}
    for (k_algo, k_gpu), vals in KNOWN.items():
        if k_algo == algo and k_gpu in name:
            out.update(vals, known=True)
    out["PLIMIT"] = int(min(max(out["PLIMIT"], lo), hi))
    return out
