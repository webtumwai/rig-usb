"""หาเหรียญที่คุ้มค่าไฟที่สุดสำหรับการ์ดในฟาร์ม (31/12/2026 · เจ้าของขอแท็บ "เหรียญคุ้มค่าไฟ")

สูตร (มาตรฐานของเครื่องคิดเลขขุดทุกเจ้า): เหรียญ/วัน = แรงขุดฟาร์ม ÷ แรงขุดทั้งเครือข่าย × รางวัลต่อบล็อก × (86400 ÷ เวลาต่อบล็อก)
- ข้อมูลเครือข่าย + ราคา (เป็น BTC): WhatToMine coins.json (ค่าเฉลี่ย 24 ชม.)
  หมายเหตุ: coins.json ไม่สนพารามิเตอร์การ์ด (คืนค่าของเครื่องอ้างอิงเสมอ ทดสอบแล้ว 31/12) → คำนวณแรงขุดเอง
- แรงขุดฟาร์ม: algo ที่กำลังขุดอยู่ใช้ค่าที่วัดได้จริงของการ์ดแต่ละรุ่น · algo อื่นใช้ค่ามาตรฐานของรุ่น (HR_TABLE · ประมาณ)
- BTC → USD (Coinbase) → บาท (usd_thb เดียวกับหน้ารายได้ฟาร์ม)
- ค่าไฟ: วัตต์ที่ทุกเครื่องใช้อยู่ตอนนี้ × (1 + ไฟส่วนเกิน %) × 24 ชม. × ค่าไฟต่อหน่วย → ประมาณเท่ากันทุกเหรียญ
- ขุดได้จริงเฉพาะเหรียญที่ SRBMiner รองรับ + มี pool HeroMiners (พอร์ตอ่านจาก API ของ pool เอง)
"""
from __future__ import annotations

import json
import time
import urllib.request

from . import farmctl

# WhatToMine tag → (ชื่อ pool ของ HeroMiners, algorithm ของ SRBMiner, ชื่อ algorithm ใน WhatToMine)
# ชื่อ algorithm ต้องตรง — เหรียญที่เปลี่ยน algo (เช่น XEL ไป Xelishashv3) จะไม่ถูกเสนอจนกว่าจะเพิ่มชื่อใหม่ที่นี่
SUPPORTED = {
    "PRL": ("pearl", "pearlhash", "Pearl"),
    "ERG": ("ergo", "autolykos2", "Autolykos"),
    "RVN": ("ravencoin", "kawpow", "KawPow"),
    "ETC": ("etc", "etchash", "Etchash"),
    "ALPH": ("alephium", "blake3_alephium", "Blake3"),
    "ZANO": ("zano", "progpow_zano", "ProgPowZ"),
    "XEL": ("xelis", "xelishashv2", "Xelishashv2"),
    "CLORE": ("clore", "kawpow", "KawPow"),
    "NEOX": ("neoxa", "kawpow", "KawPow"),
}
# แรงขุดมาตรฐานต่อการ์ด (H/s · ค่ากลางที่ผู้ขุดทั่วไปได้ ไม่ใช่ค่าที่วัดในฟาร์มนี้) — ใช้เมื่อยังไม่มีค่าวัดจริง
HR_TABLE = {
    "pearlhash":       {"3060": 51e12, "3060Ti": 65e12, "3070": 82e12, "3080": 110e12, "3090": 120e12},
    "autolykos2":      {"3060": 105e6, "3060Ti": 125e6, "3070": 135e6, "3080": 200e6, "3090": 235e6},
    "kawpow":          {"3060": 21e6, "3060Ti": 26e6, "3070": 28e6, "3080": 42e6, "3090": 50e6},
    "etchash":         {"3060": 45e6, "3060Ti": 58e6, "3070": 60e6, "3080": 95e6, "3090": 118e6},
    "blake3_alephium": {"3060": 1.6e9, "3060Ti": 2.2e9, "3070": 2.4e9, "3080": 3.5e9, "3090": 4.2e9},
    "progpow_zano":    {"3060": 19e6, "3060Ti": 25e6, "3070": 27e6, "3080": 42e6, "3090": 50e6},
    "xelishashv2":     {"3060": 13e3, "3060Ti": 17e3, "3070": 18e3, "3080": 26e3, "3090": 30e3},
}
# วัตต์โดยประมาณต่อการ์ดตอนขุด (ใช้กับเครื่องที่ยังไม่ได้ขุด ให้ค่าไฟนับครบเท่ากับรายได้ที่นับ)
WATT_TABLE = {"3060": 120, "3060Ti": 140, "3070": 150, "3080": 220, "3090": 280}
REGION = "sg"   # เครื่องอยู่ไทย → เซิร์ฟเวอร์สิงคโปร์ของ HeroMiners
UA = {"User-Agent": "rig-dashboard/1.0"}
_cache: dict[str, tuple[float, object]] = {}


