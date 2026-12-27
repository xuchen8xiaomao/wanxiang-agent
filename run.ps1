# Start production mode: PostgreSQL + bge-m3 (TEI) + admin consoles
# Usage:  .\run.ps1
#
# Prereq:
#   - Docker Desktop running (containers pg / tei are auto-started below)
#   - First time: python -m pip install -r requirements.txt

$ErrorActionPreference = "Continue"
Set-Location $PSScriptRoot

# docker CLI is not on PATH by default
$dockerBin = "C:\Program Files\Docker\Docker\resources\bin"
if (Test-Path $dockerBin) { $env:PATH = "$dockerBin;" + $env:PATH }

# ---- make sure dependency containers are running ----
if (Get-Command docker -ErrorAction SilentlyContinue) {
    foreach ($c in @("pg", "tei")) {
        $state = docker inspect $c --format '{{.State.Status}}' 2>$null
        if ($state -and $state -ne "running") {
            Write-Host "[docker] starting container: $c"
            docker start $c | Out-Null
        }
    }
}

# ---- app environment ----
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONUTF8 = "1"

# 本机提交内存容易吃紧，OpenBLAS 默认会按 CPU 核数申请线程缓冲，
# 申请失败会直接抛 "Memory allocation still failed"。限制成单线程即可。
$env:OPENBLAS_NUM_THREADS = "1"
$env:OMP_NUM_THREADS = "1"

$env:WX_MODE = "prod"
$env:WX_PG_DSN = "postgresql://postgres:dev@127.0.0.1:15432/wanxiang"
$env:WX_PROJECT = "mh_sy"

$env:WX_EMBED = "tei"
$env:WX_TEI_URL = "http://127.0.0.1:8080"
$env:WX_EMBED_MODEL = "bge-m3"

# template | deepseek  (key/base/model are read from .env.local)
$env:WX_LLM = "deepseek"

# ---- health check ----
Write-Host "[check] dependency health"
try {
    Invoke-WebRequest -Uri "http://127.0.0.1:8080/health" -UseBasicParsing -TimeoutSec 3 | Out-Null
    Write-Host "  TEI (bge-m3)  OK"
} catch {
    Write-Host "  WARN: TEI not responding. Run: docker start tei" -ForegroundColor Yellow
}

Write-Host ""
Write-Host "Starting app:  http://127.0.0.1:8000"
Write-Host "  store KB : http://127.0.0.1:8000/pb"
Write-Host "  mall KB  : http://127.0.0.1:8000/mall"
Write-Host "  data view: http://127.0.0.1:8000/admin"
Write-Host ""

python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
