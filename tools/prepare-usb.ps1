# คัดลอกค่าตั้งจาก Rig Dashboard บน Windows ลงแฟลชไดร์ฟ Rig USB (ไดรฟ์ RIGCONF)
param([string]$Source = "C:\TM_Code\hiveOS_dig")
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [Text.Encoding]::UTF8

$vol = Get-Volume -FileSystemLabel RIGCONF -ErrorAction SilentlyContinue | Where-Object DriveLetter | Select-Object -First 1
if (-not $vol) { Write-Host "ไม่พบไดรฟ์ RIGCONF — เสียบแฟลชที่เขียน rig-usb.img แล้วหรือยัง?" -ForegroundColor Red; exit 1 }
$dst = "$($vol.DriveLetter):\"
Write-Host "แฟลชไดร์ฟ: $dst   ต้นทาง: $Source" -ForegroundColor Cyan

$hive = Join-Path $Source "hive-config"
$data = Join-Path $Source "data"
New-Item -ItemType Directory -Force (Join-Path $dst "hive-config"), (Join-Path $dst "data") | Out-Null

function Read-Conf($path) {
  $h = @{}
  if (Test-Path $path) { foreach ($l in Get-Content $path -Encoding UTF8) { if ($l -match '^\s*([A-Za-z_][A-Za-z0-9_]*)=(.*)$') { $h[$matches[1]] = $matches[2].Trim().Trim('"') } } }
  return $h
}
function Write-Utf8($path, $text) { [IO.File]::WriteAllText($path, $text.Replace("`r`n", "`n"), (New-Object Text.UTF8Encoding($false))) }

$rig = Read-Conf (Join-Path $hive "rig.conf")
$old = Read-Conf (Join-Path $dst "hive-config\rig.conf")
$dash = Read-Conf (Join-Path $dst "dashboard.conf")
$def = if ($dash.RIG_NAME) { $dash.RIG_NAME } elseif ($old.WORKER_NAME -and $old.WORKER_NAME -ne "rig01") { $old.WORKER_NAME } else { "" }
Write-Host "ชื่อ worker บนเครื่อง Windows นี้คือ '$($rig.WORKER_NAME)' — แต่ละเครื่องขุดต้องใช้ชื่อไม่ซ้ำกัน (pool / แท็บฟาร์มจะแยกให้)"
$hint = if ($def) { $def } else { "ตั้งอัตโนมัติจากเลขการ์ดแลน เช่น rig-3fa2" }
$w = Read-Host "ชื่อ worker ของเครื่องขุดนี้ เช่น rig02 [Enter = $hint]"
if (-not $w) { $w = $def }
$w = ($w -replace '[^A-Za-z0-9_-]', '')
$tz = if ($rig.TIMEZONE) { $rig.TIMEZONE } else { "Asia/Bangkok" }
# rig.conf ใหม่: ไม่คัดลอก RIG_PASSWD / FARM ของ HiveOS (ไม่ได้ใช้ และเป็นข้อมูลลับ)
Write-Utf8 (Join-Path $dst "hive-config\rig.conf") @"
### Rig USB — ค่าแบบ HiveOS rig.conf (คัดลอกจาก Windows $(Get-Date -Format 'yyyy-MM-dd HH:mm')) ###
WORKER_NAME="$w"
TIMEZONE="$tz"
WD_ENABLED="$(if ($rig.WD_ENABLED) { $rig.WD_ENABLED } else { '1' })"
WD_MINER="$(if ($rig.WD_MINER) { $rig.WD_MINER } else { '3' })"
WD_REBOOT="$(if ($rig.WD_REBOOT) { $rig.WD_REBOOT } else { '5' })"
"@
foreach ($f in "wallet.conf", "nvidia-oc.conf") {
  if (Test-Path (Join-Path $hive $f)) { Copy-Item (Join-Path $hive $f) (Join-Path $dst "hive-config\$f") -Force; Write-Host "  ✓ hive-config\$f" }
}
foreach ($f in "flightsheets.json", "wallets.json", "oc_profiles.json", "settings.json") {
  if (Test-Path (Join-Path $data $f)) { Copy-Item (Join-Path $data $f) (Join-Path $dst "data\$f") -Force; Write-Host "  ✓ data\$f" }
}

$conf = Join-Path $dst "dashboard.conf"
# ชื่อเครื่องอยู่บรรทัด RIG_NAME ของ dashboard.conf ด้วย (ระบบใช้ค่านี้ก่อน)
$t = Get-Content $conf -Raw -Encoding UTF8
if ($t -match '(?m)^RIG_NAME=') { $t = [regex]::Replace($t, '(?m)^RIG_NAME=.*$', "RIG_NAME=`"$w`"") } else { $t = "RIG_NAME=`"$w`"`n" + $t }
Write-Utf8 $conf $t
Write-Host "  ✓ ชื่อเครื่อง: $(if ($w) { $w } else { '(ตั้งอัตโนมัติตอนบูต)' })"
$pw = Read-Host "รหัสผ่านหน้าเว็บของเครื่องขุด [Enter = ใช้ค่าเดิม/ให้เครื่องสุ่ม]"
if ($pw) {
  $t = Get-Content $conf -Raw -Encoding UTF8
  $t = [regex]::Replace($t, '(?m)^WEB_PASSWORD=.*$', "WEB_PASSWORD=`"$($pw.Replace('"',''))`"")
  Write-Utf8 $conf $t
  Write-Host "  ✓ ตั้งรหัสผ่านแล้ว"
}
Write-Host ""
Write-Host "เสร็จแล้ว — กด Eject แฟลชก่อนถอด แล้วเอาไปเสียบเครื่องขุด" -ForegroundColor Green
Write-Host "หมายเหตุ: ค่า OC (Power limit/Lock) เป็นของการ์ดในเครื่องนี้ ถ้าเครื่องขุดใช้การ์ดคนละรุ่น ให้ปรับในแท็บ Overclocking" -ForegroundColor Yellow
