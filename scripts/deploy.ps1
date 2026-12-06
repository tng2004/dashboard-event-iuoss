# Deploy code đang có trong D:\Album lên server đang chạy (cùng máy):
#   1. chạy test (bỏ qua bằng -SkipTests), test hỏng thì dừng, server cũ vẫn chạy
#   2. requirements*.txt đổi thì dừng hẳn server, cài lại thư viện
#   3. khởi động lại server êm: tạo data\restart.request, server xử lý nốt request, lưu bộ đếm rồi tự dừng,
#      run-server.ps1 chạy lại với code mới (chưa chạy thì bật tác vụ "Album Server")
#   4. chờ /health trả lời, ghi commit đã deploy vào data\deploy-state.json, nhật ký ở logs\deploy.log
# -Auto (auto-deploy.ps1 gọi): không deploy khi còn file đang sửa dở chưa commit.
param([switch]$SkipTests, [switch]$Auto, [int]$Port = 8100, [string]$TaskName = "Album Server")
$ErrorActionPreference = "Continue"
# git và python in ra UTF-8, còn tác vụ chạy ngầm đọc theo bảng mã OEM nên tiếng Việt trong nhật ký bị vỡ
try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false } catch { }
$OutputEncoding = New-Object System.Text.UTF8Encoding $false
$env:PYTHONIOENCODING = "utf-8"
$root = Split-Path $PSScriptRoot
Set-Location $root
New-Item -ItemType Directory -Force logs, data | Out-Null
$python = Join-Path $root ".venv\Scripts\python.exe"
$logFile = Join-Path $root "logs\deploy.log"
$stateFile = Join-Path $root "data\deploy-state.json"
$flag = Join-Path $root "data\restart.request"

function Say([string]$text) {
    $line = "{0:yyyy-MM-dd HH:mm:ss} {1}" -f (Get-Date), $text
    Write-Host $line
    Add-Content -Path $logFile -Value $line -Encoding UTF8
}
function Read-State {
    $state = [pscustomobject]@{ commit = ""; deps = ""; failed = ""; deployed_at = "" }
    if (Test-Path $stateFile) {
        try {
            $saved = Get-Content $stateFile -Raw -Encoding UTF8 | ConvertFrom-Json
            foreach ($key in "commit", "deps", "failed", "deployed_at") { if ($saved.$key) { $state.$key = [string]$saved.$key } }
        } catch { }
    }
    return $state
}
function Save-State($state) { $state | ConvertTo-Json | Set-Content $stateFile -Encoding UTF8 }
function Test-Up {
    try { return [bool](Invoke-RestMethod "http://127.0.0.1:$Port/health" -TimeoutSec 3).ok } catch { return $false }
}
function Get-ServerProcess {
    Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" |
        Where-Object { $_.CommandLine -match 'uvicorn app\.main:app' -and $_.CommandLine -match "--port $Port\b" }
}
function Get-LoopProcess {
    Get-CimInstance Win32_Process -Filter "Name = 'powershell.exe'" |
        Where-Object { $_.CommandLine -match 'run-server\.ps1' }
}
function Get-DepsHash {
    $text = (Get-Content requirements.txt -Raw) + (Get-Content requirements-nodeps.txt -Raw)
    $sha = [System.Security.Cryptography.SHA256]::Create()
    return [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($text))).Replace("-", "")
}
function Stop-Server([int]$Wait = 60) {
    # dừng êm qua file yêu cầu; quá thời gian thì mới tắt cứng
    $old = @(Get-ServerProcess)
    if (-not $old) { return }
    New-Item -ItemType File -Force $flag | Out-Null
    $deadline = (Get-Date).AddSeconds($Wait)
    while ((Get-Date) -lt $deadline) {
        if (-not (@($old | Where-Object { Get-Process -Id $_.ProcessId -ErrorAction SilentlyContinue }))) { return }
        Start-Sleep -Milliseconds 500
    }
    Say "Server khong tu dung sau $Wait giay: tat cung"
    $old | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Remove-Item $flag -ErrorAction SilentlyContinue
}
function Start-Loop {
    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
        Start-ScheduledTask -TaskName $TaskName
    } else {
        Start-Process powershell.exe -WindowStyle Hidden -WorkingDirectory $root `
            -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$root\scripts\run-server.ps1`" -Port $Port"
    }
}

