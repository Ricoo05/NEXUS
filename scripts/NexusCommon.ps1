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

# Run a Windows PowerShell script that may leave a background process behind (Start-NEXUS.ps1), waiting for
# that script's own process only. Output goes to files, never a pipe a grandchild could inherit and hold open.
# Returns @{ ExitCode; Output }.
function Invoke-NexusLauncher {
  param(
    [Parameter(Mandatory = $true)][string[]]$Arguments,
    [Parameter(Mandatory = $true)][string]$WorkingDirectory,
    [Parameter(Mandatory = $true)][string]$LogDir,
    [int]$TimeoutSeconds = 600
  )
  $ps = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
  $out = Join-Path $LogDir 'launcher.out.log'
  $err = Join-Path $LogDir 'launcher.err.log'
  # Start-Process joins ArgumentList with spaces in PowerShell 5.1: quote anything with spaces ourselves.
  $quoted = @($Arguments | ForEach-Object { if ($_ -match '[\s"]') { '"' + ($_ -replace '"', '\"') + '"' } else { $_ } })
  $proc = Start-Process -FilePath $ps -ArgumentList $quoted -WorkingDirectory $WorkingDirectory -WindowStyle Hidden `
    -RedirectStandardOutput $out -RedirectStandardError $err -PassThru
  $null = $proc.Handle   # cache the handle so ExitCode is available after exit (PowerShell 5.1)
  if (-not $proc.WaitForExit($TimeoutSeconds * 1000)) {
    try { $proc.Kill() } catch { }
    return [pscustomobject]@{ ExitCode = -1; Output = "launcher did not exit within $TimeoutSeconds s" }
  }
  $text = @(
    (Get-Content -LiteralPath $out -Raw -ErrorAction SilentlyContinue),
    (Get-Content -LiteralPath $err -Raw -ErrorAction SilentlyContinue)) | Where-Object { $_ }
  return [pscustomobject]@{ ExitCode = $proc.ExitCode; Output = (($text -join "`n").Trim()) }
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

# Open the UI as an isolated chromeless app window (Edge App Mode), returning @{ Kind; Path; Process; ProfileDir }.
# Uses a dedicated --user-data-dir so closing NEXUS never touches personal browser tabs and we own the app process.
# Per-install API token (same user only). Never put it on a command line or in a URL.
function Get-NexusApiToken {
  try {
    $file = Join-Path $env:USERPROFILE '.nexus\runtime\api_token'
    if (Test-Path -LiteralPath $file) { return (Get-Content -LiteralPath $file -Raw -ErrorAction Stop).Trim() }
  } catch { }
  return ''
}

function Get-NexusApiHeaders {
  $token = Get-NexusApiToken
  if ($token) { return @{ Authorization = "Bearer $token" } }
  return @{}
}

# One-time sign-in link: a 30 second single-use nonce instead of the token. Falls back to the plain URL (the UI then asks for the token).
function Get-NexusLoginUrl {
  param([Parameter(Mandatory = $true)][string]$Url)
  try {
    $headers = Get-NexusApiHeaders
    if ($headers.Count -eq 0) { return $Url }
    $base = $Url.TrimEnd('/')
    $res = Invoke-RestMethod -Method Post -Uri "$base/api/auth/nonce" -Headers $headers -TimeoutSec 3 -ErrorAction Stop
    if ($res.nonce) { return "$base/auth/exchange?nonce=$($res.nonce)" }
  } catch { }
  return $Url
}

function Open-NexusApp {
  param([Parameter(Mandatory = $true)][string]$Url)
  $Url = Get-NexusLoginUrl -Url $Url
  $browser = Find-NexusAppBrowser
  $profileDir = Join-Path $env:LOCALAPPDATA 'NEXUS\edge-app-profile'
  if (-not (Test-Path -LiteralPath $profileDir)) {
    New-Item -ItemType Directory -Path $profileDir -Force | Out-Null
  }
  if ($browser) {
    $args = @(
      "--app=$Url",
      "--user-data-dir=$profileDir",
      '--no-first-run',
      '--no-default-browser-check',
      '--window-size=1600,960'
    )
    $proc = Start-Process -FilePath $browser.Path -ArgumentList $args -PassThru
    return [pscustomobject]@{ Kind = $browser.Kind; Path = $browser.Path; Process = $proc; ProfileDir = $profileDir }
  }
  Start-Process $Url | Out-Null
  return [pscustomobject]@{ Kind = 'default-browser'; Path = ''; Process = $null; ProfileDir = '' }
}

# Wait until the isolated NEXUS app browser window closes (handles broker process handoff on Windows).
function Wait-NexusAppWindow {
  param([Parameter(Mandatory = $true)]$AppInfo)
  if ($AppInfo.Process) {
    try {
      while (-not $AppInfo.Process.HasExited) { Start-Sleep -Milliseconds 350 }
    } catch { }
  }
  if (-not $AppInfo.ProfileDir) { return }
  $needle = [Regex]::Escape($AppInfo.ProfileDir)
  $exeName = if ($AppInfo.Kind -eq 'chrome') { 'chrome.exe' } else { 'msedge.exe' }
  while ($true) {
    $alive = @(Get-CimInstance -ClassName Win32_Process -Filter "Name = '$exeName'" -ErrorAction SilentlyContinue |
      Where-Object { $_.CommandLine -and ($_.CommandLine -match $needle) -and ($_.CommandLine -notmatch '--type=') })
    if ($alive.Count -eq 0) { break }
    Start-Sleep -Milliseconds 400
  }
}

# ---- frontend package manager ------------------------------------------------------------------------------
# frontend\pnpm-lock.yaml (lockfile 9.0, pnpm-workspace `allowBuilds`) is written by pnpm 11.
$script:NexusPnpmSpec = 'pnpm@11'
$script:NexusFrontendTool = $null   # the tool whose `install` succeeded; reused for typecheck/test/build

# First existing file among $Candidates (empty strings and missing env vars are skipped), else $null.
function Find-NexusFirstFile {
  param([string[]]$Candidates = @())
  foreach ($c in $Candidates) {
    if ($c -and (Test-Path -LiteralPath $c -PathType Leaf)) { return (Resolve-Path -LiteralPath $c).Path }
  }
  return $null
}

# A command on PATH (.exe/.cmd only: never a .ps1 shim, which `&` would run in-process), else $null.
function Find-NexusCommand {
  param([Parameter(Mandatory = $true)][string[]]$Names)
  foreach ($n in $Names) {
    $cmd = Get-Command $n -CommandType Application -ErrorAction SilentlyContinue |
      Where-Object { $_.Source -match '(?i)\.(exe|cmd|bat)$' } | Select-Object -First 1
    if ($cmd) { return $cmd.Source }
  }
  return $null
}

# Folders where Windows Node installers, version managers and global npm/pnpm put their shims.
function Get-NexusNodeDirs {
  $dirs = New-Object System.Collections.Generic.List[string]
  $node = Find-NexusCommand -Names @('node.exe')
  if ($node) { $dirs.Add((Split-Path -Parent $node)) }
  foreach ($d in @(
      $env:PNPM_HOME,
      $(if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA 'pnpm' }),
      $(if ($env:APPDATA) { Join-Path $env:APPDATA 'npm' }),
      $(if ($env:ProgramFiles) { Join-Path $env:ProgramFiles 'nodejs' }),
      $(if (${env:ProgramFiles(x86)}) { Join-Path ${env:ProgramFiles(x86)} 'nodejs' }),
      $(if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA 'Programs\nodejs' }),
      $env:NVM_SYMLINK,
      $(if ($env:VOLTA_HOME) { Join-Path $env:VOLTA_HOME 'bin' }),
      $(if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA 'Volta\bin' }),
      $(if ($env:USERPROFILE) { Join-Path $env:USERPROFILE 'scoop\shims' }),
      $(if ($env:ProgramData) { Join-Path $env:ProgramData 'chocolatey\bin' }))) {
    if ($d -and -not $dirs.Contains($d) -and (Test-Path -LiteralPath $d -PathType Container)) { $dirs.Add($d) }
  }
  return $dirs.ToArray()
}

