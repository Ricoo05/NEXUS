# Developer launcher: loopback backend + Vite dev server with hot reload.
# (Day-to-day desktop use: .\Start-NEXUS.ps1 at the repo root.)
param(
  [int]$ApiPort = 8765,
  [int]$UiPort = 5173
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
  if ($env:NEXUS_PYTHON -and (Test-Path $env:NEXUS_PYTHON)) {
    $VenvPython = $env:NEXUS_PYTHON
  } else {
    $VenvPython = "python"
  }
}

Write-Host "Starting NEXUS backend on http://127.0.0.1:$ApiPort (fail-closed)..." -ForegroundColor Cyan
$backend = Start-Process -FilePath $VenvPython -ArgumentList "-m nexus" -WorkingDirectory $RepoRoot -PassThru

Write-Host "Starting NEXUS Command Center on http://127.0.0.1:$UiPort..." -ForegroundColor Cyan
try {
  Set-Location (Join-Path $RepoRoot "frontend")
  pnpm dev --port $UiPort
} finally {
  if ($backend -and -not $backend.HasExited) {
    Stop-Process -Id $backend.Id -Force -ErrorAction SilentlyContinue
  }
}
