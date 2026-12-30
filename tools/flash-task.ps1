# เขียน rig-usb.img ลงแฟลช Rig USB — รันโดย Scheduled Task "RigUsbFlash" (สิทธิ์ Admin) ที่ setup-flash-task.bat สร้าง
# Claude เตรียมไฟล์ out\rig-usb.img + out\flash-request.json แล้วสั่ง `schtasks /Run /TN RigUsbFlash`
# ความปลอดภัย: เขียนเฉพาะดิสก์ USB ที่มีไดรฟ์ RIGCONF ขนาดไม่เกิน 128 GB ไม่ใช่ดิสก์บูต/ระบบ และ serial ตรงกับที่ขอ
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Out = Join-Path $Root "out"
$ReqFile = Join-Path $Out "flash-request.json"
$ResFile = Join-Path $Out "flash-result.json"
$Progress = Join-Path $Out "flash-progress.json"
$Python = "C:\Users\User\AppData\Local\Programs\Python\Python311\python.exe"
$log = New-Object System.Collections.Generic.List[string]
function Say($m) { $log.Add("$(Get-Date -Format HH:mm:ss) $m") }
function Finish($ok, $msg) {
  Say $msg
  @{ ok = $ok; message = $msg; log = $log; id = $req.id; finished = (Get-Date).ToString("s") } |
    ConvertTo-Json -Depth 4 | Set-Content -Path $ResFile -Encoding UTF8
  exit ([int](-not $ok))
}

# ข้อผิดพลาดใดๆ ที่ไม่คาดไว้ → บันทึกผลเสมอ (เดิมสคริปต์ตายเงียบ ไม่มี flash-result.json)
trap { Finish $false "ผิดพลาด: $($_.Exception.Message) (บรรทัด $($_.InvocationInfo.ScriptLineNumber))" }

try {
  $req = Get-Content $ReqFile -Raw -Encoding UTF8 | ConvertFrom-Json
} catch { $req = $null; Finish $false "อ่าน flash-request.json ไม่ได้: $($_.Exception.Message)" }
Remove-Item $ResFile, $Progress -ErrorAction SilentlyContinue
Say "คำขอ $($req.id): disk $($req.disk) serial $($req.serial) image $($req.image)"

# ---------- โหมดอ่านอย่างเดียว: คัดลอกส่วนต้นของพาร์ทิชัน Linux ในแฟลช HiveOS มาให้ Claude ดู kernel/ไดรเวอร์ ----------
if ($req.action -eq "readhive") {
  $d = Get-Disk -Number $req.disk -ErrorAction SilentlyContinue
  if (-not $d -or $d.BusType -ne "USB" -or $d.IsBoot -or $d.IsSystem) { Finish $false "ดิสก์ $($req.disk) ไม่ใช่ USB ที่อ่านได้" }
  if ("$($d.SerialNumber)".Trim() -ne "$($req.serial)".Trim()) { Finish $false "serial ไม่ตรง — ไม่อ่าน" }
  $hive = Get-Partition -DiskNumber $d.Number | Get-Volume -ErrorAction SilentlyContinue | Where-Object FileSystemLabel -eq "HIVE"
  if (-not $hive) { Finish $false "ดิสก์ $($req.disk) ไม่มีพาร์ทิชัน HIVE — ไม่ใช่แฟลช HiveOS" }
  if ($req.head) {   # ส่วนหัวดิสก์ (MBR + ตาราง GPT) — ดูโครงแบบที่บอร์ดบูตได้
    $off = 0; $len = [int64]$req.head; $outName = "hive-head.bin"
  } else {
    $p = Get-Partition -DiskNumber $d.Number | Where-Object { $_.GptType -eq "{0fc63daf-8483-4772-8e79-3d69d8477de4}" -or $_.MbrType -eq 131 } | Sort-Object Size -Descending | Select-Object -First 1
    if (-not $p) { Finish $false "ไม่พบพาร์ทิชัน Linux" }
    $off = $p.Offset; $len = [Math]::Min([int64]$req.bytes, [int64]$p.Size); $outName = "hive-root.img"
  }
  Say "อ่าน offset $off ยาว $len ไบต์ → $outName (อ่านอย่างเดียว)"
  $ErrorActionPreference = "Continue"   # stderr ของ python ห้ามทำให้สคริปต์ตายก่อนเขียนผล
  & $Python -I (Join-Path $PSScriptRoot "read_part.py") $d.Number $off $len (Join-Path $Out $outName) 2>&1 | ForEach-Object { Say "$_" }
  $code = $LASTEXITCODE; $ErrorActionPreference = "Stop"
  if ($code -ne 0) { Finish $false "อ่านไม่สำเร็จ" }
  Finish $true "คัดลอกจากแฟลช HiveOS ไว้ที่ out\$outName แล้ว"
}

# ---------- ตรวจไฟล์ image ----------
$img = Join-Path $Out "rig-usb.img"
if (-not (Test-Path $img)) { Finish $false "ไม่พบ $img" }
$hash = (Get-FileHash $img -Algorithm SHA256).Hash.ToLower()
if ($hash -ne $req.sha256.ToLower()) { Finish $false "sha256 ของ image ไม่ตรงกับคำขอ ($hash)" }
Say "image OK sha256 $hash ($([math]::Round((Get-Item $img).Length/1MB)) MB)"