function Find-NexusNodeTool {
  param([Parameter(Mandatory = $true)][string]$Name)   # e.g. 'pnpm' -> pnpm.cmd / pnpm.exe
  $onPath = Find-NexusCommand -Names @("$Name.cmd", "$Name.exe")
  if ($onPath) { return $onPath }
  $candidates = foreach ($d in (Get-NexusNodeDirs)) { Join-Path $d "$Name.cmd"; Join-Path $d "$Name.exe" }
  return (Find-NexusFirstFile -Candidates @($candidates))
}

# Ordered frontend tools to try. Each: @{ Kind = pnpm|corepack|npm-exec|npm; File; Prefix; NodeDir }.
#   pnpm      pnpm.cmd/.exe on PATH or in a common Windows Node/pnpm/npm-global folder
#   corepack  after `corepack enable pnpm` (or `corepack pnpm` when enabling is not permitted)
#   npm-exec  pnpm 11 fetched by npm (`npm exec --package=pnpm@11 -- pnpm`), honouring pnpm-lock.yaml
#   npm       plain npm: install without writing package-lock.json, `npm run <script>`
# Never returns an entry with an empty File.
function Resolve-NexusFrontendTools {
  param([switch]$NoCorepackEnable)
  $tools = New-Object System.Collections.Generic.List[object]
  $node = Find-NexusNodeTool -Name 'node'
  $nodeDir = if ($node) { Split-Path -Parent $node } else { '' }
  $pnpm = Find-NexusNodeTool -Name 'pnpm'
  if (-not $pnpm) {
    $corepack = Find-NexusNodeTool -Name 'corepack'
    if ($corepack) {
      if (-not $NoCorepackEnable) {
        $null = Invoke-NexusNative -File $corepack -Arguments @('enable', 'pnpm') -Environment (Get-NexusNodeEnv -NodeDir $nodeDir)
        $pnpm = Find-NexusNodeTool -Name 'pnpm'
      }
      if (-not $pnpm) { $tools.Add([pscustomobject]@{ Kind = 'corepack'; File = $corepack; Prefix = @('pnpm'); NodeDir = $nodeDir }) }
    }
  }
  if ($pnpm) { $tools.Insert(0, [pscustomobject]@{ Kind = 'pnpm'; File = $pnpm; Prefix = @(); NodeDir = $nodeDir }) }
  $npm = Find-NexusNodeTool -Name 'npm'
  if ($npm) {
    $tools.Add([pscustomobject]@{ Kind = 'npm-exec'; File = $npm; Prefix = @('exec', '--yes', "--package=$script:NexusPnpmSpec", '--', 'pnpm'); NodeDir = $nodeDir })
    $tools.Add([pscustomobject]@{ Kind = 'npm'; File = $npm; Prefix = @(); NodeDir = $nodeDir })
  }
  return @($tools | Where-Object { $_.File })
}

