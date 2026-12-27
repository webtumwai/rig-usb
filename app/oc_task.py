"""ตั้ง OC ผ่าน Windows Scheduled Task ที่รันด้วยสิทธิ์สูงสุด

เหตุผล: nvidia-smi -pl / -lgc / -lmc ต้องใช้สิทธิ์ Admin แต่ Rig Dashboard ถูกเปิดจาก RTX 3090 Manager
แบบสิทธิ์ปกติ จึงสร้าง task "RigDashboardOC" ครั้งเดียว (setup-oc-task.bat) แล้วสั่ง `schtasks /Run` ได้โดยไม่ต้องกด UAC

  python -m app.oc_task          ← สิ่งที่ task รัน: อ่าน data/oc-request.json แล้วเขียนผลลง data/oc-result.json
"""
from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

from . import gpu as gpumod
from . import hiveconf
from .plat import DATA, HIVE, NO_WINDOW, WINDOWS

BASE = Path(__file__).resolve().parent.parent
REQ = DATA / "oc-request.json"
RES = DATA / "oc-result.json"
TASK = "RigDashboardOC"


def task_exists() -> bool:
    if not WINDOWS:  # Linux: dashboard รันเป็น root ตั้ง OC ตรงได้ ไม่ต้องใช้ task
        return False
    r = subprocess.run(["schtasks", "/Query", "/TN", TASK], capture_output=True, creationflags=NO_WINDOW)
    return r.returncode == 0


def run_via_task(action: str, timeout: float = 30) -> list[str]:
    """เรียกจาก dashboard ที่ไม่ใช่ Admin"""
    if not WINDOWS:
        return ["⚠ ต้องรัน Rig Dashboard ด้วยสิทธิ์ root จึงจะตั้ง OC ได้"]
    if not task_exists():
        return ["⚠ ยังไม่ได้ตั้งค่า OC task — คลิกขวา setup-oc-task.bat > Run as administrator (ทำครั้งเดียว)"]
    req_id = f"{time.time():.6f}"
    REQ.parent.mkdir(exist_ok=True)
    REQ.write_text(json.dumps({"id": req_id, "action": action}), encoding="utf-8")
    r = subprocess.run(["schtasks", "/Run", "/TN", TASK], capture_output=True, text=True, creationflags=NO_WINDOW)
    if r.returncode != 0:
        return [f"⚠ สั่ง OC task ไม่สำเร็จ: {(r.stdout + r.stderr).strip()}"]
    deadline = time.time() + timeout
    while time.time() < deadline:
        time.sleep(0.5)
        try:
            res = json.loads(RES.read_text(encoding="utf-8"))
        except Exception:
            continue
        if res.get("id") == req_id:
            return res.get("log", [])
    return ["⚠ OC task ไม่ตอบกลับภายในเวลาที่กำหนด"]


def main() -> None:
    """รันโดย Scheduled Task (สิทธิ์ Admin)"""
    try:
        req = json.loads(REQ.read_text(encoding="utf-8"))
    except Exception:
        req = {"id": "", "action": "apply"}
    gpus = gpumod.query()
    if req.get("action") == "reset":
        log = gpumod.reset_oc(gpus)
    else:
        log = gpumod.apply_oc(hiveconf.read_conf(HIVE / "nvidia-oc.conf"), len(gpus), gpus)
    RES.write_text(json.dumps({"id": req.get("id"), "log": log}, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
