#!/bin/bash
# สร้างไฟล์ rig-usb.img (Ubuntu 24.04 + NVIDIA + SRBMiner + Rig Dashboard) — รันบน Ubuntu ด้วย root (GitHub Actions)
#
#   sudo image/build.sh            → out/rig-usb.img
#
# โครงแฟลชไดร์ฟ = ลอกจากแฟลช HiveOS 261130 ที่บูตได้จริงบน BTC79X5 (GPT · MBR ป้องกันไม่มีป้าย active):
#   p1  256 MB   RIGCONF    FAT32 basic data → Windows เห็นไดรฟ์นี้ "ไดรฟ์เดียว" (HiveOS = HIVE)
#   p2  1 MB     BIOS boot  GRUB โหมด Legacy (Windows ซ่อน)
#   p3  256 MB   RIGEFI     ESP FAT32 · UEFI + Secure Boot ผ่าน shim ของ Ubuntu (Windows ซ่อน)
#   p4  ที่เหลือ   rigroot    ext4 ระบบ Ubuntu (Windows ซ่อน) · บูตแรกขยายเต็มแฟลช
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/.." && pwd)
OUT=${OUT:-$REPO/out}
IMG=$OUT/rig-usb.img
SIZE_MB=${SIZE_MB:-6400}            # เล็กไว้ เขียนแฟลชเร็ว · บูตแรกขยาย root เต็มแฟลชเอง (แฟลช 8 GB ขึ้นไป)
SUITE=noble
MIRROR=${MIRROR:-http://archive.ubuntu.com/ubuntu}
NV_BRANCHES=${NV_BRANCHES:-"580 570 575 550"}  # 580 = สายสุดท้ายที่ยังรองรับ GTX 10xx (Pascal) + RTX ทุกรุ่น
R=/mnt/rigroot

say() { echo -e "\n\033[1;36m==> $*\033[0m"; }

cleanup() {
  set +e
  for m in boot/efi rigconf dev/pts dev proc sys run; do umount -l "$R/$m" 2>/dev/null; done
  umount -l "$R" 2>/dev/null
  [ -n "${LOOP:-}" ] && losetup -d "$LOOP" 2>/dev/null
}
trap cleanup EXIT

mkdir -p "$OUT"
rm -f "$IMG"

say "สร้างไฟล์ image ${SIZE_MB} MB + พาร์ทิชัน"
truncate -s "${SIZE_MB}M" "$IMG"
sgdisk -Z "$IMG" >/dev/null
sgdisk -n1:2048:+256M -t1:0700 -c1:RIGCONF \
       -n2:0:+1M      -t2:EF02 -c2:BIOS \
       -n3:0:+256M    -t3:EF00 -c3:RIGEFI \
       -n4:0:0        -t4:8300 -c4:rigroot "$IMG"
echo "--- ตารางพาร์ทิชัน (GPT แบบ HiveOS) ---"; sgdisk -p "$IMG" | tail -n 6
LOOP=$(losetup --show -fP "$IMG")
udevadm settle || true
mkfs.vfat -F32 -n RIGEFI  "${LOOP}p3" >/dev/null
mkfs.vfat -F32 -n RIGCONF "${LOOP}p1" >/dev/null
mkfs.ext4 -q -L rigroot -m 1 "${LOOP}p4"
ROOT_UUID=$(blkid -s UUID -o value "${LOOP}p4")
EFI_UUID=$(blkid -s UUID -o value "${LOOP}p3")
CONF_UUID=$(blkid -s UUID -o value "${LOOP}p1")

mkdir -p "$R"
mount -o noatime "${LOOP}p4" "$R"

say "debootstrap Ubuntu $SUITE"
debootstrap --arch=amd64 --variant=minbase --components=main,restricted,universe,multiverse \
  --include=systemd-sysv,udev,kmod,ca-certificates,gnupg "$SUITE" "$R" "$MIRROR"

mkdir -p "$R/boot/efi" "$R/rigconf"
mount "${LOOP}p3" "$R/boot/efi"
mount -o iocharset=utf8,shortname=mixed "${LOOP}p1" "$R/rigconf"
for m in dev dev/pts proc sys run; do mount --bind "/$m" "$R/$m"; done

cat > "$R/etc/apt/sources.list" <<EOF
deb $MIRROR $SUITE main restricted universe multiverse
deb $MIRROR $SUITE-updates main restricted universe multiverse
deb http://security.ubuntu.com/ubuntu $SUITE-security main restricted universe multiverse
EOF
# ห้าม service เริ่มทำงานใน chroot
printf '#!/bin/sh\nexit 101\n' > "$R/usr/sbin/policy-rc.d"; chmod +x "$R/usr/sbin/policy-rc.d"
echo "rig" > "$R/etc/hostname"
printf '127.0.0.1 localhost\n127.0.1.1 rig\n::1 localhost ip6-localhost ip6-loopback\n' > "$R/etc/hosts"
cat > "$R/etc/fstab" <<EOF
UUID=$ROOT_UUID  /          ext4  noatime,commit=60,errors=remount-ro  0 1
UUID=$EFI_UUID   /boot/efi  vfat  umask=0077,nofail,x-systemd.device-timeout=10  0 2
UUID=$CONF_UUID  /rigconf   vfat  umask=0022,iocharset=utf8,shortname=mixed,flush,nofail,x-systemd.device-timeout=10  0 2
tmpfs            /tmp       tmpfs defaults,nosuid,nodev,size=256m  0 0
EOF

in_chroot() { chroot "$R" /usr/bin/env DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8 "$@"; }

say "ติดตั้ง kernel + เครื่องมือระบบ"
in_chroot apt-get update
in_chroot apt-get install -y --no-install-recommends \
  linux-generic-hwe-24.04 initramfs-tools linux-firmware \
  grub-pc-bin grub-efi-amd64-bin grub-efi-amd64-signed shim-signed grub2-common \
  systemd-timesyncd systemd-resolved iproute2 iputils-ping netbase \
  openssh-server sudo python3 curl less nano htop pciutils usbutils lshw \
  dosfstools e2fsprogs cloud-guest-utils gdisk parted tzdata kbd locales \
  ocl-icd-libopencl1 lm-sensors ethtool

KVER=$(ls "$R/lib/modules" | sort -V | tail -n1)
say "kernel $KVER — หาไดรเวอร์ NVIDIA แบบคอมไพล์มาแล้ว (signed · ไม่ต้องใช้ DKMS)"
NV=""
for b in $NV_BRANCHES; do
  if in_chroot apt-cache show "linux-modules-nvidia-$b-$KVER" >/dev/null 2>&1; then NV=$b; break; fi
done
[ -n "$NV" ] || { echo "ไม่พบ linux-modules-nvidia สำหรับ $KVER"; exit 1; }
say "NVIDIA $NV"
in_chroot apt-get install -y --no-install-recommends \
  "linux-modules-nvidia-$NV-$KVER" "nvidia-kernel-common-$NV" "nvidia-utils-$NV" \
  "libnvidia-compute-$NV" "nvidia-compute-utils-$NV" "libnvidia-cfg1-$NV"
echo "$NV" > "$R/etc/rig-nvidia-branch"
in_chroot apt-get clean   # .deb ที่โหลดมาไม่ต้องเก็บ (พื้นที่ root จำกัด)

say "kernel สำรอง 6.8 (GA) — การ์ดแลนเก่าบนบอร์ดขุด (RTL8105e) ไม่ขึ้นลิงก์บน kernel ใหม่ · rig-netfix สลับให้เอง"
in_chroot apt-get install -y --no-install-recommends linux-generic   # มี headers: ไดรเวอร์ NVIDIA สำเร็จรูปต้องใช้ตอนติดตั้ง
KGA=$(ls "$R/lib/modules" | grep '^6\.8\.' | sort -V | tail -n1)
[ -n "$KGA" ] || { echo "ไม่พบ kernel 6.8"; exit 1; }
in_chroot apt-get install -y --no-install-recommends "linux-modules-nvidia-$NV-$KGA" \
  || echo "⚠ ไม่มีไดรเวอร์ NVIDIA สำเร็จรูปสำหรับ $KGA (kernel สำรองจะได้แค่เน็ต)"
echo "kernel หลัก $KVER · สำรอง $KGA"

say "ผู้ใช้ / ภาษา / service"
in_chroot sed -i 's/^# *en_US.UTF-8/en_US.UTF-8/' /etc/locale.gen
in_chroot locale-gen >/dev/null
echo 'LANG=C.UTF-8' > "$R/etc/default/locale"
in_chroot useradd -m -s /bin/bash -G sudo,video rig
in_chroot passwd -l rig >/dev/null
in_chroot passwd -l root >/dev/null

cp -a "$HERE/overlay/." "$R/"
chmod 0440 "$R/etc/sudoers.d/rig"
chmod +x "$R/opt/rig/bin/"*
mkdir -p "$R/opt/rig/miners" "$R/var/lib/rig"
cp -a "$REPO/app" "$REPO/web" "$REPO/rigconf-defaults" "$R/opt/rig/"
find "$R/opt/rig" -name '__pycache__' -prune -exec rm -rf {} +
# ค่าเริ่มต้นวางลงพาร์ทิชัน RIGCONF เลย (เสียบเข้า Windows หลังเขียนแฟลชแล้วเห็นไฟล์ทันที)
cp -r "$REPO/rigconf-defaults/." "$R/rigconf/"

say "SRBMiner-Multi (Linux) ล่าสุด"
REL=$(curl -fsSL ${GITHUB_TOKEN:+-H "Authorization: Bearer $GITHUB_TOKEN"} \
  https://api.github.com/repos/doktor83/SRBMiner-Multi/releases/latest)
VER=$(python3 -c 'import json,sys;print(json.load(sys.stdin)["tag_name"])' <<<"$REL")
URL=$(python3 -c 'import json,sys;a=json.load(sys.stdin)["assets"];print(next(x["browser_download_url"] for x in a if "Linux" in x["name"] and x["name"].endswith((".tar.gz",".tar.xz")) and not x["name"].startswith("srbminer_custom")))' <<<"$REL")
MD5URL=$(python3 -c 'import json,sys;a=json.load(sys.stdin)["assets"];print(next((x["browser_download_url"] for x in a if "Linux" in x["name"] and x["name"].endswith(".md5")),""))' <<<"$REL")
TMP=$(mktemp -d)
curl -fsSL -o "$TMP/srb.tar" "$URL"
if [ -n "$MD5URL" ]; then
  WANT=$(curl -fsSL "$MD5URL" | awk '{print tolower($1)}')
  GOT=$(md5sum "$TMP/srb.tar" | awk '{print $1}')
  [ "$WANT" = "$GOT" ] || { echo "SRBMiner MD5 ไม่ตรง ($GOT != $WANT)"; exit 1; }
  echo "MD5 OK $GOT"
fi
mkdir -p "$R/opt/rig/miners/srbminer-$VER"
tar -xf "$TMP/srb.tar" -C "$R/opt/rig/miners/srbminer-$VER"
EXE=$(find "$R/opt/rig/miners/srbminer-$VER" -name SRBMiner-MULTI -type f | head -n1)
[ -n "$EXE" ] || { echo "ไม่พบ SRBMiner-MULTI ใน tar"; exit 1; }
chmod 755 "$EXE"
echo "SRBMiner $VER → ${EXE#$R}"

say "เปิด/ปิด service"
in_chroot systemctl enable systemd-networkd systemd-resolved systemd-timesyncd \
  rig-firstboot.service rig-setup.service rig-dashboard.service rig-console.service rig-diag.timer rig-netfix.service
in_chroot systemctl enable nvidia-persistenced.service || echo "nvidia-persistenced: static/ไม่มี (ข้าม)"
in_chroot systemctl disable ssh.service ssh.socket 2>/dev/null || true   # usb_setup เปิดให้เมื่อตั้ง SSH_PASSWORD
in_chroot systemctl mask systemd-networkd-wait-online.service apt-daily.timer apt-daily-upgrade.timer \
  motd-news.timer e2scrub_reap.service 2>/dev/null || true
in_chroot systemctl set-default multi-user.target
ln -sf /usr/share/zoneinfo/Asia/Bangkok "$R/etc/localtime"; echo "Asia/Bangkok" > "$R/etc/timezone"
cat > "$R/etc/issue" <<'EOF'
Rig USB (Ubuntu \r) - \n  IP: \4
Web dashboard: http://\4:8080   (status screen: Alt+F1)

EOF

say "GRUB (UEFI + BIOS)"
KIMG=vmlinuz-$KVER
KINI=initrd.img-$KVER
GIMG=vmlinuz-$KGA
GINI=initrd.img-$KGA
in_chroot update-initramfs -u -k all
ls -la "$R/boot"
# ค่าบูต (28/12 เทียบ HiveOS "Ergo2" บอร์ด X79 + RTL8105e เดียวกันทาง SSH):
#  r8169/PHY RTL8208 ตัวเดียวกัน แต่ PHY ใช้ irq=MAC → ลิงก์ขึ้นได้ต่อเมื่อ interrupt ของการ์ดแลนมาถึง
#  Ubuntu เปิด Intel IOMMU (VT-d) เป็นค่าเริ่มต้น → บน X79 รุ่นนี้ interrupt ไม่มา ลิงก์ค้าง Down
#  HiveOS ใส่ iommu=soft pci=noaer → ใช้ได้ · ห้ามใส่ pcie_aspm=off
CMDLINE="root=UUID=$ROOT_UUID ro quiet loglevel=3 consoleblank=0 iommu=soft pci=noaer fsck.repair=yes console=ttyS0,115200 console=tty0"
# ค่าบูตที่พิสูจน์แล้วว่าบูตขึ้นบน BTC79X5 (ใช้เมื่อรอบก่อนค้างก่อนถึง Linux)
PLAIN="root=UUID=$ROOT_UUID ro quiet loglevel=3 consoleblank=0 fsck.repair=yes console=ttyS0,115200 console=tty0"
mkdir -p "$R/boot/grub"
cat > "$R/boot/grub/grub.cfg" <<EOF
set timeout=3
insmod part_gpt
insmod ext2
search --no-floppy --fs-uuid --set=root $ROOT_UUID
set prefix=(\$root)/boot/grub
# ป้ายบอกขั้นการบูตบนไดรฟ์ RIGCONF (อ่านจาก Windows ได้): GRUB ตั้ง rig_grub=reached · Linux ล้างเมื่อบูตสำเร็จ
# รอบก่อนยังเป็น reached = ค้างก่อนถึง Linux → รอบนี้ใช้ค่าบูตแบบเดิมที่บูตได้แน่ (plain) · แค่ปิดเปิดเครื่องใหม่
search --no-floppy --fs-uuid --set=rigconf $CONF_UUID
set rig_safe=
if [ -n "\$rigconf" ] ; then
  load_env -f (\$rigconf)/boot-stage.env rig_grub
  if [ "\$rig_grub" = "reached" ] ; then set rig_safe=1 ; fi
  set rig_grub=reached
  save_env -f (\$rigconf)/boot-stage.env rig_grub
fi
# rig-netfix เลือก kernel ให้: next_entry = ลองครั้งเดียว · saved_entry = ใช้ตลอด (เครื่องไม่มีจอ เลือกเมนูเองไม่ได้)
load_env
set default=0
if [ "\${saved_entry}" ] ; then set default="\${saved_entry}" ; fi
if [ "\${next_entry}" ] ; then set default="\${next_entry}" ; set next_entry= ; save_env next_entry ; fi
if [ "\$rig_safe" = "1" ] ; then set default=plain ; fi
if loadfont unicode ; then set gfxmode=auto ; insmod all_video ; terminal_output gfxterm ; fi
menuentry "Rig USB - mine (kernel $KVER)" --id hwe {
  linux /boot/$KIMG $CMDLINE
  initrd /boot/$KINI
}
menuentry "Rig USB - older kernel $KGA (old LAN chips)" --id ga {
  linux /boot/$GIMG $CMDLINE
  initrd /boot/$GINI
}
menuentry "Rig USB - plain boot options (last boot hung)" --id plain {
  linux /boot/$KIMG $PLAIN
  initrd /boot/$KINI
}
menuentry "Rig USB - safe graphics (nomodeset)" --id safe {
  linux /boot/$KIMG $PLAIN nomodeset
  initrd /boot/$KINI
}
EOF
in_chroot grub-editenv /boot/grub/grubenv create
in_chroot grub-editenv /rigconf/boot-stage.env create   # GRUB เขียนทับในที่เดิมได้ (ต้องมีไฟล์ 1 KB ก่อน)
in_chroot grub-install --target=i386-pc --boot-directory=/boot "$LOOP"
in_chroot grub-install --target=x86_64-efi --efi-directory=/boot/efi --boot-directory=/boot \
  --removable --no-nvram --uefi-secure-boot
STUB="search.fs_uuid $ROOT_UUID root
set prefix=(\$root)/boot/grub
configfile \$prefix/grub.cfg"
for d in EFI/BOOT EFI/ubuntu boot/grub; do mkdir -p "$R/boot/efi/$d"; printf '%s\n' "$STUB" > "$R/boot/efi/$d/grub.cfg"; done
# GRUB signed ของ Ubuntu (ใช้กับ Secure Boot) หา /.disk/info ก่อน แล้วใช้ ($root)/boot/grub/grub.cfg ของไดรฟ์นั้น
mkdir -p "$R/boot/efi/.disk" "$R/.disk"
echo "Rig USB" > "$R/boot/efi/.disk/info"; echo "Rig USB" > "$R/.disk/info"
echo "--- embedded config ของ grubx64.efi ---"
grep -a -o -E '(search|set prefix|source|configfile|if \[)[^;]{0,120}' "$R/boot/efi/EFI/BOOT/grubx64.efi" | head -n 25 || true
ls -la "$R/boot/efi/EFI/BOOT"

say "เก็บกวาด"
rm -f "$R/usr/sbin/policy-rc.d"
in_chroot apt-get clean
rm -rf "$R/var/lib/apt/lists/"* "$R/var/log/"*.log "$R/tmp/"* "$R/root/.cache"
rm -f "$R/etc/ssh/ssh_host_"*
truncate -s 0 "$R/etc/machine-id"; rm -f "$R/var/lib/dbus/machine-id"
ln -sf /run/systemd/resolve/stub-resolv.conf "$R/etc/resolv.conf"
cat > "$R/etc/rig-usb-release" <<EOF
built=$(date -u +%Y-%m-%dT%H:%MZ)
kernel=$KVER (fallback $KGA)
nvidia=$NV
srbminer=$VER
commit=${GITHUB_SHA:-local}
EOF
cp "$R/etc/rig-usb-release" "$OUT/release.txt"
cat "$OUT/release.txt"
df -h "$R" | tail -n1
sync
fstrim -v "$R" || true

for m in boot/efi rigconf dev/pts dev proc sys run; do umount "$R/$m"; done
umount "$R"
e2fsck -fy "${LOOP}p4" >/dev/null || true
losetup -d "$LOOP"; LOOP=""
say "เสร็จ: $IMG"
ls -lsh "$IMG"
