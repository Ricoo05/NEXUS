# Shared helpers for the NEXUS desktop scripts (Start-NEXUS, Stop-NEXUS, Install-DesktopShortcut,
# Verify-NEXUS-Windows). Dot-source it:   . (Join-Path $PSScriptRoot 'scripts\NexusCommon.ps1')
# Compatible with Windows PowerShell 5.1 and PowerShell 7. Never reads, copies or logs credentials.

function Get-NexusPaths {
  param([Parameter(Mandatory = $true)][string]$RepoRoot)
  $nexus  = Join-Path $RepoRoot '.nexus'
  $logs   = Join-Path $nexus 'logs'
  $run    = Join-Path $nexus 'run'
  [pscustomobject]@{
    RepoRoot = $RepoRoot
    Frontend = Join-Path $RepoRoot 'frontend'
    Dist     = Join-Path $RepoRoot 'frontend\dist'
    LogDir   = $logs
    RunDir   = $run
    PidFile  = Join-Path $run 'backend.pid'
    InfoFile = Join-Path $run 'backend.json'
    OutLog   = Join-Path $logs 'backend.out.log'
    ErrLog   = Join-Path $logs 'backend.err.log'
    BuildLog = Join-Path $logs 'frontend-build.log'
    Icon     = Join-Path $RepoRoot 'assets\nexus.ico'
  }
}

function Initialize-NexusDirs {
  param([Parameter(Mandatory = $true)]$Paths)
  foreach ($dir in @($Paths.LogDir, $Paths.RunDir)) {
    if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
  }
}

function Show-NexusError {
  param([Parameter(Mandatory = $true)][string]$Message, [string]$Title = 'NEXUS')
  Write-Host "ERROR: $Message" -ForegroundColor Red
  if ($env:NEXUS_NO_DIALOG) { return }
  try {
    Add-Type -AssemblyName PresentationFramework -ErrorAction Stop
    [void][System.Windows.MessageBox]::Show($Message, $Title, 'OK', 'Error')
  } catch { }
}

