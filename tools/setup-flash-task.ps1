# สร้าง Scheduled Task "RigUsbFlash" (สิทธิ์สูงสุด · เรียกใช้ตามสั่งเท่านั้น ไม่มีตารางเวลา) — รันแบบ Admin ครั้งเดียว
$ErrorActionPreference = "Stop"
$script = Join-Path $PSScriptRoot "flash-task.ps1"
$user = "$env:USERDOMAIN\$env:USERNAME"
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$script`""
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 1) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName "RigUsbFlash" -Action $action -Principal $principal -Settings $settings -Force | Out-Null
Write-Host "สร้างงาน RigUsbFlash แล้ว — จากนี้ Claude สั่งเขียนแฟลช Rig USB ได้เองโดยไม่ต้องกด Admin อีก" -ForegroundColor Green
Write-Host "งานนี้เขียนเฉพาะดิสก์ USB ที่มีไดรฟ์ RIGCONF ขนาดไม่เกิน 128 GB · ลบงาน: schtasks /Delete /TN RigUsbFlash /F"