def _get(url: str, ttl: float):
    hit = _cache.get(url)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20) as r:
        data = json.loads(r.read())
    _cache[url] = (time.time(), data)
    return data


def model_key(name: str) -> str:
    """'NVIDIA GeForce RTX 3060 Ti' → '3060Ti'"""
    n = name.replace("NVIDIA", "").replace("GeForce", "").replace("RTX", "").replace("GTX", "").strip()
    return n.replace(" SUPER", "S").replace(" ", "")


def pool_for(tag: str) -> str:
    sub = SUPPORTED[tag][0]
    j = _get(f"https://{sub}.herominers.com/api/stats", 3600)
    ports = (j.get("config") or {}).get("ports") or (j.get("pool") or {}).get("ports") or []
    if not ports:
        raise RuntimeError(f"HeroMiners ไม่มีพอร์ตของ {tag}")
    return f"{REGION}.{sub}.herominers.com:{ports[0]['port']}"


def farm_hashrate(algo: str, counts: dict[str, int], measured: dict[str, dict[str, float]]) -> tuple[float, float, list[str]]:
    """(H/s รวมของฟาร์ม, สัดส่วนที่มาจากค่าวัดจริง 0–1, รุ่นที่ไม่รู้แรงขุด)"""
    total, real, unknown = 0.0, 0.0, []
    for m, n in counts.items():
        hr = (measured.get(algo) or {}).get(m)
        is_real = bool(hr)
        if not hr:
            hr = (HR_TABLE.get(algo) or {}).get(m)
        if not hr:
            unknown.append(m)
            continue
        total += hr * n
        real += hr * n if is_real else 0
    return total, (real / total if total else 0.0), unknown


def best(counts: dict[str, int], measured: dict[str, dict[str, float]], watts: float, kwh_thb: float,
         overhead_pct: float, top: int = 5) -> dict:
    coins = _get("https://whattomine.com/coins.json", 600).get("coins") or {}
    if not coins:
        raise RuntimeError("WhatToMine ไม่ตอบ — ลองใหม่อีกครั้ง")
    btc_usd = float(_get("https://api.coinbase.com/v2/prices/BTC-USD/spot", 600)["data"]["amount"])
    fx = farmctl.usd_thb()
    power_day = watts * (1 + overhead_pct / 100) * 24 / 1000 * kwh_thb
    rows = []
    for name, c in coins.items():
        tag = c.get("tag") or ""
        sup = SUPPORTED.get(tag)
        if not sup or sup[2].lower() != str(c.get("algorithm") or "").lower() or c.get("lagging"):
            continue
        hs, real, unknown = farm_hashrate(sup[1], counts, measured)
        net = float(c.get("nethash") or 0)
        reward = float(c.get("block_reward24") or c.get("block_reward") or 0)
        bt = float(c.get("block_time") or 0)
        if not (hs and net and reward and bt):
            continue
        coins_day = hs / net * reward * 86400 / bt
        price_btc = float(c.get("exchange_rate24") or c.get("exchange_rate") or 0)
        income = coins_day * price_btc * btc_usd * fx
        rows.append({"name": name, "tag": tag, "algorithm": c.get("algorithm"), "srb_algo": sup[1],
                     "hashrate": hs, "measured": round(real, 2), "unknown_models": unknown, "coins_day": coins_day,
                     "price_thb": price_btc * btc_usd * fx, "income_day": round(income, 2),
                     "power_day": round(power_day, 2), "profit_day": round(income - power_day, 2)})
    rows.sort(key=lambda r: -r["income_day"])
    return {"rows": rows[:top], "candidates": len(rows), "gpu_counts": counts, "watts": round(watts, 1),
            "kwh_thb": kwh_thb, "overhead_pct": overhead_pct, "btc_usd": btc_usd, "usd_thb": fx, "updated": time.time(),
            "source": "ข้อมูลเครือข่าย/ราคา: WhatToMine (เฉลี่ย 24 ชม.) · BTC/USD: Coinbase"}
