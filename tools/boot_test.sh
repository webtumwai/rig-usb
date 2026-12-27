#!/bin/bash
# ทดลองบูต rig-usb.img ใน QEMU แบบเสียบเป็น USB จริง (xHCI + usb-storage) แล้วตรวจว่าหน้าเว็บขึ้น
#   sudo tools/boot_test.sh out/rig-usb.img uefi|bios out/test-uefi
# ผล: serial.log, console.png (จอเครื่องขุด tty1), state.json
set -euo pipefail
SRC=$1; MODE=$2; DIR=$3
mkdir -p "$DIR"
DIR=$(realpath "$DIR")   # QEMU -daemonize ย้ายไป / → path ต้องเต็ม
# ผลทดสอบให้ผู้ใช้ปกติ (playwright) เขียนต่อได้
trap 'chown -R "${SUDO_UID:-0}:${SUDO_GID:-0}" "$DIR" 2>/dev/null || true' EXIT
IMG=$DIR/test.img
cp --sparse=always "$SRC" "$IMG"
truncate -s +2G "$IMG"          # จำลองแฟลชที่ใหญ่กว่า image → บูตแรกต้องขยาย root เอง

# ตั้งรหัสผ่านทดสอบลง RIGCONF เหมือนผู้ใช้แก้จาก Windows
LOOP=$(losetup --show -fP "$IMG")
mkdir -p /mnt/rigconf-test
mount "${LOOP}p1" /mnt/rigconf-test
sed -i 's/^WEB_PASSWORD=.*/WEB_PASSWORD="citest"/' /mnt/rigconf-test/dashboard.conf
sed -i 's/^WORKER_NAME=.*/WORKER_NAME="ci-rig"/' /mnt/rigconf-test/hive-config/rig.conf || true
ls -la /mnt/rigconf-test /mnt/rigconf-test/hive-config
umount /mnt/rigconf-test
if [ "${4:-}" = ga ]; then   # ทดสอบ kernel สำรอง: ตั้ง saved_entry=ga แบบที่ rig-netfix ทำ
  mkdir -p /mnt/rigroot-test; mount "${LOOP}p3" /mnt/rigroot-test
  grub-editenv /mnt/rigroot-test/boot/grub/grubenv set saved_entry=ga
  grub-editenv /mnt/rigroot-test/boot/grub/grubenv list
  umount /mnt/rigroot-test
fi
losetup -d "$LOOP"

ACCEL="-accel tcg"
[ -w /dev/kvm ] && ACCEL="-enable-kvm -cpu host"
FW=""
if [ "$MODE" = uefi ]; then
  cp /usr/share/OVMF/OVMF_VARS_4M.fd "$DIR/vars.fd"
  FW="-drive if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.fd -drive if=pflash,format=raw,file=$DIR/vars.fd"
fi
PORT=$([ "$MODE" = uefi ] && echo 18080 || echo 18081)
# shellcheck disable=SC2086
qemu-system-x86_64 $ACCEL -m 2048 -smp 2 $FW \
  -device qemu-xhci,id=xhci -drive if=none,id=stick,format=raw,file="$IMG" -device usb-storage,bus=xhci.0,drive=stick,bootindex=1 \
  -nic user,model=e1000,hostfwd=tcp::$PORT-:8080 \
  -vga std -display none -serial file:"$DIR/serial.log" -monitor unix:"$DIR/mon.sock",server,nowait \
  -daemonize -pidfile "$DIR/qemu.pid"

echo "QEMU $MODE ($ACCEL) เริ่มแล้ว · รอหน้าเว็บที่พอร์ต $PORT"
ok=0
for i in $(seq 1 120); do
  if curl -fsS -m 5 -u x:citest "http://127.0.0.1:$PORT/api/state" -o "$DIR/state.json" 2>/dev/null; then ok=1; break; fi
  # ค้างที่ GRUB / kernel พัง → เลิกรอทันที (ไม่ต้องรอ 30 นาที)
  if grep -aqE "grub>|grub rescue>|Kernel panic|ALERT! .* does not exist|Gave up waiting for root" "$DIR/serial.log" 2>/dev/null; then
    echo "บูตล้มเหลวกลางทาง"; break
  fi
  sleep 5
done
echo "รอ console วาดจอ"; sleep 20
(echo "screendump $DIR/console.ppm"; sleep 3) | socat - UNIX-CONNECT:"$DIR/mon.sock" >/dev/null || true
[ -f "$DIR/console.ppm" ] && pnmtopng "$DIR/console.ppm" > "$DIR/console.png" && rm "$DIR/console.ppm"

# ตรวจ: ไม่มีรหัสผ่าน = ต้องถูกปฏิเสธ
code=$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/api/state" || true)
echo "ไม่มีรหัสผ่าน → HTTP $code (ต้องเป็น 401)"
echo "$code" > "$DIR/noauth_code.txt"

if [ "$ok" = 1 ]; then
  [ "${4:-}" = ga ] && { grep -a -o "Linux version [0-9.a-z-]*" "$DIR/serial.log" | head -n1; grep -aq "Linux version 6\.8\." "$DIR/serial.log" || { echo "❌ ไม่ได้บูต kernel 6.8"; ok=0; }; }
  python3 -c "import json;s=json.load(open('$DIR/state.json'));print('worker',s['rig']['worker'],'platform',s['rig']['platform'],'ips',s['rig']['ips'],'installed',s['miner']['installed'])"
else
  echo "❌ หน้าเว็บไม่ขึ้น"; tail -n 80 "$DIR/serial.log"
fi
grep -a "rig-firstboot\|rig-setup" "$DIR/serial.log" | head -n 20 || true
[ "$code" = 401 ] || ok=0
[ "$ok" = 1 ]