# Run a native program without PowerShell turning its stderr into terminating errors.
# Returns @{ ExitCode; Output } (stdout and stderr merged, one string).
function Invoke-NexusNative {
  param(
    [Parameter(Mandatory = $true)][string]$File,
    [string[]]$Arguments = @(),
    [string]$WorkingDirectory = '',
    [hashtable]$Environment = @{}
  )
  $previousPreference = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  $startLocation = Get-Location
  $saved = @{}
  try {
    foreach ($name in $Environment.Keys) {
      $saved[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
      [Environment]::SetEnvironmentVariable($name, [string]$Environment[$name], 'Process')
    }
    if ($WorkingDirectory) { Set-Location -LiteralPath $WorkingDirectory }
    $lines = & $File @Arguments 2>&1 | ForEach-Object { "$_" }
    $code = $LASTEXITCODE
  } finally {
    Set-Location -LiteralPath $startLocation
    foreach ($name in $saved.Keys) { [Environment]::SetEnvironmentVariable($name, $saved[$name], 'Process') }
    $ErrorActionPreference = $previousPreference
  }
  [pscustomobject]@{ ExitCode = $code; Output = (@($lines) -join "`n") }
}

function Test-NexusPython {
  param([string]$Python, [string]$RepoRoot)
  try {
    $r = Invoke-NexusNative -File $Python -Arguments @('-c', 'import fastapi, uvicorn, nexus') -WorkingDirectory $RepoRoot -Environment @{ PYTHONPATH = $RepoRoot }
    return ($r.ExitCode -eq 0)
  } catch { return $false }
}

# Find a Python that can import NEXUS' dependencies. Order: -Python, $env:NEXUS_PYTHON, <repo>\.venv,
# the sibling NEXUS-worktrees\*\.venv environments (codex-backend first), then python on PATH.
function Resolve-NexusPython {
  param([Parameter(Mandatory = $true)][string]$RepoRoot, [string]$Override = '')
  $candidates = New-Object System.Collections.Generic.List[string]
  if ($Override) { $candidates.Add($Override) }
  if ($env:NEXUS_PYTHON) { $candidates.Add($env:NEXUS_PYTHON) }
  $candidates.Add((Join-Path $RepoRoot '.venv\Scripts\python.exe'))
  $parent = Split-Path -Parent $RepoRoot
  $candidates.Add((Join-Path $parent 'NEXUS-worktrees\codex-backend\.venv\Scripts\python.exe'))
  $worktrees = Join-Path $parent 'NEXUS-worktrees'
  if (Test-Path -LiteralPath $worktrees) {
    foreach ($dir in @(Get-ChildItem -LiteralPath $worktrees -Directory -ErrorAction SilentlyContinue)) {
      $candidates.Add((Join-Path $dir.FullName '.venv\Scripts\python.exe'))
    }
  }
  foreach ($name in @('python.exe', 'python3.exe')) {
    $cmd = Get-Command $name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($cmd) { $candidates.Add($cmd.Source) }
  }
  foreach ($candidate in $candidates) {
    if (-not $candidate) { continue }
    if (-not (Test-Path -LiteralPath $candidate -PathType Leaf)) { continue }
    if (Test-NexusPython -Python $candidate -RepoRoot $RepoRoot) { return (Resolve-Path -LiteralPath $candidate).Path }
  }
  return $null
}

function Test-NexusPort {
  param([Parameter(Mandatory = $true)][int]$Port, [int]$TimeoutMs = 400)
  $client = New-Object System.Net.Sockets.TcpClient
  try {
    $pending = $client.BeginConnect('127.0.0.1', $Port, $null, $null)
    if (-not $pending.AsyncWaitHandle.WaitOne($TimeoutMs, $false)) { return $false }
    $client.EndConnect($pending)
    return $client.Connected
  } catch { return $false } finally { $client.Close() }
}

# The /health payload when a NEXUS server answers on the port, else $null.
function Get-NexusHealth {
  param([Parameter(Mandatory = $true)][int]$Port, [int]$TimeoutSec = 3)
  try {
    $r = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/health" -Method Get -TimeoutSec $TimeoutSec
    if ($r -and $r.service -eq 'nexus') { return $r }
  } catch { }
  return $null
}

function Get-NexusTrackedProcess {
  param([Parameter(Mandatory = $true)]$Paths)
  if (-not (Test-Path -LiteralPath $Paths.PidFile)) { return $null }
  $raw = Get-Content -LiteralPath $Paths.PidFile -ErrorAction SilentlyContinue | Select-Object -First 1
  $id = 0
  if (-not [int]::TryParse(("$raw").Trim(), [ref]$id)) { return $null }
  $proc = Get-Process -Id $id -ErrorAction SilentlyContinue
  if (-not $proc) { return $null }
  # Guard against PID reuse: only treat it as ours when its command line is a NEXUS server.
  $cim = Get-CimInstance -ClassName Win32_Process -Filter "ProcessId = $id" -ErrorAction SilentlyContinue
  if ($cim -and $cim.CommandLine -and ($cim.CommandLine -notmatch '(?i)nexus')) { return $null }
  return $proc
}

function Stop-NexusProcessTree {
  param([Parameter(Mandatory = $true)][int]$ProcessId)
  # taskkill /T also ends the real interpreter behind a venv launcher.
  $null = Invoke-NexusNative -File "$env:SystemRoot\System32\taskkill.exe" -Arguments @('/PID', "$ProcessId", '/T', '/F')
  $deadline = (Get-Date).AddSeconds(8)
  while ((Get-Date) -lt $deadline) {
    if (-not (Get-Process -Id $ProcessId -ErrorAction SilentlyContinue)) { return $true }
    Start-Sleep -Milliseconds 200
  }
  try { Stop-Process -Id $ProcessId -Force -ErrorAction Stop } catch { }
  return (-not (Get-Process -Id $ProcessId -ErrorAction SilentlyContinue))
}

function Remove-NexusPidFiles {
  param([Parameter(Mandatory = $true)]$Paths)
  foreach ($file in @($Paths.PidFile, $Paths.InfoFile)) {
    if (Test-Path -LiteralPath $file) { Remove-Item -LiteralPath $file -Force -ErrorAction SilentlyContinue }
  }
}

# Microsoft Edge first (App Mode), then Chrome. Returns @{ Kind; Path } or $null.
function Find-NexusAppBrowser {
  $registryKeys = @{
    edge   = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe'
    chrome = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe'
  }
  $known = @{
    edge   = @("${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe", "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe", "$env:LOCALAPPDATA\Microsoft\Edge\Application\msedge.exe")
    chrome = @("$env:ProgramFiles\Google\Chrome\Application\chrome.exe", "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe", "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe")
  }
  foreach ($kind in @('edge', 'chrome')) {
    $paths = New-Object System.Collections.Generic.List[string]
    try {
      $item = Get-ItemProperty -Path $registryKeys[$kind] -ErrorAction Stop
      if ($item.'(default)') { $paths.Add([string]$item.'(default)') }
    } catch { }
    foreach ($p in $known[$kind]) { $paths.Add($p) }
    foreach ($p in $paths) {
      if ($p -and (Test-Path -LiteralPath $p -PathType Leaf)) { return [pscustomobject]@{ Kind = $kind; Path = $p } }
    }
  }
  return $null
}

# Open the UI as a chromeless app window (Edge App Mode), falling back to Chrome and then the default browser.
function Open-NexusApp {
  param([Parameter(Mandatory = $true)][string]$Url)
  $browser = Find-NexusAppBrowser
  if ($browser) {
    Start-Process -FilePath $browser.Path -ArgumentList @("--app=$Url", '--window-size=1600,960') | Out-Null
    return $browser.Kind
  }
  Start-Process $Url | Out-Null
  return 'default-browser'
}

# pnpm resolution: pnpm.cmd/.exe on PATH, else `corepack pnpm`. Returns an array: executable, then fixed args.
function Resolve-NexusPnpm {
  foreach ($name in @('pnpm.cmd', 'pnpm.exe')) {
    $cmd = Get-Command $name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($cmd) { return @($cmd.Source) }
  }
  $corepack = Get-Command 'corepack.cmd' -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($corepack) { return @($corepack.Source, 'pnpm') }
  return $null
}

function Invoke-NexusPnpm {
  param([Parameter(Mandatory = $true)][string[]]$Arguments, [Parameter(Mandatory = $true)][string]$WorkingDirectory)
  $cmd = @(Resolve-NexusPnpm)
  if ($cmd.Count -eq 0) { throw 'pnpm was not found. Install it once with: npm install -g pnpm   (or: corepack enable)' }
  $exe = $cmd[0]
  $fixed = @()
  if ($cmd.Count -gt 1) { $fixed = $cmd[1..($cmd.Count - 1)] }
  return (Invoke-NexusNative -File $exe -Arguments ($fixed + $Arguments) -WorkingDirectory $WorkingDirectory)
}

# Build frontend\dist when it is missing. Logs to .nexus\logs\frontend-build.log.
function Build-NexusFrontend {
  param([Parameter(Mandatory = $true)]$Paths)
  Initialize-NexusDirs -Paths $Paths
  $log = New-Object System.Collections.Generic.List[string]
  $install = Invoke-NexusPnpm -Arguments @('install', '--frozen-lockfile') -WorkingDirectory $Paths.Frontend
  $log.Add($install.Output)
  if ($install.ExitCode -ne 0) {
    Set-Content -LiteralPath $Paths.BuildLog -Value ($log -join "`n")
    throw "pnpm install failed (exit $($install.ExitCode)); see $($Paths.BuildLog)"
  }
  $build = Invoke-NexusPnpm -Arguments @('build') -WorkingDirectory $Paths.Frontend
  $log.Add($build.Output)
  Set-Content -LiteralPath $Paths.BuildLog -Value ($log -join "`n")
  if ($build.ExitCode -ne 0 -or -not (Test-Path -LiteralPath (Join-Path $Paths.Dist 'index.html'))) {
    throw "pnpm build failed (exit $($build.ExitCode)); see $($Paths.BuildLog)"
  }
}

function Get-NexusLogTail {
  param([string]$File, [int]$Lines = 12)
  if (-not $File -or -not (Test-Path -LiteralPath $File)) { return '' }
  return ((Get-Content -LiteralPath $File -Tail $Lines -ErrorAction SilentlyContinue) -join "`n")
}
