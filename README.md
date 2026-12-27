# Rig USB — แฟลชไดร์ฟขุดเหรียญ (Ubuntu 24.04 + NVIDIA)

เป็น Rig Dashboard ตัวเดียวกับที่ใช้บน Windows (`C:\TM_Code\hiveOS_dig`) แต่ทำเป็นระบบ Ubuntu ที่บูตจากแฟลชไดร์ฟได้ทันที
แนวเดียวกับ HiveOS แต่ไม่ต้องผูกกับ hiveos.farm เสียบแฟลชแล้วเปิดเครื่อง ระบบจะเริ่มขุดเอง และเข้าดูได้จากมือถือหรือคอมในบ้าน

## ใช้งาน
1. ดาวน์โหลด `rig-usb.img.xz` จาก Releases → **latest** ของ repo นี้
2. เขียนลงแฟลช 8 GB ขึ้นไป (แนะนำ USB 3.0 ยี่ห้อดี หรือ SSD ต่อ USB) ด้วย **Rufus** หรือ **balenaEtcher** เลือกไฟล์ .img.xz ได้เลย
3. (ถ้าต้องการ) เสียบแฟลชกลับเข้า Windows → ดับเบิลคลิก `prepare-usb.bat` = คัดลอก flight sheet / wallet / โปรไฟล์ OC
   จาก Rig Dashboard บน Windows ลงไดรฟ์ **RIGCONF** + ตั้งชื่อ worker และรหัสผ่านเว็บ
4. เสียบแฟลชที่เครื่องขุด ต่อสาย LAN แล้วเปิดเครื่อง (ตั้ง BIOS ให้บูตจาก USB · ใช้ได้ทั้ง UEFI/Legacy · Secure Boot เปิดได้)
5. รอ ~1 นาที จอเครื่องขุดจะขึ้น `http://<IP>:8080` และรหัสผ่าน → เปิดจากมือถือ ชื่อผู้ใช้พิมพ์อะไรก็ได้

## หลาย rig
- เขียนแฟลชทุกอันจาก `rig-usb.img.xz` ต้นฉบับ (ห้ามโคลนแฟลชที่บูตแล้ว)
- `WORKER_NAME` ต้องไม่ซ้ำกัน · เว้นว่าง = ตั้งเองจาก 4 หลักท้ายของ MAC การ์ดแลน (`rig-3fa2`) แล้วเขียนกลับลง `rig.conf`
- แท็บ **ฟาร์ม**: ทุกเครื่องประกาศสถานะทาง UDP broadcast พอร์ต 21551 ทุก 10 วินาที → เปิดหน้าเว็บเครื่องไหนก็เห็นทุกเครื่อง
  (สถานะ, แรงขุดรวมแยก algo, อุณหภูมิสูงสุด, ไฟ) · เงียบเกิน 1 นาที = ออฟไลน์ + ขึ้นในเหตุการณ์ · ไม่ส่ง wallet/รหัสผ่าน

## ต่างจากบน Windows
| | Windows | แฟลชไดร์ฟ |
|---|---|---|
| Core / Memory offset, พัดลม | ต้องใช้ MSI Afterburner | ตั้งได้ในหน้าเว็บ (NVML) · Memory offset หน่วย HiveOS = 2 เท่าของ Afterburner |
| Autofan ตามอุณหภูมิเป้าหมาย | ไม่มี | มี (แท็บ Watchdog / `autofan.conf`) |
| หน้าที่การ์ด AI / แบ่งเวลา | มี (Create-ai) | ไม่มี — การ์ดทุกใบขุด |
| เปิดจากเครื่องอื่น | เลือกเปิด LAN | เปิดเสมอ + ต้องมีรหัสผ่าน |
| Log | ลงดิสก์ | อยู่ในแรม (แฟลชไม่สึก) |

## ไดรฟ์ RIGCONF (แก้จาก Windows ได้)
`dashboard.conf` (รหัสผ่านเว็บ, เริ่มขุดเอง, SSH) · `hive-config\rig.conf / wallet.conf / nvidia-oc.conf / autofan.conf` (รูปแบบ HiveOS) · `data\` (นำเข้าเมื่อไฟล์เปลี่ยน)

## โครงสร้าง
- `app/` Rig Dashboard (Python stdlib ล้วน · ใช้ได้ทั้ง Windows/Linux) — `plat.py` ค่าต่างระบบ, `nvml_oc.py` offset/พัดลม, `usb_setup.py` เตรียมเครื่องตอนบูต
- `image/build.sh` สร้าง `rig-usb.img` (debootstrap + kernel HWE + ไดรเวอร์ NVIDIA แบบ signed + SRBMiner ล่าสุด + GRUB UEFI/BIOS)
- `image/overlay/` systemd services, จอสถานะ tty1 (`rig-console`), ขยายพาร์ทิชันตอนบูตแรก
- `tools/` ทดสอบบน CI (nvidia-smi/SRBMiner ปลอม, บูต QEMU แบบ USB ทั้ง UEFI/BIOS, ถ่ายภาพหน้าเว็บ) · `prepare-usb.ps1`
- `.github/workflows/build-image.yml` push ขึ้น main → สร้าง + ทดลองบูต + ออก Release `latest`
