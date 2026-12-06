# Tự động deploy, do tác vụ "Album Auto Deploy" chạy mỗi 2 phút (cài bằng install-autodeploy.ps1):
#   - có remote "origin": kéo commit mới về (chỉ fast-forward, không đụng file đang sửa dở)
#   - commit hiện tại khác commit đã deploy thì gọi deploy.ps1 -Auto (chạy test, khởi động lại êm)
#     commit nào deploy hỏng (test hỏng / server không lên) thì không thử lại, chờ commit sau
#   - canh chừng: server tắt hẳn (không có tiến trình, không có vòng run-server.ps1) thì bật lại
param([int]$Port = 8100, [string]$TaskName = "Album Server")
$ErrorActionPreference = "Continue"
# git và python in ra UTF-8, còn tác vụ chạy ngầm đọc theo bảng mã OEM nên tiếng Việt trong nhật ký bị vỡ
try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false } catch { }
$OutputEncoding = New-Object System.Text.UTF8Encoding $false
$env:PYTHONIOENCODING = "utf-8"
$root = Split-Path $PSScriptRoot
Set-Location $root
New-Item -ItemType Directory -Force logs, data | Out-Null
$logFile = Join-Path $root "logs\deploy.log"
$stateFile = Join-Path $root "data\deploy-state.json"

function Say([string]$text) {
    Add-Content -Path $logFile -Value ("{0:yyyy-MM-dd HH:mm:ss} [auto] {1}" -f (Get-Date), $text) -Encoding UTF8
}

# 1. kéo code mới nếu có remote
if (git remote | Where-Object { $_ -eq "origin" }) {
    $branch = (git rev-parse --abbrev-ref HEAD).Trim()
    git fetch -q origin $branch 2>$null
    $behind = [int]((git rev-list --count "HEAD..origin/$branch" 2>$null) | Out-String).Trim()
    if ($behind -gt 0) {
        if (git status --porcelain --untracked-files=no) {
            Say "Co $behind commit moi tren origin/$branch nhung con file sua do: chua keo ve"
        } else {
            git merge -q --ff-only "origin/$branch" 2>$null
            if ($LASTEXITCODE -eq 0) { Say "Da keo $behind commit moi tu origin/$branch" }
            else { Say "Khong fast-forward duoc origin/$branch (lich su re nhanh): can xu ly tay" }
        }
    }
}

# 2. có commit chưa deploy thì deploy
$head = (git rev-parse HEAD).Trim()
$state = $null
if (Test-Path $stateFile) { try { $state = Get-Content $stateFile -Raw -Encoding UTF8 | ConvertFrom-Json } catch { } }
$pending = (-not $state) -or ($state.commit -ne $head -and $state.failed -ne $head)
# đang sửa dở (file chưa commit): chờ, không ghi nhật ký mỗi 2 phút
if ($pending -and -not (git status --porcelain --untracked-files=no)) {
    & (Join-Path $PSScriptRoot "deploy.ps1") -Auto -Port $Port -TaskName $TaskName *> $null
    exit $LASTEXITCODE
}

# 3. canh chừng server
$server = Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" |
    Where-Object { $_.CommandLine -match 'uvicorn app\.main:app' -and $_.CommandLine -match "--port $Port\b" }
$loop = Get-CimInstance Win32_Process -Filter "Name = 'powershell.exe'" |
    Where-Object { $_.CommandLine -match 'run-server\.ps1' }
if (-not $server -and -not $loop) {
    Say "Server dang tat: bat lai tac vu '$TaskName'"
    Start-ScheduledTask -TaskName $TaskName
}