# chỉ một lần deploy tại một thời điểm
$lockPath = Join-Path $root "data\deploy.lock"
try { $lock = [IO.File]::Open($lockPath, 'OpenOrCreate', 'ReadWrite', 'None') }
catch { Write-Host "Dang co mot lan deploy khac chay."; exit 2 }

try {
    $commit = (git rev-parse HEAD).Trim()
    $short = $commit.Substring(0, 7)
    $subject = (git log -1 --format=%s).Trim()
    $dirty = @(git status --porcelain --untracked-files=no)
    if ($dirty) {
        if ($Auto) { Say "Bo qua auto deploy $short`: con $($dirty.Count) file sua do chua commit"; exit 0 }
        Say "Canh bao: $($dirty.Count) file chua commit cung duoc deploy (server chay thang tu thu muc nay)"
    }
    $state = Read-State
    Say "Deploy $short - $subject"

    if (-not $SkipTests) {
        Say "Chay test..."
        $out = & $python -m pytest -q -p no:cacheprovider 2>&1 | Out-String
        $code = $LASTEXITCODE
        Add-Content -Path $logFile -Value $out -Encoding UTF8
        if ($code -ne 0) {
            Write-Host $out
            $state.failed = $commit
            Save-State $state
            Say "TEST HONG (ma $code): khong deploy, server cu van chay. Xem logs\deploy.log"
            exit 1
        }
        Say ("Test dat: " + (($out -split "`n" | Where-Object { $_ -match 'passed|failed' } | Select-Object -Last 1).Trim()))
    }

    $deps = Get-DepsHash
    $oldPid = @(Get-ServerProcess | ForEach-Object { $_.ProcessId })
    if ($deps -ne $state.deps -and $state.deps) {
        Say "requirements doi: dung han server de cai thu vien"
        Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        Get-LoopProcess | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
        Stop-Server
        & $python -m pip install -q -r requirements.txt
        if ($LASTEXITCODE -eq 0) { & $python -m pip install -q --no-deps -r requirements-nodeps.txt }
        if ($LASTEXITCODE -ne 0) { Say "CAI THU VIEN LOI: van khoi dong lai server, kiem tra ngay" }
        Start-Loop
    } elseif (-not (Get-LoopProcess)) {
        Say "Vong khoi dong lai (run-server.ps1) chua chay: bat tac vu '$TaskName'"
        Stop-Server
        Start-Loop
    } else {
        Say "Khoi dong lai server (dung em)..."
        Stop-Server
    }

    # chờ server mới (khác PID cũ) trả lời /health; nạp mô hình mất vài giây
    $deadline = (Get-Date).AddSeconds(180)
    $up = $false
    while ((Get-Date) -lt $deadline) {
        $now = @(Get-ServerProcess | Where-Object { $oldPid -notcontains $_.ProcessId })
        if ($now -and (Test-Up)) { $up = $true; break }
        Start-Sleep -Seconds 2
    }
    if (-not $up) {
        $state.failed = $commit
        Save-State $state
        Say "SERVER KHONG LEN sau 3 phut: chay tay .\scripts\run-server.ps1 de xem loi"
        exit 1
    }
    $state.commit = $commit
    $state.deps = $deps
    $state.failed = ""
    $state.deployed_at = (Get-Date).ToString("s")
    Save-State $state
    Say "XONG: server dang chay $short (http://127.0.0.1:$Port)"
    exit 0
} finally {
    $lock.Dispose()
}
