<#
.SYNOPSIS
  Start NEXUS (loopback backend + the built Command Matrix UI) silently and open it as an app window.

.DESCRIPTION
  * Resolves the repo root from this script's location.
  * Finds a Python that can import NEXUS (repo .venv, sibling NEXUS-worktrees\*\.venv, NEXUS_PYTHON, PATH).
  * Sets PYTHONPATH and NEXUS_WORKSPACE_ROOTS (your Codex workspace + this repo) and strips paid-API env vars.
  * Never spawns a second server: if a NEXUS server already answers on the port it is reused.
  * Backend + frontend run as ONE hidden process (the backend serves frontend\dist); logs go to .nexus\logs\,
    the PID to .nexus\run\.
  * Polls /health with a timeout and shows an error dialog (plus the log tail) if it never comes up.
  * Opens Microsoft Edge in App Mode (msedge --app=URL); falls back to Chrome, then the default browser.

  Dispatch stays fail-closed until the isolation boundary is verified; this launcher changes none of that.

.EXAMPLE
  .\Start-NEXUS.ps1
.EXAMPLE
  .\Start-NEXUS.ps1 -NoBrowser -Port 8765
#>
[CmdletBinding()]
param(
  [int]$Port = 8765,
  [string]$WorkspaceRoot = (Join-Path $env:USERPROFILE 'Documents\Codex'),
  [string]$Python = '',
  [int]$TimeoutSeconds = 45,
  [switch]$NoBrowser,
  [switch]$ForceBuild
)

$ErrorActionPreference = 'Stop'
$RepoRoot = $PSScriptRoot
. (Join-Path $RepoRoot 'scripts\NexusCommon.ps1')
$P = Get-NexusPaths -RepoRoot $RepoRoot
$Url = "http://127.0.0.1:$Port/"
Initialize-NexusDirs -Paths $P

