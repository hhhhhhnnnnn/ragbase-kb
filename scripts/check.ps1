# ragbase 全量质量门禁：后端测试 → 前端测试 → 生产构建，任一失败即非零退出
$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
Write-Host "==> pytest" -ForegroundColor Cyan
& .venv\Scripts\python.exe -m pytest -q
if ($LASTEXITCODE -ne 0) { Write-Host "FAIL: pytest" -ForegroundColor Red; exit 1 }

Write-Host "==> vitest" -ForegroundColor Cyan
Set-Location (Join-Path $root 'web')
npx vitest run
if ($LASTEXITCODE -ne 0) { Write-Host "FAIL: vitest" -ForegroundColor Red; exit 1 }

Write-Host "==> build" -ForegroundColor Cyan
npm run build
if ($LASTEXITCODE -ne 0) { Write-Host "FAIL: build" -ForegroundColor Red; exit 1 }

Write-Host "ALL CHECKS PASSED" -ForegroundColor Green
