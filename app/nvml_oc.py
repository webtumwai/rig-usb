"""ตั้ง Core/Memory offset และพัดลมผ่าน NVML (libnvidia-ml.so) — ใช้บน Linux เท่านั้น ต้องเป็น root

บน Windows nvidia-smi ตั้ง offset/พัดลมไม่ได้ (ต้องใช้ MSI Afterburner) แต่บน Linux ไดรเวอร์ NVIDIA เปิด API นี้ให้
โดยไม่ต้องมีหน้าจอ/X server (HiveOS ใช้ nvidia-settings ที่ต้องมี X — ที่นี่ไม่ต้อง)

หน่วยเหมือน nvidia-oc.conf ของ HiveOS:
  CLOCK = core offset (MHz)          เช่น 100  = +100 MHz (เท่ากับ Afterburner)
  MEM   = memory offset (MHz)        เช่น 2000 = ค่าแบบ HiveOS/nvidia-settings (= +1000 ใน Afterburner)
  FAN   = ความเร็วพัดลม %            0 หรือว่าง = ให้การ์ดคุมเอง (auto)
"""
from __future__ import annotations

import ctypes

NVML_SUCCESS = 0


class NvmlError(RuntimeError):
    pass


class _Nvml:
    def __init__(self):
        self.lib = None
        for name in ("libnvidia-ml.so.1", "libnvidia-ml.so"):
            try:
                self.lib = ctypes.CDLL(name)
                break
            except OSError:
                continue
        if self.lib is None:
            raise NvmlError("ไม่พบ libnvidia-ml (ยังไม่ได้ติดตั้งไดรเวอร์ NVIDIA)")
        self.lib.nvmlErrorString.restype = ctypes.c_char_p
        self._check(self.lib.nvmlInit_v2(), "nvmlInit")

    def _err(self, code: int) -> str:
        try:
            return self.lib.nvmlErrorString(code).decode()
        except Exception:  # noqa: BLE001
            return f"NVML error {code}"

    def _check(self, code: int, what: str):
        if code != NVML_SUCCESS:
            raise NvmlError(f"{what}: {self._err(code)}")

    def has(self, fn: str) -> bool:
        return hasattr(self.lib, fn)

    def handle(self, pci_bus_id: str):
        h = ctypes.c_void_p()
        self._check(self.lib.nvmlDeviceGetHandleByPciBusId_v2(pci_bus_id.encode(), ctypes.byref(h)),
                    f"หา GPU {pci_bus_id}")
        return h

    def _minmax(self, fn: str, h) -> tuple[int, int] | None:
        if not self.has(fn):
            return None
        lo, hi = ctypes.c_int(), ctypes.c_int()
        if getattr(self.lib, fn)(h, ctypes.byref(lo), ctypes.byref(hi)) != NVML_SUCCESS:
            return None
        return lo.value, hi.value

    def set_core_offset(self, h, mhz: int) -> str:
        rng = self._minmax("nvmlDeviceGetGpcClkMinMaxVfOffset", h)
        note = ""
        if rng and not (rng[0] <= mhz <= rng[1]):
            mhz, note = max(rng[0], min(rng[1], mhz)), f" (ปรับให้อยู่ในช่วงที่การ์ดรับได้ {rng[0]}..{rng[1]})"
        self._check(self.lib.nvmlDeviceSetGpcClkVfOffset(h, ctypes.c_int(mhz)), "ตั้ง core offset")
        return f"{mhz:+d}MHz{note}"

    def set_mem_offset(self, h, mhz: int) -> str:
        rng = self._minmax("nvmlDeviceGetMemClkMinMaxVfOffset", h)
        note = ""
        if rng and not (rng[0] <= mhz <= rng[1]):
            mhz, note = max(rng[0], min(rng[1], mhz)), f" (ปรับให้อยู่ในช่วงที่การ์ดรับได้ {rng[0]}..{rng[1]})"
        self._check(self.lib.nvmlDeviceSetMemClkVfOffset(h, ctypes.c_int(mhz)), "ตั้ง memory offset")
        return f"{mhz:+d}MHz{note}"

    def num_fans(self, h) -> int:
        n = ctypes.c_uint()
        if self.lib.nvmlDeviceGetNumFans(h, ctypes.byref(n)) != NVML_SUCCESS:
            return 0
        return n.value

    def set_fan(self, h, percent: int | None) -> str:
        """percent=None/0 → คืนให้การ์ดคุมเอง"""
        n = self.num_fans(h)
        if n == 0:
            raise NvmlError("การ์ดนี้ไม่มีพัดลมที่คุมได้")
        for f in range(n):
            if percent:
                p = max(30, min(100, int(percent)))  # ต่ำกว่า 30% การ์ดหลายรุ่นไม่รับ/พัดลมหยุด
                self._check(self.lib.nvmlDeviceSetFanSpeed_v2(h, ctypes.c_uint(f), ctypes.c_uint(p)), "ตั้งพัดลม")
            else:
                self._check(self.lib.nvmlDeviceSetDefaultFanSpeed_v2(h, ctypes.c_uint(f)), "คืนพัดลม auto")
        return f"{max(30, min(100, int(percent)))}%" if percent else "auto"


_inst: _Nvml | None = None


def nvml() -> _Nvml:
    global _inst
    if _inst is None:
        _inst = _Nvml()
    return _inst


def apply(pci_bus_id: str, core: int | None, mem: int | None, fan: int | None, label: str) -> list[str]:
    """ใส่ค่า offset/พัดลมให้การ์ดหนึ่งใบ · None = ไม่แตะค่านั้น"""
    log: list[str] = []
    try:
        n = nvml()
        h = n.handle(pci_bus_id)
    except NvmlError as e:
        return [f"{label} NVML: {e}"]
    for what, val, fn in (("core offset", core, n.set_core_offset), ("mem offset", mem, n.set_mem_offset)):
        if val is None:
            continue
        try:
            log.append(f"{label} {what} {fn(h, val)}: OK")
        except NvmlError as e:
            log.append(f"{label} {what}: {e}")
    if fan is not None:
        try:
            log.append(f"{label} fan {n.set_fan(h, fan)}: OK")
        except NvmlError as e:
            log.append(f"{label} fan: {e}")
    return log


def set_fan_quiet(pci_bus_id: str, percent: int | None) -> bool:
    """ใช้โดย autofan (เรียกทุกไม่กี่วินาที) — ไม่ต้องการ log"""
    try:
        n = nvml()
        n.set_fan(n.handle(pci_bus_id), percent)
        return True
    except NvmlError:
        return False