# PATH for a child Node process: node.exe's folder first, so .cmd shims find node even when it is not on PATH.
function Get-NexusNodeEnv {
  param([string]$NodeDir = '')
  if (-not $NodeDir) { return @{} }
  return @{ PATH = "$NodeDir;$env:PATH" }
}

function Invoke-NexusFrontendTool {
  param([Parameter(Mandatory = $true)]$Tool, [Parameter(Mandatory = $true)][string[]]$Arguments, [Parameter(Mandatory = $true)][string]$WorkingDirectory)
  if (-not $Tool.File) { throw "No executable for frontend tool '$($Tool.Kind)'." }
  $a = @($Arguments)
  if ($Tool.Kind -eq 'npm') {
    # pnpm's verbs mapped onto npm: never write package-lock.json; scripts go through `npm run`.
    if ($a[0] -eq 'install') { $a = @('install', '--no-package-lock', '--no-audit', '--no-fund') }
    else { $a = @('run') + $a }
  }
  $childEnv = Get-NexusNodeEnv -NodeDir $Tool.NodeDir
  $childEnv['CI'] = 'true'   # no interactive prompts (e.g. pnpm asking to purge node_modules)
  return (Invoke-NexusNative -File $Tool.File -Arguments (@($Tool.Prefix) + $a) -WorkingDirectory $WorkingDirectory -Environment $childEnv)
}

