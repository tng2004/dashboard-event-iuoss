# Cài tác vụ Task Scheduler "Album Server": chạy run-server.ps1 (ẩn cửa sổ) mỗi khi người dùng này đăng nhập Windows.
# Không cần quyền admin. Gỡ: Unregister-ScheduledTask -TaskName "Album Server" -Confirm:$false
param([string]$TaskName = "Album Server", [switch]$NoStart)
$ErrorActionPreference = "Stop"
$script = Join-Path $PSScriptRoot "run-server.ps1"
$root = Split-Path $PSScriptRoot

$action = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$script`"" `
    -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
    -Principal $principal -Description "Web server album ảnh (http://127.0.0.1:8100)" -Force | Out-Null
Write-Host "Da cai tac vu '$TaskName' (chay khi dang nhap)."
if (-not $NoStart) {
    Start-ScheduledTask -TaskName $TaskName
    Write-Host "Da khoi dong server."
}
