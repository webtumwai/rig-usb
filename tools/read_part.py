"""อ่านอย่างเดียว: คัดลอก N ไบต์แรกของพาร์ทิชันหนึ่งจากดิสก์ USB มาเป็นไฟล์ (เรียกจาก flash-task.ps1 ด้วยสิทธิ์ Admin)
  python read_part.py <disk_number> <offset_bytes> <length_bytes> <out_file>
ไม่มีการเขียนลงดิสก์ต้นทาง (เปิดแบบ rb เท่านั้น)
"""
import sys

CHUNK = 8 * 1024 * 1024
disk, off, length, out = int(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
with open(rf"\\.\PhysicalDrive{disk}", "rb", buffering=0) as src, open(out, "wb") as dst:
    src.seek(off)
    left = length
    while left > 0:
        n = min(CHUNK, left)
        n -= n % 512
        b = src.read(n)
        if not b:
            break
        dst.write(b)
        left -= len(b)
print(f"copied {length - left} bytes from disk {disk} @ {off}")
