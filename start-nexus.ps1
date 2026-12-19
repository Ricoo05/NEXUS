# One-command local launcher for NEXUS (loopback-only backend + Vite Command Center UI).
param(
  [int]$ApiPort = 8765,
  [int]$UiPort = 5173
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
  $AltVenv = "C:\Users\arhit\Documents\Codex\2026-10-22\i\outputs\NEXUS-worktrees\codex-backend\.venv\Scripts\python.exe"
  if (Test-Path $AltVenv) { $VenvPython = $AltVenv } else { $VenvPython = "python" }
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