$script:NexusMissingNodeMessage = "Node.js was not found, so the UI cannot be built. Install Node.js LTS from https://nodejs.org (it includes npm), then double-click NEXUS again."

# `install --frozen-lockfile` with the first tool that succeeds; remembers it for later Invoke-NexusPnpm calls.
# Returns @{ ExitCode; Output; Tool }.
function Install-NexusFrontendDeps {
  param([Parameter(Mandatory = $true)][string]$WorkingDirectory)
  $tools = @(Resolve-NexusFrontendTools)
  if ($tools.Count -eq 0) { throw $script:NexusMissingNodeMessage }
  $log = New-Object System.Collections.Generic.List[string]
  $last = $null
  foreach ($tool in $tools) {
    $log.Add("--- $($tool.Kind): $($tool.File) $(@($tool.Prefix) -join ' ') install")
    $last = Invoke-NexusFrontendTool -Tool $tool -Arguments @('install', '--frozen-lockfile') -WorkingDirectory $WorkingDirectory
    $log.Add($last.Output)
    if ($last.ExitCode -eq 0) {
      $script:NexusFrontendTool = $tool
      return [pscustomobject]@{ ExitCode = 0; Output = ($log -join "`n"); Tool = $tool }
    }
  }
  return [pscustomobject]@{ ExitCode = $last.ExitCode; Output = ($log -join "`n"); Tool = $null }
}

# Run a package.json script (or other pnpm verb) with the tool that installed the deps.
function Invoke-NexusPnpm {
  param([Parameter(Mandatory = $true)][string[]]$Arguments, [Parameter(Mandatory = $true)][string]$WorkingDirectory)
  if ($Arguments[0] -eq 'install') { return (Install-NexusFrontendDeps -WorkingDirectory $WorkingDirectory) }
  $tool = $script:NexusFrontendTool
  if (-not $tool) {
    $tool = @(Resolve-NexusFrontendTools) | Select-Object -First 1
    if (-not $tool) { throw $script:NexusMissingNodeMessage }
  }
  return (Invoke-NexusFrontendTool -Tool $tool -Arguments $Arguments -WorkingDirectory $WorkingDirectory)
}

# Build frontend\dist when it is missing. Logs to .nexus\logs\frontend-build.log.
function Build-NexusFrontend {
  param([Parameter(Mandatory = $true)]$Paths)
  Initialize-NexusDirs -Paths $Paths
  $log = New-Object System.Collections.Generic.List[string]
  $install = Install-NexusFrontendDeps -WorkingDirectory $Paths.Frontend
  $log.Add($install.Output)
  if ($install.ExitCode -ne 0) {
    Set-Content -LiteralPath $Paths.BuildLog -Value ($log -join "`n")
    throw "Installing the frontend dependencies failed (exit $($install.ExitCode)); see $($Paths.BuildLog)"
  }
  $build = Invoke-NexusPnpm -Arguments @('build') -WorkingDirectory $Paths.Frontend
  $log.Add("--- $($install.Tool.Kind) build")
  $log.Add($build.Output)
  Set-Content -LiteralPath $Paths.BuildLog -Value ($log -join "`n")
  if ($build.ExitCode -ne 0 -or -not (Test-Path -LiteralPath (Join-Path $Paths.Dist 'index.html'))) {
    throw "The frontend build failed (exit $($build.ExitCode)); see $($Paths.BuildLog)"
  }
}

function Get-NexusLogTail {
  param([string]$File, [int]$Lines = 12)
  if (-not $File -or -not (Test-Path -LiteralPath $File)) { return '' }
  return ((Get-Content -LiteralPath $File -Tail $Lines -ErrorAction SilentlyContinue) -join "`n")
}
