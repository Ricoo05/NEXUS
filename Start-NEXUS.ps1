<#
.SYNOPSIS
  Start NEXUS silently (loopback backend + clean Codex-style desktop UI) with zero lingering terminal popups.

.DESCRIPTION
  * Resolves the repo root from this script's location.
  * Finds a Python that can import NEXUS (repo .venv, sibling NEXUS-worktrees\*\.venv, NEXUS_PYTHON, PATH).
  * Sets PYTHONPATH and NEXUS_WORKSPACE_ROOTS and strips paid-API env vars.
  * Reuses an already-running NEXUS server on the port instead of spawning a duplicate.
  * Runs backend + built frontend\dist as ONE hidden process; logs go to .nexus\logs\, PID to .nexus\run\.
  * Falls back cleanly to npm.cmd if pnpm is missing when building frontend\dist.
  * Opens Microsoft Edge in App Mode (msedge --app=URL); falls back to Chrome, then default browser.
#>
[CmdletBinding()]
param(
  [int]$Port = 8765,
  [string]$WorkspaceRoot = (Join-Path $env:USERPROFILE 'Documents\Codex'),
  [string]$Python = '',
  [int]$TimeoutSeconds = 45,
  [switch]$NoBrowser,
  [switch]$NoAutoShutdown,
  [switch]$ForceBuild,
  [switch]$Silent
)

$ErrorActionPreference = 'Stop'
$RepoRoot = $PSScriptRoot
. (Join-Path $RepoRoot 'scripts\NexusCommon.ps1')
$P = Get-NexusPaths -RepoRoot $RepoRoot
$Url = "http://127.0.0.1:$Port/"
Initialize-NexusDirs -Paths $P

function Write-NexusLog {
  param([string]$Message, [string]$Color = 'Gray')
  if (-not $Silent) { Write-Host $Message -ForegroundColor $Color }
}

function Build-NexusFrontendWithFallback {
  param([Parameter(Mandatory = $true)]$Paths)
  try {
    Build-NexusFrontend -Paths $Paths
  } catch {
    $npm = Get-Command 'npm.cmd' -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    $viteLocal = Join-Path $Paths.Frontend 'node_modules\.bin\vite.cmd'
    if (Test-Path -LiteralPath $viteLocal) {
      $r = Invoke-NexusNative -File $viteLocal -Arguments @('build') -WorkingDirectory $Paths.Frontend
      Set-Content -LiteralPath $Paths.BuildLog -Value $r.Output
      if ($r.ExitCode -eq 0 -and (Test-Path -LiteralPath (Join-Path $Paths.Dist 'index.html'))) { return }
    }
    if ($npm) {
      $r = Invoke-NexusNative -File $npm.Source -Arguments @('run', 'build') -WorkingDirectory $Paths.Frontend
      Set-Content -LiteralPath $Paths.BuildLog -Value $r.Output
      if ($r.ExitCode -eq 0 -and (Test-Path -LiteralPath (Join-Path $Paths.Dist 'index.html'))) { return }
    }
    throw
  }
}

