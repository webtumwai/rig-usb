"""เตรียมเครื่องตอนบูตแฟลชไดร์ฟ (rig-setup.service รันก่อน rig-dashboard.service · สิทธิ์ root)

อ่านไฟล์บนพาร์ทิชัน RIGCONF (/rigconf — เสียบแฟลชเข้า Windows จะเห็นเป็นไดรฟ์ชื่อ RIGCONF แก้ได้เลย):
  dashboard.conf        WEB_PASSWORD / AUTOSTART / SSH_PASSWORD
  hive-config/          rig.conf, wallet.conf, nvidia-oc.conf, autofan.conf (รูปแบบเดียวกับ HiveOS)
  data/                 flightsheets.json, wallets.json, oc_profiles.json, settings.json
                        (คัดลอกจากโปรแกรม Windows ด้วย prepare-usb.bat · นำเข้าเมื่อไฟล์เปลี่ยนเท่านั้น)

  python3 -m app.usb_setup            ← ทำทุกอย่างตอนบูต
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import time
from pathlib import Path

from . import hiveconf
from .plat import BASE, DATA, HIVE

RIGCONF = Path(os.environ.get("RIG_CONF_DIR", "/rigconf"))
DASH_CONF = RIGCONF / "dashboard.conf"
DEFAULTS = BASE / "rigconf-defaults"
RUN_INFO = Path(os.environ.get("RIG_RUN_INFO", "/run/rig/info.json"))
IMPORT_FILES = ("flightsheets.json", "wallets.json", "oc_profiles.json")
PW_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # ไม่มี l/1/o/0 อ่านจากจอง่าย


def log(msg: str) -> None:
    try:
        print(f"[rig-setup] {msg}", flush=True)
    except UnicodeEncodeError:  # คอนโซลที่ไม่รองรับภาษาไทย
        print(f"[rig-setup] {msg}".encode("ascii", "replace").decode(), flush=True)


def ensure_defaults() -> None:
    """ไฟล์ไหนไม่มีบนแฟลช → คัดลอกค่าเริ่มต้นไปวาง (ไม่ทับของผู้ใช้)"""
    if not DEFAULTS.is_dir():
        return
    for src in DEFAULTS.rglob("*"):
        if src.is_file():
            dst = RIGCONF / src.relative_to(DEFAULTS)
            if not dst.exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, dst)
                log(f"วางไฟล์เริ่มต้น {dst}")


def save_conf_value(key: str, value: str) -> None:
    hiveconf.write_conf(DASH_CONF, {key: value})
    _sync()


def save_password(pw: str) -> None:
    hiveconf.write_conf(DASH_CONF, {"WEB_PASSWORD": pw})
    _sync()


def _sync() -> None:
    try:
        os.sync()  # FAT32 บนแฟลช: เขียนลงจริงทันที เผื่อถอดปลั๊ก
    except AttributeError:
        pass


def _digest(paths: list[Path]) -> str:
    h = hashlib.sha256()
    for p in paths:
        h.update(p.name.encode())
        h.update(p.read_bytes() if p.exists() else b"-")
    return h.hexdigest()


def import_data(settings: dict) -> dict:
    """นำเข้า flight sheet/กระเป๋า/โปรไฟล์ OC จาก /rigconf/data เมื่อไฟล์บนแฟลชเปลี่ยน (แก้บนเว็บแล้วไม่โดนทับทุกบูต)"""
    src = RIGCONF / "data"
    files = [src / n for n in IMPORT_FILES] + [src / "settings.json"]
    if not any(p.exists() for p in files):
        return settings
    marker = DATA / ".rigconf_import"
    digest = _digest(files)
    if marker.exists() and marker.read_text().strip() == digest:
        return settings
    for p in files[:-1]:
        if p.exists():
            try:
                json.loads(p.read_text(encoding="utf-8"))
            except ValueError as e:
                log(f"ข้าม {p.name}: JSON เสีย ({e})")
                continue
            shutil.copyfile(p, DATA / p.name)
            log(f"นำเข้า {p.name} จากแฟลช")
    try:
        win = json.loads((src / "settings.json").read_text(encoding="utf-8"))
        # เอาเฉพาะค่าที่เกี่ยวกับการขุด — ค่าเฉพาะ Windows (host, หน้าที่การ์ด AI) ไม่เอามา
        for k in ("active_fs", "wd_minhash", "wd_minhash_unit", "wd_reboot_enabled", "wd_restart_on_crash",
                  "apply_oc_on_start"):
            if k in win:
                settings[k] = win[k]
        log("นำเข้าค่าตั้ง (flight sheet ที่ใช้อยู่ / watchdog) จากแฟลช")
    except (OSError, ValueError):
        pass
    marker.write_text(digest)
    return settings


def setup_settings() -> dict:
    DATA.mkdir(parents=True, exist_ok=True)
    conf = hiveconf.read_conf(DASH_CONF)
    pw = (conf.get("WEB_PASSWORD") or "").strip()
    if not pw:
        pw = "".join(secrets.choice(PW_ALPHABET) for _ in range(8))
        save_password(pw)
        log("สร้างรหัสผ่านเว็บใหม่ (ดูบนจอเครื่องขุด หรือไฟล์ dashboard.conf บนแฟลช)")
    sf = DATA / "settings.json"
    try:
        settings = json.loads(sf.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        settings = {"apply_oc_on_start": True}
    settings = import_data(settings)
    settings.update({
        "host": "0.0.0.0",      # เครื่องขุดไม่มีจอ/เบราว์เซอร์ → เปิดจากเครื่องอื่นใน LAN เสมอ
        "port": int(conf.get("PORT") or 8080),
        "web_password": pw,
        "autostart_miner": (conf.get("AUTOSTART") or "1") != "0",
        "gpu_roles": {},
    })
    fk = (conf.get("FARM_KEY") or "").strip()   # กุญแจจากเครื่องแม่ (จับคู่แล้ว) · ลบบรรทัดนี้ = ให้จับคู่ใหม่ได้
    if fk:
        settings["farm_key"] = fk
    else:
        settings.pop("farm_key", None)
    tmp = sf.with_suffix(".tmp")
    tmp.write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(sf)
    return {"password": pw, "port": settings["port"], "ssh": conf.get("SSH_PASSWORD", "")}


AUTO_NAMES = {"", "rig01", "rig"}  # ค่าเริ่มต้นเดิม = ยังไม่ได้ตั้ง


def lan_mac() -> str:
    """MAC ของการ์ดแลนแบบสาย (เรียงตามชื่อ interface ให้ได้ตัวเดิมทุกบูต) · ไม่มี = ''"""
    net = Path("/sys/class/net")
    try:
        names = sorted(n.name for n in net.iterdir() if n.name.startswith(("en", "eth")))
    except OSError:
        return ""
    for n in names:
        try:
            mac = (net / n / "address").read_text().strip().lower()
        except OSError:
            continue
        if mac and mac != "00:00:00:00:00:00":
            return mac
    return ""


def clean_name(name: str) -> str:
    """ชื่อเครื่องใช้ได้แค่ A-Z a-z 0-9 _ - (pool / เราเตอร์ / ชื่อเครื่อง Linux รับได้หมด) ยาวไม่เกิน 40"""
    import re
    return re.sub(r"[^A-Za-z0-9_-]+", "", (name or "").strip().replace(" ", "-"))[:40]


def save_name(name: str) -> None:
    """แก้ชื่อในหน้าเว็บ → เขียนลงทั้ง rig.conf และ dashboard.conf ให้ตรงกัน"""
    name = clean_name(name)
    if not name:
        raise ValueError("ชื่อเครื่องใช้ได้แค่ภาษาอังกฤษ ตัวเลข - และ _")
    hiveconf.write_conf(HIVE / "rig.conf", {"WORKER_NAME": name})
    hiveconf.write_conf(DASH_CONF, {"RIG_NAME": name})
    _sync()
    apply_hostname(name)   # เปลี่ยนชื่อเครื่องในวง LAN ทันที ไม่ต้องรอรีบูต


def apply_hostname(worker: str) -> str:
    """ชื่อเครื่อง Linux จากชื่อ worker (ตัวเล็ก a-z 0-9 -) · ใช้ทั้งตอนบูตและตอนเปลี่ยนชื่อจากหน้าเว็บ"""
    import re
    name = re.sub(r"[^a-z0-9-]+", "-", (worker or "rig").lower()).strip("-")[:40] or "rig"
    if os.environ.get("RIG_NO_SYSTEM") == "1":
        return name
    try:
        Path("/etc/hostname").write_text(name + "\n")
        subprocess.run(["hostname", name], check=False)
        hosts = Path("/etc/hosts")
        lines = [l for l in hosts.read_text().splitlines() if not l.startswith("127.0.1.1")]
        hosts.write_text("\n".join(lines + [f"127.0.1.1 {name}"]) + "\n")
    except OSError as e:
        log(f"ตั้งชื่อเครื่องไม่ได้: {e}")
    return name


def ensure_worker_name() -> str:
    """ชื่อเครื่อง: RIG_NAME ใน dashboard.conf (บรรทัดแรก แก้ง่าย) → ถ้าว่างใช้ WORKER_NAME ใน rig.conf
    → ถ้าว่างทั้งคู่ ตั้งเองจาก 4 หลักท้ายของ MAC การ์ดแลน (rig-3fa2) · แล้วเขียนให้สองไฟล์ตรงกันเสมอ
    หลาย rig ใช้แฟลชที่เขียนจากไฟล์เดียวกันได้ ชื่อไม่ชนกันที่ pool / เราเตอร์ / แท็บฟาร์ม"""
    rig_conf = HIVE / "rig.conf"
    want = clean_name(hiveconf.read_conf(DASH_CONF).get("RIG_NAME", ""))
    have = clean_name(hiveconf.read_conf(rig_conf).get("WORKER_NAME", ""))
    if want and want.lower() not in AUTO_NAMES:
        name, why = want, "จาก dashboard.conf"
    elif have and have.lower() not in AUTO_NAMES:
        name, why = have, "จาก rig.conf"
    else:
        mac = lan_mac()
        tail = mac.replace(":", "")[-4:] if mac else secrets.token_hex(2)
        name, why = f"rig-{tail}", f"ตั้งอัตโนมัติจาก MAC {mac or 'สุ่ม'}"
    changed = False
    if have != name:
        hiveconf.write_conf(rig_conf, {"WORKER_NAME": name})
        changed = True
    if want != name:
        hiveconf.write_conf(DASH_CONF, {"RIG_NAME": name})
        changed = True
    if changed:
        _sync()
    log(f"ชื่อเครื่อง: {name} ({why})")
    return name


def setup_system(ssh_password: str) -> None:
    rig = hiveconf.read_conf(HIVE / "rig.conf")
    name = apply_hostname(rig.get("WORKER_NAME") or "rig")
    log(f"ชื่อเครื่องในวง LAN: {name}")
    tz = (rig.get("TIMEZONE") or "Asia/Bangkok").strip()
    zone = Path("/usr/share/zoneinfo") / tz
    if re.fullmatch(r"[A-Za-z0-9_+\-/]+", tz) and zone.is_file():
        try:
            lt = Path("/etc/localtime")
            if lt.is_symlink() or lt.exists():
                lt.unlink()
            lt.symlink_to(zone)
            Path("/etc/timezone").write_text(tz + "\n")
            log(f"เขตเวลา: {tz}")
        except OSError as e:
            log(f"ตั้งเขตเวลาไม่ได้: {e}")
    if ssh_password:
        subprocess.run(["chpasswd"], input=f"rig:{ssh_password}\n", text=True, check=False)
        # --no-block: อยู่ระหว่างบูต ห้ามรอ unit อื่น (กันค้าง)
        subprocess.run(["systemctl", "enable", "ssh.socket"], check=False, capture_output=True)
        subprocess.run(["systemctl", "start", "--no-block", "ssh.socket"], check=False, capture_output=True)
        log("เปิด SSH (ผู้ใช้ rig)")
    else:
        subprocess.run(["passwd", "-l", "rig"], check=False, capture_output=True)
        subprocess.run(["systemctl", "disable", "ssh.socket", "ssh.service"], check=False, capture_output=True)
        subprocess.run(["systemctl", "stop", "--no-block", "ssh.socket", "ssh.service"], check=False,
                       capture_output=True)


def mark_boot() -> None:
    """ทุกบูต: จดลง logs/boot-history.txt และล้างป้ายของ GRUB ใน boot-stage.env (บอกว่า Linux มาถึงแล้ว)"""
    import platform
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        logs = RIGCONF / "logs"
        logs.mkdir(exist_ok=True)
        with open(logs / "boot-history.txt", "a", encoding="utf-8") as f:
            f.write(f"{stamp} linux {platform.release()} up\n")
    except OSError as e:
        log(f"จดประวัติบูตไม่ได้: {e}")
    env = RIGCONF / "boot-stage.env"
    if env.exists():
        subprocess.run(["grub-editenv", str(env), "set", f"rig_linux={stamp}", "rig_grub=cleared-by-linux"],
                       check=False, capture_output=True)
    _sync()


def main() -> None:
    if not RIGCONF.is_dir():
        log(f"ไม่พบ {RIGCONF} — ใช้ค่าในเครื่อง")
        RIGCONF.mkdir(parents=True, exist_ok=True)
    ensure_defaults()
    mark_boot()
    ensure_worker_name()
    info = setup_settings()
    ssh = info.pop("ssh")
    if os.environ.get("RIG_NO_SYSTEM") != "1":  # ทดสอบบนเครื่องอื่น: ไม่แตะชื่อเครื่อง/เขตเวลา/SSH
        setup_system(ssh)
    _sync()
    RUN_INFO.parent.mkdir(parents=True, exist_ok=True)
    RUN_INFO.write_text(json.dumps(info), encoding="utf-8")
    os.chmod(RUN_INFO, 0o600)


if __name__ == "__main__":
    main()
