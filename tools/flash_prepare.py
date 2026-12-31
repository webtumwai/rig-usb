"""ดาวน์โหลด rig-usb.img.xz ล่าสุด → แตกเป็น out/rig-usb.img → หาแฟลช Rig USB → สั่งงาน RigUsbFlash (Admin) ให้เขียน

  python tools/flash_prepare.py            (รันด้วยสิทธิ์ผู้ใช้ปกติ · งานเขียนจริงทำใน Scheduled Task)
"""
import hashlib
import json
import lzma
import subprocess
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "out"
GH = r"E:\TM_Code\tools\gh\bin\gh.exe"
REPO = "webtumwai/rig-usb"


def ps(cmd: str) -> str:
    return subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True,
                          encoding="utf-8", errors="replace").stdout.strip()


def main():
    OUT.mkdir(exist_ok=True)
    rel = json.loads(subprocess.run([GH, "release", "view", "latest", "-R", REPO, "--json", "publishedAt,assets"],
                                    capture_output=True, text=True, check=True).stdout)
    print("release", rel["publishedAt"], flush=True)
    xz = OUT / "rig-usb.img.xz"
    for f in (xz, OUT / "rig-usb.img.xz.sha256"):
        f.unlink(missing_ok=True)
    subprocess.run([GH, "release", "download", "latest", "-R", REPO, "-D", str(OUT), "--clobber"], check=True)
    want = (OUT / "rig-usb.img.xz.sha256").read_text().split()[0].lower()
    got = hashlib.sha256(xz.read_bytes()).hexdigest()
    if got != want:
        raise SystemExit(f"sha256 ของไฟล์ดาวน์โหลดไม่ตรง ({got} != {want})")
    print("download OK", got, flush=True)
    img = OUT / "rig-usb.img"
    h = hashlib.sha256()
    with lzma.open(xz) as src, open(img, "wb") as dst:
        while True:
            b = src.read(8 * 1024 * 1024)
            if not b:
                break
            dst.write(b)
            h.update(b)
    sha = h.hexdigest()
    print("image", img.stat().st_size, sha, flush=True)
    disks = json.loads(ps(
        "ConvertTo-Json -Compress -Depth 3 -InputObject @(Get-Disk | Where-Object BusType -eq USB | ForEach-Object { $n=$_.Number; "
        "$l=(Get-Partition -DiskNumber $n -ErrorAction SilentlyContinue | Get-Volume -ErrorAction SilentlyContinue).FileSystemLabel; "
        "[pscustomobject]@{n=$n; serial=\"$($_.SerialNumber)\".Trim(); name=$_.FriendlyName; size=$_.Size; labels=@($l)} })")
        or "[]")
    # แฟลช Rig USB (RIGCONF) หรือแฟลช HiveOS (HIVE) ที่จะเปลี่ยนมาใช้ Rig USB · ต้องเจออันเดียวพอดี
    rig = [d for d in disks if {"RIGCONF", "HIVE"} & set(d.get("labels") or []) and d["size"] <= 128 * 1024 ** 3]
    if len(rig) != 1:
        raise SystemExit(f"ต้องเจอแฟลชขุด (RIGCONF หรือ HIVE) อันเดียวพอดี แต่เจอ {len(rig)}: {disks}")
    d = rig[0]
    req = {"id": uuid.uuid4().hex[:8], "disk": d["n"], "serial": d["serial"], "image": str(img), "sha256": sha}
    (OUT / "flash-request.json").write_text(json.dumps(req), encoding="utf-8")
    (OUT / "flash-result.json").unlink(missing_ok=True)
    print("target", d, flush=True)
    r = subprocess.run(["schtasks", "/Run", "/TN", "RigUsbFlash"], capture_output=True, text=True)
    if r.returncode:
        raise SystemExit("สั่งงาน RigUsbFlash ไม่ได้ (ยังไม่ได้รัน setup-flash-task.bat แบบ Admin?): " + r.stdout + r.stderr)
    last = ""
    for _ in range(3600):
        time.sleep(5)
        res = OUT / "flash-result.json"
        if res.exists():
            j = json.loads(res.read_text(encoding="utf-8-sig"))
            if j.get("id") == req["id"]:
                print("\n".join(j.get("log", [])))
                print("RESULT", "OK" if j["ok"] else "FAIL", j["message"], flush=True)
                sys.exit(0 if j["ok"] else 1)
        try:
            p = json.loads((OUT / "flash-progress.json").read_text())
            s = f"{p['phase']} {p['pct']}% {p['mb_s']} MB/s"
            if s != last:
                print(s, flush=True)
                last = s
        except Exception:  # noqa: BLE001
            pass
    raise SystemExit("หมดเวลารอผลการเขียนแฟลช")


if __name__ == "__main__":
    main()
