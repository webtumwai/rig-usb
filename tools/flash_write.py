"""เขียน rig-usb.img ลงแฟลชโดยตรง (เรียกจาก flash-task.ps1 ที่รันด้วยสิทธิ์ Admin หลังตั้งดิสก์เป็น offline แล้ว)

  python flash_write.py <disk_number> <image.img> <progress.json> [drive letters เช่น EF]

แฟลชไดร์ฟเป็นอุปกรณ์ถอดได้ → Windows ไม่ยอมให้ตั้ง offline · จึงล็อก+ปลด (dismount) ทุกไดรฟ์ของแฟลชไว้ตลอดการเขียน
แบบเดียวกับ Rufus (ไม่ล็อก = Windows บล็อกการเขียนทับพื้นที่ของไดรฟ์ที่เมานต์อยู่)
เขียนทีละ 4 MiB · ตรวจอ่านกลับแบบสุ่มตัวอย่าง (64 MiB แรก + ทุกชิ้นที่ 32) · ความคืบหน้าเขียนลง progress.json
"""
import ctypes
import hashlib
import json
import os
import sys
import time
from ctypes import wintypes

CHUNK = 4 * 1024 * 1024
FSCTL_LOCK_VOLUME = 0x00090018
FSCTL_DISMOUNT_VOLUME = 0x00090020
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.CreateFileW.restype = wintypes.HANDLE
k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                            wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
k32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]


def lock_volume(vol: str):
    """vol = อักษรไดรฟ์ (E) หรือ path ของ volume ที่ไม่มีอักษร (\\?\Volume{guid}\)
    เปิดแล้ว lock + dismount · คืน handle (ต้องเปิดค้างไว้จนเขียนเสร็จ)"""
    path = rf"\\.\{vol}:" if len(vol) == 1 else vol.rstrip("\\")
    h = k32.CreateFileW(path, 0xC0000000, 0x3, None, 3, 0, None)  # GENERIC_RW, SHARE_RW, OPEN_EXISTING
    if h in (None, wintypes.HANDLE(-1).value):
        print(f"skip volume {vol}: open failed ({ctypes.get_last_error()})", flush=True)
        return None
    n = wintypes.DWORD()
    for code, what in ((FSCTL_LOCK_VOLUME, "lock"), (FSCTL_DISMOUNT_VOLUME, "dismount")):
        ok = False
        for _ in range(20):  # มีโปรแกรมเปิดไฟล์อยู่ (เช่น Explorer) → ลองซ้ำ
            if k32.DeviceIoControl(h, code, None, 0, None, 0, ctypes.byref(n), None):
                ok = True
                break
            time.sleep(0.5)
        if not ok:
            raise SystemExit(f"{what} volume {vol}: failed ({ctypes.get_last_error()}) — ปิดหน้าต่างที่เปิดไดรฟ์นี้อยู่")
    print(f"locked + dismounted {vol}", flush=True)
    return h


def main():
    disk, image, progress = int(sys.argv[1]), sys.argv[2], sys.argv[3]
    vols = [v for v in (sys.argv[4] if len(sys.argv) > 4 else "").split(";") if v]
    size = os.path.getsize(image)
    if size % 512:
        raise SystemExit("image size is not a multiple of 512")
    dev = rf"\\.\PhysicalDrive{disk}"
    # ล็อกทุก volume ของแฟลช รวมตัวที่ไม่มีอักษรไดรฟ์ (ESP ของ GPT: Windows เมานต์ไว้เงียบๆ → เขียนทับแล้วโดนตัด 28/12)
    held = [h for h in (lock_volume(v) for v in vols) if h]
    t0 = time.time()

    def report(phase, done):
        el = time.time() - t0
        json.dump({"phase": phase, "done": done, "total": size, "pct": round(done * 100 / size, 1),
                   "mb_s": round(done / 1e6 / el, 1) if el > 0 else 0, "elapsed": int(el)},
                  open(progress, "w"))

    samples = {}
    dst = open(dev, "r+b", buffering=0)
    with open(image, "rb") as src:
        done, i, retries = 0, 0, 0
        while True:
            buf = src.read(CHUNK)
            if not buf:
                break
            if len(buf) % 512:
                buf += b"\0" * (512 - len(buf) % 512)
            while True:
                try:
                    dst.seek(done)
                    dst.write(buf)
                    break
                except OSError as e:  # USB สะดุด / Windows ตัด handle → เปิดใหม่แล้วเขียนต่อจากจุดเดิม
                    retries += 1
                    print(f"write error at {done} ({e}) — reopen + retry {retries}/5", flush=True)
                    if retries > 5:
                        raise
                    try:
                        dst.close()
                    except OSError:
                        pass
                    time.sleep(3)
                    dst = open(dev, "r+b", buffering=0)
            if done < 64 * 1024 * 1024 or i % 32 == 0:
                samples[done] = hashlib.sha256(buf).hexdigest()
            done += len(buf)
            i += 1
            if i % 8 == 0:
                report("writing", done)
    with dst:
        os.fsync(dst.fileno())
        report("verifying", done)
        bad = 0
        for off, h in samples.items():
            dst.seek(off)
            n = min(CHUNK, size - off)
            n += (512 - n % 512) % 512
            if hashlib.sha256(dst.read(n)).hexdigest() != h:
                bad += 1
    report("done" if not bad else "verify_failed", size)
    for h in held:  # ปล่อยไดรฟ์ → Windows เมานต์ RIGCONF ใหม่ให้เอง
        k32.CloseHandle(h)
    if bad:
        raise SystemExit(f"verify failed in {bad} of {len(samples)} sampled chunks")
    print(f"wrote {size} bytes to {dev} in {int(time.time() - t0)} s, verified {len(samples)} chunks")


if __name__ == "__main__":
    main()