# One launcher at a time (double-clicking the shortcut twice must not start two servers).
$mutex = New-Object System.Threading.Mutex($false, 'Local\NEXUS-Launcher')
$hasLock = $false
try {
  try { $hasLock = $mutex.WaitOne(0) } catch [System.Threading.AbandonedMutexException] { $hasLock = $true }
  if (-not $hasLock) {
    Write-Host 'Another NEXUS launcher is starting the server; waiting for it...'
    $until = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $until) {
      if (Get-NexusHealth -Port $Port) {
        if (-not $NoBrowser) { [void](Open-NexusApp -Url $Url) }
        exit 0
      }
      Start-Sleep -Milliseconds 400
    }
    Show-NexusError -Message "NEXUS did not become healthy on port $Port. See $($P.LogDir)"
    exit 1
  }

  # --- already running? reuse it ------------------------------------------------------------------
  if (Test-NexusPort -Port $Port) {
    $health = Get-NexusHealth -Port $Port
    if ($health) {
      Write-Host "NEXUS is already running on $Url (v$($health.version)); not starting a second server." -ForegroundColor Green
      if (-not $NoBrowser) { [void](Open-NexusApp -Url $Url) }
      exit 0
    }
    Show-NexusError -Message "Port $Port is in use by another program, so NEXUS cannot start. Free the port or run: .\Start-NEXUS.ps1 -Port <other>"
    exit 2
  }

  # A tracked process that is alive but not listening is a hung start: end it, drop stale files.
  $stale = Get-NexusTrackedProcess -Paths $P
  if ($stale) { [void](Stop-NexusProcessTree -ProcessId $stale.Id) }
  Remove-NexusPidFiles -Paths $P

  # --- python + frontend ---------------------------------------------------------------------------
  $py = Resolve-NexusPython -RepoRoot $RepoRoot -Override $Python
  if (-not $py) {
    Show-NexusError -Message ("No Python with NEXUS' dependencies was found.`n`nCreate one:`n  python -m venv .venv`n  .\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt`n`nor set NEXUS_PYTHON to an existing interpreter.")
    exit 3
  }
  if ($ForceBuild -or -not (Test-Path -LiteralPath (Join-Path $P.Dist 'index.html'))) {
    Write-Host 'Building the Command Matrix UI (first run only)...' -ForegroundColor Cyan
    try { Build-NexusFrontend -Paths $P } catch {
      Show-NexusError -Message ("The frontend is not built and could not be built automatically.`n`n$($_.Exception.Message)`n`n" +
        "Run once in the repo:  cd frontend; pnpm install --frozen-lockfile; pnpm build`n" +
        "(no pnpm? use:  npm exec --yes --package=pnpm@11 -- pnpm install --frozen-lockfile, then the same with `"build`")")
      exit 4
    }
  }

  # --- environment for the child process only (restored afterwards) ---------------------------------
  $roots = "local=$RepoRoot"
  if (Test-Path -LiteralPath $WorkspaceRoot) { $roots = "codex=$WorkspaceRoot;$roots" }
  if ($env:NEXUS_WORKSPACE_ROOTS) {
    $roots = $env:NEXUS_WORKSPACE_ROOTS
    if ((Test-Path -LiteralPath $WorkspaceRoot) -and ($roots.IndexOf($WorkspaceRoot, [System.StringComparison]::OrdinalIgnoreCase) -lt 0)) {
      $roots = "$roots;codex=$WorkspaceRoot"
    }
  }
  $paidApiVars = @('ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN', 'OPENAI_API_KEY', 'GEMINI_API_KEY', 'GOOGLE_API_KEY', 'AZURE_OPENAI_API_KEY')
  $setVars = @{
    PYTHONPATH            = $(if ($env:PYTHONPATH) { "$RepoRoot;$($env:PYTHONPATH)" } else { $RepoRoot })
    NEXUS_WORKSPACE_ROOTS = $roots
    PYTHONUTF8            = '1'
    PYTHONUNBUFFERED      = '1'
  }
  $saved = @{}
  foreach ($name in (@($setVars.Keys) + $paidApiVars)) { $saved[$name] = [Environment]::GetEnvironmentVariable($name, 'Process') }

  # rotate oversized logs so they cannot grow without bound
  foreach ($log in @($P.OutLog, $P.ErrLog)) {
    if ((Test-Path -LiteralPath $log) -and ((Get-Item -LiteralPath $log).Length -gt 5MB)) {
      Move-Item -LiteralPath $log -Destination "$log.1" -Force -ErrorAction SilentlyContinue
    }
  }

  Write-Host "Starting NEXUS backend + UI on $Url ..." -ForegroundColor Cyan
  try {
    foreach ($name in $setVars.Keys) { [Environment]::SetEnvironmentVariable($name, $setVars[$name], 'Process') }
    foreach ($name in $paidApiVars) { [Environment]::SetEnvironmentVariable($name, $null, 'Process') }
    $serverArgs = @('-m', 'nexus', '--frontend-dist', "`"$($P.Dist)`"", '--port', "$Port")
    $proc = Start-Process -FilePath $py -ArgumentList $serverArgs -WorkingDirectory $RepoRoot -WindowStyle Hidden `
      -RedirectStandardOutput $P.OutLog -RedirectStandardError $P.ErrLog -PassThru
  } finally {
    foreach ($name in $saved.Keys) { [Environment]::SetEnvironmentVariable($name, $saved[$name], 'Process') }
  }

  Set-Content -LiteralPath $P.PidFile -Value $proc.Id -Encoding ASCII
  $info = [ordered]@{ pid = $proc.Id; port = $Port; url = $Url; python = $py; started = (Get-Date).ToString('o'); workspace_roots = $roots }
  Set-Content -LiteralPath $P.InfoFile -Value ($info | ConvertTo-Json) -Encoding UTF8

  # --- wait for /health -------------------------------------------------------------------------------
  $healthy = $false
  $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
  while ((Get-Date) -lt $deadline) {
    if ($proc.HasExited) { break }
    if ((Test-NexusPort -Port $Port) -and (Get-NexusHealth -Port $Port)) { $healthy = $true; break }
    Start-Sleep -Milliseconds 400
  }
  if (-not $healthy) {
    $tail = Get-NexusLogTail -File $P.ErrLog -Lines 12
    if (-not $proc.HasExited) { [void](Stop-NexusProcessTree -ProcessId $proc.Id) }
    Remove-NexusPidFiles -Paths $P
    $reason = if ($proc.HasExited) { "The server exited with code $($proc.ExitCode)." } else { "The server did not answer /health within $TimeoutSeconds s." }
    Show-NexusError -Message "NEXUS failed to start. $reason`n`nLogs: $($P.LogDir)`n`n$tail"
    exit 1
  }

  Write-Host "NEXUS is up: $Url   (PID $($proc.Id), logs: $($P.LogDir))" -ForegroundColor Green
  if (-not $NoBrowser) {
    $kind = Open-NexusApp -Url $Url
    Write-Host "Opened in: $kind"
  }
  exit 0
} finally {
  if ($hasLock) { [void]$mutex.ReleaseMutex() }
  $mutex.Dispose()
}
