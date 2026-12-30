"""ใส่ค่าตั้งจากแฟลช HiveOS (ที่สำรองไว้) ลงไดรฟ์ RIGCONF ของแฟลช Rig USB ที่เพิ่งเขียน
   python tools/hive_to_rigconf.py <โฟลเดอร์สำรอง HIVE> [ไดรฟ์ RIGCONF เช่น E:]
ชื่อ worker · flight sheet (wallet.conf) · OC (nvidia-oc.conf) · autofan · watchdog → เครื่องขุดแบบเดิมทันทีที่เสียบ
"""
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import hiveconf  # noqa: E402


def rigconf_drive() -> Path:
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          "(Get-Volume -FileSystemLabel RIGCONF | Where-Object DriveLetter | Select-Object -First 1).DriveLetter"],
                         capture_output=True, text=True).stdout.strip()
    if not out:
        raise SystemExit("ไม่พบไดรฟ์ RIGCONF")
    return Path(f"{out}:/")


def main():
    src = Path(sys.argv[1])
    dst = Path(sys.argv[2]) if len(sys.argv) > 2 else rigconf_drive()
    rig = hiveconf.read_conf(src / "rig.conf")
    name = (rig.get("WORKER_NAME") or "").strip()
    (dst / "hive-config").mkdir(exist_ok=True)
    for f in ("wallet.conf", "nvidia-oc.conf", "autofan.conf"):
        if (src / f).exists():
            shutil.copyfile(src / f, dst / "hive-config" / f)
            print("คัดลอก", f)
    hiveconf.write_conf(dst / "hive-config" / "rig.conf", {
        "WORKER_NAME": name, "TIMEZONE": rig.get("TIMEZONE") or "Asia/Bangkok",
        "WD_ENABLED": rig.get("WD_ENABLED") or "1", "WD_MINER": rig.get("WD_MINER") or "3",
        "WD_REBOOT": rig.get("WD_REBOOT") or "5"})
    if name:
        hiveconf.write_conf(dst / "dashboard.conf", {"RIG_NAME": name})
    print("ชื่อเครื่อง:", name or "(ตั้งเองจากเลขการ์ดแลน)")


if __name__ == "__main__":
    main()
