"""เขียน rig-usb.img ลงแฟลชโดยตรง (เรียกจาก flash-task.ps1 ที่รันด้วยสิทธิ์ Admin หลังตั้งดิสก์เป็น offline แล้ว)

  python flash_write.py <disk_number> <image.img> <progress.json>

เขียนทีละ 4 MiB · ตรวจอ่านกลับแบบสุ่มตัวอย่าง (64 MiB แรก + ทุกชิ้นที่ 32) · ความคืบหน้าเขียนลง progress.json
"""
import hashlib
import json
import os
import sys
import time

CHUNK = 4 * 1024 * 1024


def main():
    disk, image, progress = int(sys.argv[1]), sys.argv[2], sys.argv[3]
    size = os.path.getsize(image)
    if size % 512:
        raise SystemExit("image size is not a multiple of 512")
    dev = rf"\\.\PhysicalDrive{disk}"
    t0 = time.time()

    def report(phase, done):
        el = time.time() - t0
        json.dump({"phase": phase, "done": done, "total": size, "pct": round(done * 100 / size, 1),
                   "mb_s": round(done / 1e6 / el, 1) if el > 0 else 0, "elapsed": int(el)},
                  open(progress, "w"))

    samples = {}
    with open(image, "rb") as src, open(dev, "r+b", buffering=0) as dst:
        done, i = 0, 0
        while True:
            buf = src.read(CHUNK)
            if not buf:
                break
            if len(buf) % 512:
                buf += b"\0" * (512 - len(buf) % 512)
            dst.write(buf)
            if done < 64 * 1024 * 1024 or i % 32 == 0:
                samples[done] = hashlib.sha256(buf).hexdigest()
            done += len(buf)
            i += 1
            if i % 8 == 0:
                report("writing", done)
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
    if bad:
        raise SystemExit(f"verify failed in {bad} of {len(samples)} sampled chunks")
    print(f"wrote {size} bytes to {dev} in {int(time.time() - t0)} s, verified {len(samples)} chunks")


if __name__ == "__main__":
    main()
