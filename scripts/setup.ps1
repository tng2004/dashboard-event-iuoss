# Cài môi trường Python (cần Python 3.12)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot)
if (-not (Test-Path .venv)) { py -3.12 -m venv .venv }
$python = ".\.venv\Scripts\python.exe"
& $python -m pip install -r requirements.txt
if ($LASTEXITCODE) { exit $LASTEXITCODE }
& $python -m pip install --no-deps -r requirements-nodeps.txt
if ($LASTEXITCODE) { exit $LASTEXITCODE }
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
& $python manage.py ensure-secret
if ($LASTEXITCODE) { exit $LASTEXITCODE }
& $python manage.py download-models
if ($LASTEXITCODE) { exit $LASTEXITCODE }
Write-Host "Xong. Tiep theo: .\.venv\Scripts\python.exe manage.py setup-mysql"
