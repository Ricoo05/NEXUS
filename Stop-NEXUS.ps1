<#
.SYNOPSIS
  Stop the NEXUS server cleanly and ensure zero orphan NEXUS processes remain on the port.

.DESCRIPTION
  First stops the tracked process tree recorded in .nexus\run\backend.pid (verifying command line
  contains 'nexus' so a recycled PID is never killed). If an untracked orphan NEXUS process is still
  listening on -Port, verifies its command line contains 'nexus' and terminates its tree cleanly.
  Unrelated processes on -Port are never touched.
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
}

# Remove stale PID files.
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

# Clean up any verified orphan NEXUS listener still holding $Port.
if (Test-NexusPort -Port $Port) {
  $listeners = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique
  foreach ($ownerPid in @($listeners)) {
    if (-not $ownerPid) { continue }
    $cim = Get-CimInstance -ClassName Win32_Process -Filter "ProcessId = $ownerPid" -ErrorAction SilentlyContinue
    if ($cim -and $cim.CommandLine -and ($cim.CommandLine -match '(?i)(python|uvicorn).*nexus|nexus.*uvicorn')) {
      Write-Host "Stopping orphan NEXUS listener (PID $ownerPid) on port $Port..." -ForegroundColor Cyan
      if (Stop-NexusProcessTree -ProcessId ([int]$ownerPid)) {
        $stoppedAny = $true
      }
    }
  }
}

Start-Sleep -Milliseconds 250
if (Test-NexusPort -Port $Port) {
  $health = Get-NexusHealth -Port $Port
  if ($health) {
    Write-Warning "A NEXUS server is still answering on port $Port."
    exit 1
  }
  Write-Warning "Port $Port is still occupied by a non-NEXUS process (left untouched)."
  exit 0
}
if (-not $stoppedAny) { Write-Host "No NEXUS server running. Port $Port is free." }
else { Write-Host "Port $Port is free." -ForegroundColor Green }
exit 0
