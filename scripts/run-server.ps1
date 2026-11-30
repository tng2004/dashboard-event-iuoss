# Chạy web server, tự khởi động lại nếu bị dừng. Chỉ nghe localhost; Cloudflare Tunnel đưa ra ngoài.
param([int]$Port = 8100)
Set-Location (Split-Path $PSScriptRoot)
while ($true) {
    # chỉ 1 tiến trình uvicorn (không thêm --workers); tăng tải bằng WORKERS trong .env.
    # limit-concurrency cao để giờ cao điểm request vào hàng đợi phân luồng (LANE_*) thay vì bị từ chối 503 ngay;
    # đo bằng scripts/rushtest.py: 400 thì 1000 máy cùng lúc thất bại gần hết, 2000 thì thành công 100%.
    & .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port $Port --no-access-log --limit-concurrency 2000 --backlog 2048
    Write-Host "Server dung (ma $LASTEXITCODE). Khoi dong lai sau 5 giay..."
    Start-Sleep -Seconds 5
}