$mutex = New-Object System.Threading.Mutex($false, 'Local\NEXUS-Launcher')
$hasLock = $false
try {
  try { $hasLock = $mutex.WaitOne(0) } catch [System.Threading.AbandonedMutexException] { $hasLock = $true }
  if (-not $hasLock) {
    $until = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $until) {
      if (Get-NexusHealth -Port $Port) {
        if (-not $NoBrowser) { [void](Open-NexusApp -Url $Url) }
        exit 0
      }
      Start-Sleep -Milliseconds 120
    }
    Show-NexusError -Message "NEXUS did not become healthy on port $Port. See $($P.LogDir)"
    exit 1
  }

  # Reuse healthy running server.
  if (Test-NexusPort -Port $Port) {
    $health = Get-NexusHealth -Port $Port
    if ($health) {
      Write-NexusLog "NEXUS is already running on $Url (v$($health.version))." 'Green'
      if (-not $NoBrowser) { [void](Open-NexusApp -Url $Url) }
      exit 0
    }
    Show-NexusError -Message "Port $Port is in use by another program. Free the port or pass -Port <other>."
    exit 2
  }

  # Clean up any hung tracked process from an earlier run.
  $stale = Get-NexusTrackedProcess -Paths $P
  if ($stale) { [void](Stop-NexusProcessTree -ProcessId $stale.Id) }
  Remove-NexusPidFiles -Paths $P

  $py = Resolve-NexusPython -RepoRoot $RepoRoot -Override $Python
  if (-not $py) {
    Show-NexusError -Message ("No Python with NEXUS dependencies was found.`n`nCreate one:`n  python -m venv .venv`n  .\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt`n`nor set NEXUS_PYTHON.")
    exit 3
  }
  if ($ForceBuild -or -not (Test-Path -LiteralPath (Join-Path $P.Dist 'index.html'))) {
    Write-NexusLog 'Building NEXUS desktop UI...' 'Cyan'
    try { Build-NexusFrontendWithFallback -Paths $P } catch {
      Show-NexusError -Message ("The frontend is not built and could not be built automatically.`n`n$($_.Exception.Message)`n`n" +
        "Run once in the repo:  cd frontend; pnpm install --frozen-lockfile; pnpm build`n" +
        "(no pnpm? use:  npm exec --yes --package=pnpm@11 -- pnpm install --frozen-lockfile, then the same with `"build`")")
      exit 4
    }
  }

  $roots = "local=$RepoRoot"
  if (Test-Path -LiteralPath $WorkspaceRoot) { $roots = "codex=$WorkspaceRoot;$roots" }
  if ($env:NEXUS_WORKSPACE_ROOTS) {
    $roots = $env:NEXUS_WORKSPACE_ROOTS
    if ((Test-Path -LiteralPath $WorkspaceRoot) -and ($roots.IndexOf($WorkspaceRoot, [System.StringComparison]::OrdinalIgnoreCase) -lt 0)) {
      $roots = "$roots;codex=$WorkspaceRoot"
    }
  }
  $paidApiVars = @('ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN', 'OPENAI_API_KEY', 'GEMINI_API_KEY', 'GOOGLE_API_KEY', 'AZURE_OPENAI_API_KEY')
  $gitCmd = 'C:\Program Files\Git\cmd'
  $childPath = $env:PATH
  if ((Test-Path -LiteralPath $gitCmd) -and ($childPath -notmatch [Regex]::Escape($gitCmd))) {
    $childPath = "$gitCmd;$childPath"
  }
  $setVars = @{
    PYTHONPATH            = $(if ($env:PYTHONPATH) { "$RepoRoot;$($env:PYTHONPATH)" } else { $RepoRoot })
    NEXUS_WORKSPACE_ROOTS = $roots
    PATH                  = $childPath
    PYTHONUTF8            = '1'
    PYTHONUNBUFFERED      = '1'
  }
  $saved = @{}
  foreach ($name in (@($setVars.Keys) + $paidApiVars)) { $saved[$name] = [Environment]::GetEnvironmentVariable($name, 'Process') }

  foreach ($log in @($P.OutLog, $P.ErrLog)) {
    if ((Test-Path -LiteralPath $log) -and ((Get-Item -LiteralPath $log).Length -gt 5MB)) {
      Move-Item -LiteralPath $log -Destination "$log.1" -Force -ErrorAction SilentlyContinue
    }
  }

  Write-NexusLog "Starting NEXUS backend + UI on $Url ..." 'Cyan'
  try {
    foreach ($name in $setVars.Keys) { [Environment]::SetEnvironmentVariable($name, $setVars[$name], 'Process') }
    foreach ($name in $paidApiVars) { [Environment]::SetEnvironmentVariable($name, $null, 'Process') }
    $serverArgs = @('-m', 'nexus', '--frontend-dist', "`"$($P.Dist)`"", '--port', "$Port")
    if ($NoAutoShutdown) { $serverArgs += '--no-auto-shutdown' }
    $proc = Start-Process -FilePath $py -ArgumentList $serverArgs -WorkingDirectory $RepoRoot -WindowStyle Hidden `
      -RedirectStandardOutput $P.OutLog -RedirectStandardError $P.ErrLog -PassThru
  } finally {
    foreach ($name in $saved.Keys) { [Environment]::SetEnvironmentVariable($name, $saved[$name], 'Process') }
  }

  Set-Content -LiteralPath $P.PidFile -Value $proc.Id -Encoding ASCII
  $info = [ordered]@{ pid = $proc.Id; port = $Port; url = $Url; python = $py; started = (Get-Date).ToString('o'); workspace_roots = $roots }
  Set-Content -LiteralPath $P.InfoFile -Value ($info | ConvertTo-Json) -Encoding UTF8

  $healthy = $false
  $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
  while ((Get-Date) -lt $deadline) {
    if ($proc.HasExited) { break }
    if ((Test-NexusPort -Port $Port -TimeoutMs 150) -and (Get-NexusHealth -Port $Port -TimeoutSec 2)) { $healthy = $true; break }
    Start-Sleep -Milliseconds 100
  }
  if (-not $healthy) {
    $tail = Get-NexusLogTail -File $P.ErrLog -Lines 12
    if (-not $proc.HasExited) { [void](Stop-NexusProcessTree -ProcessId $proc.Id) }
    Remove-NexusPidFiles -Paths $P
    $reason = if ($proc.HasExited) { "The server exited with code $($proc.ExitCode)." } else { "The server did not answer /health within $TimeoutSeconds s." }
    Show-NexusError -Message "NEXUS failed to start. $reason`n`nLogs: $($P.LogDir)`n`n$tail"
    exit 1
  }

  Write-NexusLog "NEXUS is up: $Url (PID $($proc.Id))" 'Green'
  if (-not $NoBrowser) {
    $appInfo = Open-NexusApp -Url $Url
    # Single-window lifecycle: wait for the isolated NEXUS app window to close, then cleanly tear down the backend.
    if ($appInfo -and $appInfo.ProfileDir -and -not $NoAutoShutdown) {
      Wait-NexusAppWindow -AppInfo $appInfo
      # Brief grace so a Ctrl+R reload or the backend's own closing-beacon watchdog can exit gracefully first.
      $grace = (Get-Date).AddSeconds(2)
      while ((Get-Date) -lt $grace -and -not $proc.HasExited) { Start-Sleep -Milliseconds 150 }
      if (-not $proc.HasExited) { [void](Stop-NexusProcessTree -ProcessId $proc.Id) }
      Remove-NexusPidFiles -Paths $P
    }
  }
  exit 0
} finally {
  if ($hasLock) { [void]$mutex.ReleaseMutex() }
  $mutex.Dispose()
}
