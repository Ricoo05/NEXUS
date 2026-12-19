<#
.SYNOPSIS
  Stop the NEXUS server that Start-NEXUS.ps1 started, and clean up stale PID files.

.DESCRIPTION
  Only the process recorded in .nexus\run\backend.pid is stopped, and only if its command line is a NEXUS
  server (so a recycled PID is never killed). The whole process tree is ended, because a venv python.exe is
  a launcher in front of the real interpreter. State lives in SQLite WAL, which is crash-safe.
  A server NEXUS did not start itself (no PID file) is reported but never killed.
#>
[CmdletBinding()]
param([int]$Port = 8765)

$ErrorActionPreference = 'Stop'
$RepoRoot = $PSScriptRoot
. (Join-Path $RepoRoot 'scripts\NexusCommon.ps1')
$P = Get-NexusPaths -RepoRoot $RepoRoot

$stoppedAny = $false
$tracked = Get-NexusTrackedProcess -Paths $P
if ($tracked) {
  Write-Host "Stopping NEXUS (PID $($tracked.Id))..." -ForegroundColor Cyan
  if (Stop-NexusProcessTree -ProcessId $tracked.Id) {
    Write-Host 'Stopped.' -ForegroundColor Green
    $stoppedAny = $true
  } else {
    Write-Warning "Could not stop PID $($tracked.Id). End it from Task Manager (python.exe, command line contains 'nexus')."
  }
} else {
  Write-Host 'No tracked NEXUS server process is running.'
}

# Drop stale PID files (the tracked one, plus any other *.pid whose process is gone).
Remove-NexusPidFiles -Paths $P
if (Test-Path -LiteralPath $P.RunDir) {
  foreach ($file in @(Get-ChildItem -LiteralPath $P.RunDir -Filter '*.pid' -ErrorAction SilentlyContinue)) {
    $raw = Get-Content -LiteralPath $file.FullName -ErrorAction SilentlyContinue | Select-Object -First 1
    $id = 0
    if (-not [int]::TryParse(("$raw").Trim(), [ref]$id) -or -not (Get-Process -Id $id -ErrorAction SilentlyContinue)) {
      Remove-Item -LiteralPath $file.FullName -Force -ErrorAction SilentlyContinue
      Write-Host "Removed stale $($file.Name)"
    }
  }
}

if ((Test-NexusPort -Port $Port) -and (Get-NexusHealth -Port $Port)) {
  Write-Warning "A NEXUS server is still answering on port $Port, but it was not started by Start-NEXUS.ps1 (no tracked PID). Stop it from the terminal that launched it."
  exit 1
}
if (-not $stoppedAny) { Write-Host "Port $Port is free." }
exit 0
