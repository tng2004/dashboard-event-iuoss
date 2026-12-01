# Cài tác vụ Task Scheduler "Album Auto Deploy": chạy auto-deploy.ps1 mỗi 2 phút (và khi đăng nhập Windows),
# không hiện cửa sổ. Không cần quyền admin. Gỡ: Unregister-ScheduledTask -TaskName "Album Auto Deploy" -Confirm:$false
param([string]$TaskName = "Album Auto Deploy", [int]$Minutes = 2)
$ErrorActionPreference = "Stop"
$script = Join-Path $PSScriptRoot "auto-deploy.ps1"
$root = Split-Path $PSScriptRoot

# conhost --headless: không chớp cửa sổ PowerShell mỗi lần chạy
$action = New-ScheduledTaskAction -Execute "conhost.exe" `
    -Argument "--headless powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$script`"" `
    -WorkingDirectory $root
$every = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes $Minutes)
$logon = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Minutes 30) `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $every, $logon -Settings $settings `
    -Principal $principal -Description "Tu deploy commit moi cua D:\Album va bat lai server neu bi tat" -Force | Out-Null
Write-Host "Da cai tac vu '$TaskName' (moi $Minutes phut). Nhat ky: logs\deploy.log"
