"""ค่าที่ต่างกันระหว่าง Windows กับ Linux (แฟลชไดร์ฟ Rig USB) รวมไว้ที่เดียว

บนแฟลชไดร์ฟ ระบบตั้ง environment ให้ใน rig-dashboard.service:
  RIG_USB=1                     โหมดแฟลชไดร์ฟ (ไม่มี Create-ai / ไม่มีหน้าที่การ์ด AI)
  RIG_HIVE_DIR=/rigconf/hive-config   ไฟล์ rig.conf / wallet.conf / nvidia-oc.conf / autofan.conf (แก้จาก Windows ได้)
  RIG_DATA_DIR=/var/lib/rig     settings + flight sheets (อยู่บน ext4 กันไฟดับแล้วไฟล์พัง)
  RIG_LOG_DIR=/run/rig/logs     log อยู่ในแรม แฟลชไม่สึก
  RIG_MINERS_DIR=/opt/rig/miners
"""
from __future__ import annotations

import os
from pathlib import Path

WINDOWS = os.name == "nt"
# creationflags ใช้ได้เฉพาะ Windows — บน Linux ต้องเป็น 0 ไม่งั้น subprocess โยน ValueError
NO_WINDOW = 0x08000000 if WINDOWS else 0
USB = os.environ.get("RIG_USB") == "1"
BASE = Path(__file__).resolve().parent.parent


def _dir(env: str, default: Path) -> Path:
    v = os.environ.get(env)
    return Path(v) if v else default


HIVE = _dir("RIG_HIVE_DIR", BASE / "hive-config")
DATA = _dir("RIG_DATA_DIR", BASE / "data")
LOGS = _dir("RIG_LOG_DIR", BASE / "logs")
MINERS = _dir("RIG_MINERS_DIR", BASE / "miners")
EXE = ".exe" if WINDOWS else ""
PLATFORM = "windows" if WINDOWS else ("usb" if USB else "linux")
