"""อ่านสถานะ GPU และตั้งค่า OC ผ่าน nvidia-smi (มากับไดรเวอร์ NVIDIA ทั้ง Windows และ Linux)

Linux (แฟลชไดร์ฟ): ตั้ง Core/Mem offset และพัดลมได้ด้วย NVML (nvml_oc.py) — Windows ต้องใช้ Afterburner
"""
from __future__ import annotations

import ctypes
import os
import shutil
import subprocess

from .plat import NO_WINDOW, WINDOWS

FIELDS = [
    "index", "name", "pci.bus_id", "temperature.gpu", "fan.speed", "power.draw",
    "power.limit", "power.default_limit", "power.min_limit", "power.max_limit", "clocks.gr", "clocks.mem",
    "utilization.gpu", "memory.used", "memory.total", "driver_version", "uuid",
]

# 31/12/2026: การ์ดหลุด (Windows "GPU is lost" · Linux Xid 79 "Unknown Error") ไม่ขึ้นในผลของ nvidia-smi
# แต่มีบรรทัด "Unable to determine the device handle for GPU0: 0000:04:00.0: GPU is lost..." แทน
# → เก็บ PCI bus ของใบที่หลุดไว้ที่ LOST (อัปเดตทุกครั้งที่ query() อ่านได้) ให้ server ซ่อนใบนั้นจาก miner
_LOST_RE = __import__("re").compile(
    r"device handle for (?:gpu|GPU)\s*\d*:?\s*([0-9a-fA-F]{4,8}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-7])[^\n]*")
LOST: dict[str, str] = {}   # {"04:00.0": "GPU is lost.  Reboot the system to recover this GPU"}


def parse_lost(text: str) -> dict[str, str]:
    out = {}
    for m in _LOST_RE.finditer(text or ""):
        bus = ":".join(m.group(1).split(":")[-2:]).lower()
        out[bus] = m.group(0).split(m.group(1), 1)[-1].lstrip(": ").strip()[:120] or "หลุด"
    return out


def nvidia_smi() -> str | None:
    return shutil.which("nvidia-smi") or (
        r"C:\Windows\System32\nvidia-smi.exe" if shutil.os.path.exists(r"C:\Windows\System32\nvidia-smi.exe") else None
    )


def is_admin() -> bool:
    if not WINDOWS:
        return os.geteuid() == 0
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _num(v: str):
    v = v.strip()
    if v in ("", "[N/A]", "N/A", "[Not Supported]"):
        return None
    try:
        return float(v)
    except ValueError:
        return v


def query() -> list[dict]:
    exe = nvidia_smi()
    if not exe:
        return []
    global LOST
    try:
        r = subprocess.run(
            [exe, f"--query-gpu={','.join(FIELDS)}", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=30, creationflags=NO_WINDOW,  # 30/11: ใต้โหลดใช้ ~8 วิ
        )
        out = r.stdout
    except Exception:
        return []
    LOST = parse_lost((r.stdout or "") + "\n" + (r.stderr or ""))
    gpus = []
    for line in out.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) != len(FIELDS):
            continue
        g = {k.replace(".", "_"): _num(v) for k, v in zip(FIELDS, parts)}
        g["name"] = parts[1]
        g["pci_bus_id"] = parts[2]
        try:
            g["bus"] = int(parts[2].split(":")[1], 16)
        except Exception:
            g["bus"] = None
        g["index"] = int(g["index"])
        gpus.append(g)
    return gpus


def _run(args: list[str]) -> tuple[bool, str]:
    exe = nvidia_smi()
    if not exe:
        return False, "ไม่พบ nvidia-smi"
    r = subprocess.run([exe, *args], capture_output=True, text=True, timeout=20, creationflags=NO_WINDOW)
    msg = (r.stdout + r.stderr).strip()
    return r.returncode == 0, msg