# ---------- ตรวจดิสก์เป้าหมาย ----------
$d = Get-Disk -Number $req.disk -ErrorAction SilentlyContinue
if (-not $d) { Finish $false "ไม่พบดิสก์หมายเลข $($req.disk)" }
if ($d.BusType -ne "USB") { Finish $false "ดิสก์ $($req.disk) ไม่ใช่ USB ($($d.BusType)) — ไม่เขียน" }
if ($d.IsBoot -or $d.IsSystem) { Finish $false "ดิสก์ $($req.disk) เป็นดิสก์บูต/ระบบ — ไม่เขียน" }
if ($d.Size -gt 128GB) { Finish $false "ดิสก์ $($req.disk) ใหญ่เกิน 128 GB — ไม่เขียน" }
if ("$($d.SerialNumber)".Trim() -ne "$($req.serial)".Trim()) { Finish $false "serial ไม่ตรง (เจอ '$($d.SerialNumber)') — อาจเสียบแฟลชคนละอัน ไม่เขียน" }
# แฟลช Rig USB (RIGCONF) หรือแฟลช HiveOS (HIVE) ที่จะเปลี่ยนมาใช้ Rig USB — นอกจากนี้ไม่เขียน
$conf = Get-Partition -DiskNumber $d.Number -ErrorAction SilentlyContinue | Get-Volume -ErrorAction SilentlyContinue |
  Where-Object { $_.FileSystemLabel -eq "RIGCONF" -or $_.FileSystemLabel -eq "HIVE" } | Select-Object -First 1
if (-not $conf) { Finish $false "ดิสก์ $($req.disk) ไม่มีไดรฟ์ RIGCONF หรือ HIVE — ไม่ใช่แฟลชขุด ไม่เขียน" }
Say "ดิสก์ OK: $($d.FriendlyName) $([math]::Round($d.Size/1GB,1)) GB · $($conf.FileSystemLabel) = $($conf.DriveLetter):"

# ---------- สำรองค่าตั้งใน RIGCONF ----------
$bak = Join-Path $Out ("rigconf-backup-" + (Get-Date -Format yyyyMMdd-HHmmss))
New-Item -ItemType Directory -Force $bak | Out-Null
Get-ChildItem "$($conf.DriveLetter):\" -Force | Where-Object Name -ne "System Volume Information" | Copy-Item -Destination $bak -Recurse -Force
Say "สำรองค่าตั้งไว้ที่ $bak"

# ---------- เขียน ----------
# แฟลชไดร์ฟ (removable) ตั้ง offline ไม่ได้ → flash_write.py ล็อก+ปลดทุกไดรฟ์ของแฟลชไว้ระหว่างเขียนแทน
# ทุก volume ของแฟลช: มีอักษร → ใช้อักษร · ไม่มี (ESP ของ GPT ที่ Windows เมานต์เงียบๆ) → ใช้ path \\?\Volume{guid}\
$vols = @(Get-Partition -DiskNumber $d.Number | ForEach-Object {
  if ($_.DriveLetter) { "$($_.DriveLetter)" } else { $_.AccessPaths | Where-Object { $_ -like '\\?\Volume*' } | Select-Object -First 1 }
} | Where-Object { $_ })
$letters = $vols -join ";"
Say "เริ่มเขียน (ล็อก $($vols.Count) volume ระหว่างเขียน: $letters)"
$ErrorActionPreference = "Continue"
& $Python -I (Join-Path $PSScriptRoot "flash_write.py") $d.Number $img $Progress $letters 2>&1 | ForEach-Object { Say "$_" }
$code = $LASTEXITCODE
$ErrorActionPreference = "Stop"
Start-Sleep 3
Update-HostStorageCache
if ($code -ne 0) { Finish $false "เขียนแฟลชไม่สำเร็จ (python exit $code) — ค่าตั้งเดิมอยู่ที่ $bak" }

# ---------- คืนค่าตั้ง ----------
$vol = $null
for ($i = 0; $i -lt 30 -and -not $vol; $i++) {
  Start-Sleep 1
  Update-HostStorageCache
  $vol = Get-Partition -DiskNumber $d.Number -ErrorAction SilentlyContinue | Get-Volume -ErrorAction SilentlyContinue |
    Where-Object { $_.FileSystemLabel -eq "RIGCONF" } | Select-Object -First 1
}
if (-not $vol) { Finish $true "เขียนสำเร็จ แต่ยังไม่เห็นไดรฟ์ RIGCONF ใหม่ — คืนค่าตั้งเองจาก $bak" }
if (-not $vol.DriveLetter) {
  $p = Get-Partition -DiskNumber $d.Number | Where-Object { ($_ | Get-Volume).FileSystemLabel -eq "RIGCONF" } | Select-Object -First 1
  $p | Add-PartitionAccessPath -AssignDriveLetter
  $vol = $p | Get-Volume
}
$t = "$($vol.DriveLetter):"
foreach ($f in "dashboard.conf", "hive-config\rig.conf", "hive-config\wallet.conf", "hive-config\nvidia-oc.conf", "hive-config\autofan.conf") {
  if (Test-Path "$bak\$f") { Copy-Item -Force "$bak\$f" "$t\$f"; Say "คืน $f" }
}
if (Test-Path "$bak\data") { Copy-Item -Recurse -Force "$bak\data" "$t\"; Say "คืน data\" }
Finish $true "เขียนแฟลชเสร็จ + คืนค่าตั้งแล้ว ($t)"