def apply_oc(oc: dict, gpu_count: int, gpus: list[dict] | None = None) -> list[str]:
    """
    ใช้ค่ารูปแบบ nvidia-oc.conf ของ HiveOS (ค่าคั่นด้วยช่องว่าง = ค่าต่อ GPU)
      PLIMIT  -> nvidia-smi -pl         (วัตต์)
      LCLOCK  -> nvidia-smi -lgc        (ล็อกคอร์ MHz)
      LMEM    -> nvidia-smi -lmc        (ล็อกเมม MHz)
    CLOCK/MEM (offset) และ FAN: Linux → NVML (nvml_oc.py) · Windows ตั้งไม่ได้ ให้ใช้ MSI Afterburner แทน
    """
    log: list[str] = []
    if not is_admin():
        log.append("⚠ ต้องรันด้วยสิทธิ์ Administrator จึงจะตั้ง OC ได้ (ใช้ start-admin.bat)" if WINDOWS
                   else "⚠ ต้องรันด้วยสิทธิ์ root จึงจะตั้ง OC ได้")
        return log

    def per_gpu(key: str, i: int):
        vals = str(oc.get(key) or "").split()
        if not vals:
            return None
        v = vals[i] if i < len(vals) else vals[-1]
        try:
            return int(float(v))
        except ValueError:
            return None

    # 31/12/2026: มีการ์ดหลุด → เลข nvidia-smi ของใบที่เหลือไม่ต่อกัน (เช่น 2, 4) · ใช้เลขจริงของใบที่ยังอยู่
    indices = sorted(int(g["index"]) for g in gpus) if gpus else list(range(gpu_count))
    for i in indices:
        pl = per_gpu("PLIMIT", i)
        if pl:
            ok, m = _run(["-i", str(i), "-pl", str(pl)])
            log.append(f"GPU{i} power limit {pl}W: {'OK' if ok else m}")
        lc = per_gpu("LCLOCK", i)
        if lc:
            ok, m = _run(["-i", str(i), "-lgc", f"0,{lc}"])
            log.append(f"GPU{i} lock core {lc}MHz: {'OK' if ok else m}")
        else:
            _run(["-i", str(i), "-rgc"])
        lm = per_gpu("LMEM", i)
        if lm:
            ok, m = _run(["-i", str(i), "-lmc", f"0,{lm}"])
            log.append(f"GPU{i} lock mem {lm}MHz: {'OK' if ok else m}")
        else:
            _run(["-i", str(i), "-rmc"])
    if not WINDOWS:
        from . import nvml_oc
        if gpus is None:
            gpus = query()
        has_fan = bool(str(oc.get("FAN") or "").strip())
        for g in gpus:
            i = g["index"]
            core, mem, fan = per_gpu("CLOCK", i), per_gpu("MEM", i), per_gpu("FAN", i)
            # ช่องว่าง = คืนค่า 0 (เหมือน HiveOS) · พัดลมว่าง = auto เฉพาะเมื่อเคยตั้งไว้ (ไม่แตะถ้าไม่ได้ใช้เลย)
            log += nvml_oc.apply(g["pci_bus_id"], core or 0, mem or 0, fan if has_fan else None, f"GPU{i}")
        return log
    if any(str(oc.get(k) or "").strip() for k in ("CLOCK", "MEM", "FAN")):
        log.append("ℹ CLOCK/MEM offset และ FAN ตั้งผ่าน nvidia-smi บน Windows ไม่ได้ — ใช้ MSI Afterburner ตั้งค่าเหล่านี้")
    return log


def reset_oc(gpus: list[dict]) -> list[str]:
    if not is_admin():
        return ["⚠ ต้องรันด้วยสิทธิ์ Administrator" if WINDOWS else "⚠ ต้องรันด้วยสิทธิ์ root"]
    log = []
    for g in gpus:
        i = g["index"]
        _run(["-i", str(i), "-rgc"])
        _run(["-i", str(i), "-rmc"])
        msg = "clocks reset"
        if g.get("power_default_limit"):
            ok, _ = _run(["-i", str(i), "-pl", str(int(g["power_default_limit"]))])
            msg += f", power limit {int(g['power_default_limit'])}W"
        if not WINDOWS:
            from . import nvml_oc
            r = nvml_oc.apply(g["pci_bus_id"], 0, 0, 0, f"GPU{i}")
            if all(l.endswith("OK") for l in r):
                msg += ", offset 0, fan auto"
            else:
                log += [l for l in r if not l.endswith("OK")]
        log.append(f"GPU{i} {msg}")
    return log
