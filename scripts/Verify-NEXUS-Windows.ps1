<#
.SYNOPSIS
  One-run Windows verification for NEXUS: tests, zero-token provider checks, live project scan, frontend,
  desktop shortcut, launcher smoke test, Rust check - then prints the four-part status report.

.DESCRIPTION
  Run it from the repo root, in PowerShell on your Windows laptop:
      powershell -ExecutionPolicy Bypass -File .\scripts\Verify-NEXUS-Windows.ps1

  Safety:
    * Zero-token only: `auth_setup <provider> --check` reads each isolated login STATUS; it never prints,
      reads or copies tokens and never calls a model. No Codex/Antigravity/Claude model call is made.
    * The project scan only READS your repos (git status runs with GIT_OPTIONAL_LOCKS=0); nothing is modified.
    * `-GrantAntigravityRx` is needed to pass --grant-local-exe-rx for Antigravity (grants the AppContainer
      read+execute on the local agy.exe tools folder). It is off by default.
    * It starts and then stops its own NEXUS server instance; it does not touch a server you already run.

  Claude is not signed in yet? The report says so and prints the one command to run:
      python -m nexus.auth_setup claude --launch
#>
[CmdletBinding()]
param(
  [string]$Python = '',
  [string]$LocalTools = '',
  [switch]$GrantAntigravityRx,
  [switch]$SkipTests,
  [switch]$SkipFrontend,
  [switch]$SkipShortcut,
  [switch]$NoBrowser,
  [int]$Port = 8765,
  [string]$WorkspaceRoot = (Join-Path $env:USERPROFILE 'Documents\Codex')
)

$ErrorActionPreference = 'Stop'
$env:NEXUS_NO_DIALOG = '1'
$RepoRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $RepoRoot 'scripts\NexusCommon.ps1')
$P = Get-NexusPaths -RepoRoot $RepoRoot
Initialize-NexusDirs -Paths $P
if (-not $LocalTools) { $LocalTools = Join-Path $RepoRoot '.nexus\runtime\tools' }

$results = New-Object System.Collections.Specialized.OrderedDictionary
$report = New-Object System.Collections.Generic.List[string]
function Step { param([string]$Title) Write-Host "`n=== $Title ===" -ForegroundColor Cyan }
function Record { param([string]$Key, [string]$Status, [string]$Detail = '')
  $results[$Key] = [pscustomobject]@{ Status = $Status; Detail = $Detail }
  $color = switch ($Status) { 'PASS' { 'Green' } 'FAIL' { 'Red' } default { 'Yellow' } }
  Write-Host ("[{0}] {1} {2}" -f $Status, $Key, $Detail) -ForegroundColor $color
}
# stdout of --check / scan is JSON starting at the first "{"
function ConvertFrom-NexusJsonOutput { param([string]$Text)
  $i = $Text.IndexOf('{')
  if ($i -lt 0) { return $null }
  try { return ($Text.Substring($i) | ConvertFrom-Json) } catch { return $null }
}

# --- 0. environment ----------------------------------------------------------------------------------
Step 'Environment'
$py = Resolve-NexusPython -RepoRoot $RepoRoot -Override $Python
if (-not $py) { Write-Host 'No Python with NEXUS dependencies found. Create .venv or pass -Python <path>.' -ForegroundColor Red; exit 3 }
Write-Host "Repo   : $RepoRoot"
Write-Host "Python : $py"
$git = Invoke-NexusNative -File 'git' -Arguments @('-C', $RepoRoot, 'rev-parse', '--abbrev-ref', 'HEAD')
$head = Invoke-NexusNative -File 'git' -Arguments @('-C', $RepoRoot, 'log', '--oneline', '-1')
$dirty = Invoke-NexusNative -File 'git' -Arguments @('-C', $RepoRoot, 'status', '--porcelain')
Write-Host "Branch : $($git.Output.Trim())   HEAD: $($head.Output.Trim())"
if ($dirty.Output.Trim()) { Write-Host 'Note: the working tree has uncommitted changes.' -ForegroundColor Yellow }
$pyEnv = @{ PYTHONPATH = $RepoRoot; PYTHONUTF8 = '1' }
foreach ($v in @('ANTHROPIC_API_KEY', 'OPENAI_API_KEY', 'GEMINI_API_KEY', 'GOOGLE_API_KEY')) { Remove-Item "Env:$v" -ErrorAction SilentlyContinue }

# --- 1. backend tests -------------------------------------------------------------------------------
$backend = [pscustomobject]@{ Passed = $null; Failed = $null; Skipped = $null; Line = '' }
if ($SkipTests) { Record 'backend tests' 'SKIP' '(-SkipTests)' } else {
  # The suite is plain unittest: use pytest when installed (requirements-dev.txt), else `unittest discover`.
  $hasPytest = (Invoke-NexusNative -File $py -Arguments @('-c', 'import pytest') -WorkingDirectory $RepoRoot).ExitCode -eq 0
  $hasHttpx = (Invoke-NexusNative -File $py -Arguments @('-c', 'import httpx') -WorkingDirectory $RepoRoot).ExitCode -eq 0
  Step ("Backend tests ({0}, native Windows)" -f $(if ($hasPytest) { 'pytest' } else { 'unittest' }))
  if (-not $hasHttpx) {
    Write-Host "httpx is missing (needed by FastAPI's TestClient). Install the test dependencies once:" -ForegroundColor Yellow
    Write-Host "  & '$py' -m pip install -r '$(Join-Path $RepoRoot 'requirements-dev.txt')'" -ForegroundColor White
  }
  try {
    if ($hasPytest) {
      $t = Invoke-NexusNative -File $py -Arguments @('-m', 'pytest', '-q', '-p', 'no:cacheprovider') -WorkingDirectory $RepoRoot -Environment $pyEnv
      $summary = ($t.Output -split "`n" | Where-Object { $_ -match '\b(passed|failed|error)' } | Select-Object -Last 1)
      $backend.Line = "$summary".Trim()
      if ($summary -match '(\d+) passed') { $backend.Passed = [int]$Matches[1] }
      if ($summary -match '(\d+) failed') { $backend.Failed = [int]$Matches[1] } else { $backend.Failed = 0 }
      if ($summary -match '(\d+) skipped') { $backend.Skipped = [int]$Matches[1] } else { $backend.Skipped = 0 }
      $failLines = @($t.Output -split "`n" | Where-Object { $_ -match '^(FAILED|ERROR)' })
    } else {
      $t = Invoke-NexusNative -File $py -Arguments @('-m', 'unittest', 'discover', '-s', 'tests') -WorkingDirectory $RepoRoot -Environment $pyEnv
      $lines = @($t.Output -split "`n")
      $ran = 0; $failures = 0; $errors = 0; $skipped = 0
      $ranLine = $lines | Where-Object { $_ -match '^Ran (\d+) test' } | Select-Object -Last 1
      if ($ranLine -match '^Ran (\d+)') { $ran = [int]$Matches[1] }
      $status = "$($lines | Where-Object { $_ -match '^(OK|FAILED)\b' } | Select-Object -Last 1)".Trim()
      if ($status -match 'failures=(\d+)') { $failures = [int]$Matches[1] }
      if ($status -match 'errors=(\d+)') { $errors = [int]$Matches[1] }
      if ($status -match 'skipped=(\d+)') { $skipped = [int]$Matches[1] }
      $backend.Passed = $ran - $failures - $errors - $skipped
      $backend.Failed = $failures + $errors
      $backend.Skipped = $skipped
      $backend.Line = "$($ranLine.Trim()): $status"
      $failLines = @($lines | Where-Object { $_ -match '^(FAIL|ERROR): ' })
    }
    if ($t.ExitCode -eq 0) { Record 'backend tests' 'PASS' $backend.Line } else {
      if (-not $backend.Line) { $backend.Line = "exit $($t.ExitCode): " + (($t.Output -split "`n" | Where-Object { $_.Trim() } | Select-Object -Last 3) -join ' | ') }
      Record 'backend tests' 'FAIL' $backend.Line
      $failLines | Select-Object -First 15 | ForEach-Object { Write-Host "   $_" }
    }
  } catch { Record 'backend tests' 'FAIL' $_.Exception.Message }
}

# --- 2. zero-token provider checks ---------------------------------------------------------------------
Step 'Zero-token isolated auth checks (no model calls)'
$checks = [ordered]@{}
foreach ($provider in @('claude', 'antigravity', 'codex')) {
  $a = @('-m', 'nexus.auth_setup', $provider, '--check')
  if ($provider -eq 'antigravity') {
    $a = @('-m', 'nexus.auth_setup', $provider, '--local-tools', $LocalTools)
    if ($GrantAntigravityRx) { $a += '--grant-local-exe-rx' }
    $a += '--check'
  }
  try {
    $c = Invoke-NexusNative -File $py -Arguments $a -WorkingDirectory $RepoRoot -Environment $pyEnv
    $j = ConvertFrom-NexusJsonOutput -Text $c.Output
    $checks[$provider] = $j
    if ($j) {
      $detail = "authentication=$($j.authentication) exit_code=$($j.exit_code) credentials_copied=$($j.credentials_copied) paid_api_env_stripped=$($j.paid_api_env_stripped)"
      if ($j.authentication -eq 'signed_in') { Record "check $provider" 'PASS' $detail } else { Record "check $provider" 'WARN' $detail }
    } else {
      Record "check $provider" 'FAIL' ('no JSON from --check: ' + (($c.Output -split "`n" | Select-Object -First 3) -join ' | '))
    }
  } catch { Record "check $provider" 'FAIL' $_.Exception.Message }
}
if ($checks['claude'] -and $checks['claude'].authentication -ne 'signed_in') {
  Write-Host "`nClaude is not signed in inside its isolated profile. Run this ONE command, finish the browser login, then re-run this script:" -ForegroundColor Yellow
  Write-Host "  & '$py' -m nexus.auth_setup claude --launch" -ForegroundColor White
}
if ($checks['antigravity'] -and $checks['antigravity'].authentication -ne 'signed_in' -and -not $GrantAntigravityRx) {
  Write-Host "Antigravity check ran without --grant-local-exe-rx. If it reports the tools folder is unreadable, re-run with -GrantAntigravityRx." -ForegroundColor Yellow
}

# --- 3. live project scan (read-only) ---------------------------------------------------------------------
Step "Project scan: $WorkspaceRoot"
$scanned = @()
try {
  $scanEnv = @{ PYTHONPATH = $RepoRoot; PYTHONUTF8 = '1'; NEXUS_WORKSPACE_ROOTS = "codex=$WorkspaceRoot;local=$RepoRoot" }
  $s = Invoke-NexusNative -File $py -Arguments @('-m', 'nexus.projects', 'scan') -WorkingDirectory $RepoRoot -Environment $scanEnv
  $sj = ConvertFrom-NexusJsonOutput -Text $s.Output
  $l = Invoke-NexusNative -File $py -Arguments @('-m', 'nexus.projects', 'list') -WorkingDirectory $RepoRoot -Environment $scanEnv
  $scanned = @($l.Output -split "`n" | Where-Object { $_.Trim() } | ForEach-Object { ($_ -split '\s+')[0] })
  if ($sj) { Record 'project scan' 'PASS' "$($sj.total_projects) projects, $(@($sj.roots).Count) root(s), $($sj.duration_ms) ms" } else { Record 'project scan' 'FAIL' $s.Output.Substring(0, [Math]::Min(300, $s.Output.Length)) }
} catch { Record 'project scan' 'FAIL' $_.Exception.Message }

# --- 4. frontend -------------------------------------------------------------------------------------------
$fe = [pscustomobject]@{ Passed = $null; Files = $null; Line = '' }
if ($SkipFrontend) { Record 'frontend' 'SKIP' '(-SkipFrontend)' } else {
  Step 'Frontend: install, typecheck, tests, production build'
  try {
    $r = Install-NexusFrontendDeps -WorkingDirectory $P.Frontend
    if ($r.ExitCode -ne 0) {
      Set-Content -LiteralPath $P.BuildLog -Value $r.Output
      $tail = (($r.Output -split "`n" | Where-Object { $_.Trim() } | Select-Object -Last 4) -join ' | ')
      throw "dependency install failed (exit $($r.ExitCode)); full log: $($P.BuildLog) :: $tail"
    }
    $toolName = "$($r.Tool.Kind) ($($r.Tool.File))"
    Write-Host "Frontend tool: $toolName"
    $tc = Invoke-NexusPnpm -Arguments @('typecheck') -WorkingDirectory $P.Frontend
    Record 'frontend typecheck' $(if ($tc.ExitCode -eq 0) { 'PASS' } else { 'FAIL' }) ''
    $ft = Invoke-NexusPnpm -Arguments @('test') -WorkingDirectory $P.Frontend
    $tl = ($ft.Output -split "`n" | Where-Object { $_ -cmatch '^\s*Tests\s+\d+' } | Select-Object -Last 1)
    $fe.Line = "$tl".Trim()
    if ($tl -match 'Tests\s+(?:\d+ failed \| )?(\d+) passed') { $fe.Passed = [int]$Matches[1] }
    Record 'frontend tests' $(if ($ft.ExitCode -eq 0) { 'PASS' } else { 'FAIL' }) $fe.Line
    $fb = Invoke-NexusPnpm -Arguments @('build') -WorkingDirectory $P.Frontend
    $built = ($fb.ExitCode -eq 0 -and (Test-Path -LiteralPath (Join-Path $P.Dist 'index.html')))
    Record 'frontend build' $(if ($built) { 'PASS' } else { 'FAIL' }) $(if ($built) { '' } else { (($fb.Output -split "`n" | Where-Object { $_.Trim() } | Select-Object -Last 4) -join ' | ') })
    $allOk = ($tc.ExitCode -eq 0) -and ($ft.ExitCode -eq 0) -and $built
    Record 'frontend' $(if ($allOk) { 'PASS' } else { 'FAIL' }) "via $toolName"
  } catch { Record 'frontend' 'FAIL' $_.Exception.Message }
}

# --- 5. desktop shortcut ------------------------------------------------------------------------------------
$shortcutPath = ''
if ($SkipShortcut) { Record 'desktop shortcut' 'SKIP' '(-SkipShortcut)' } else {
  Step 'Desktop shortcut'
  try {
    $i = Invoke-NexusNative -File "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -Arguments @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $RepoRoot 'Install-DesktopShortcut.ps1'), '-IncludeStopShortcut') -WorkingDirectory $RepoRoot
    $desktop = (New-Object -ComObject WScript.Shell).SpecialFolders.Item('Desktop')
    $shortcutPath = Join-Path $desktop 'NEXUS.lnk'
    if (($i.ExitCode -eq 0) -and (Test-Path -LiteralPath $shortcutPath)) { Record 'desktop shortcut' 'PASS' $shortcutPath } else { Record 'desktop shortcut' 'FAIL' $i.Output }
  } catch { Record 'desktop shortcut' 'FAIL' $_.Exception.Message }
}

# --- 6. launcher smoke test -----------------------------------------------------------------------------------
Step 'Launcher smoke test (Start -> /health -> /api/projects -> Stop)'
$apiProjects = @()
try {
  if (Test-NexusPort -Port $Port) {
    Record 'launcher' 'SKIP' "port $Port is already in use (a NEXUS server may be running); stop it with .\Stop-NEXUS.ps1 and re-run"
  } else {
    $startArgs = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $RepoRoot 'Start-NEXUS.ps1'), '-Port', "$Port", '-WorkspaceRoot', $WorkspaceRoot, '-Python', $py)
    if ($NoBrowser) { $startArgs += '-NoBrowser' }
    # Not Invoke-NexusNative: Start-NEXUS starts the long-lived server with inherited handles, so a captured
    # stdout pipe would stay open until the server exits and this step would block forever. Redirect the
    # launcher to files instead and wait for the launcher process only (not its descendants).
    $st = Invoke-NexusLauncher -Arguments $startArgs -WorkingDirectory $RepoRoot -LogDir $P.LogDir -TimeoutSeconds 600
    $health = Get-NexusHealth -Port $Port
    if ($st.ExitCode -eq 0 -and $health) {
      Record 'launcher' 'PASS' "Start-NEXUS exit 0, server up on http://127.0.0.1:$Port/"
      Record 'launcher /health' 'PASS' "status=$($health.status) dispatch_ready=$($health.dispatch_ready) version=$($health.version)"
      $null = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/api/projects/rescan" -Method Post -TimeoutSec 60 -Headers (Get-NexusApiHeaders)
      $ix = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/api/projects" -Method Get -TimeoutSec 20 -Headers (Get-NexusApiHeaders)
      $apiProjects = @($ix.projects)
      Record 'GET /api/projects' 'PASS' "$($ix.total) projects indexed"
      $ui = Invoke-WebRequest -Uri "http://127.0.0.1:$Port/" -UseBasicParsing -TimeoutSec 10
      Record 'served UI' $(if ($ui.StatusCode -eq 200 -and $ui.Content -match 'root') { 'PASS' } else { 'FAIL' }) "HTTP $($ui.StatusCode)"
      if (-not $NoBrowser) { Start-Sleep -Seconds 4 }
    } else {
      Record 'launcher' 'FAIL' ("exit $($st.ExitCode): " + $st.Output + "`n" + (Get-NexusLogTail -File $P.ErrLog -Lines 8))
    }
  }
} catch { Record 'launcher' 'FAIL' $_.Exception.Message }
finally {
  try {
    $sp = Invoke-NexusNative -File "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -Arguments @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $RepoRoot 'Stop-NEXUS.ps1'), '-Port', "$Port") -WorkingDirectory $RepoRoot
    if (-not (Test-NexusPort -Port $Port)) { Record 'Stop-NEXUS' 'PASS' "port $Port closed" } else { Record 'Stop-NEXUS' 'WARN' "port $Port still open" }
  } catch { Record 'Stop-NEXUS' 'FAIL' $_.Exception.Message }
}

# --- 7. Rust / Tauri ------------------------------------------------------------------------------------------
Step 'Rust toolchain (for src-tauri)'
$rust = 'not installed'
try {
  $rc = Invoke-NexusNative -File 'rustc' -Arguments @('--version')
  if ($rc.ExitCode -eq 0 -and $rc.Output -match 'rustc (\d+)\.(\d+)\.(\d+)') {
    $rust = $rc.Output.Trim()
    if ([int]$Matches[1] -gt 1 -or [int]$Matches[2] -ge 94) { Record 'rust' 'PASS' "$rust (needs 1.94+)" } else { Record 'rust' 'WARN' "$rust is older than 1.94; run: rustup update stable" }
  }
} catch { Record 'rust' 'WARN' 'rustc not found. src-tauri/ is ready for later: install Rust 1.94+ (https://rustup.rs) and WebView2.' }

# --- report -----------------------------------------------------------------------------------------------------
$bar = '=' * 72
$out = New-Object System.Collections.Generic.List[string]
$out.Add($bar); $out.Add('NEXUS WINDOWS VERIFICATION REPORT'); $out.Add($bar)
$out.Add("Branch/HEAD : $($git.Output.Trim()) / $($head.Output.Trim())")
$out.Add('')
$out.Add('1) TEST PASS COUNTS')
$out.Add("   Backend (pytest)  : passed=$($backend.Passed) failed=$($backend.Failed) skipped=$($backend.Skipped)   [$($backend.Line)]")
$out.Add("   Frontend (vitest) : passed=$($fe.Passed)   [$($fe.Line)]")
$out.Add('')
$out.Add('2) ZERO-TOKEN --check STATUS')
foreach ($provider in @('claude', 'antigravity', 'codex')) {
  $j = $checks[$provider]
  if ($j) { $out.Add(("   {0,-12}: authentication={1} exit_code={2} profile={3} credentials_copied={4} paid_api_env_stripped={5}" -f $provider, $j.authentication, $j.exit_code, $j.profile_name, $j.credentials_copied, $j.paid_api_env_stripped)) }
  else { $out.Add(("   {0,-12}: no result" -f $provider)) }
}
$out.Add('')
$names = @($apiProjects | ForEach-Object { $_.name })
if ($names.Count -eq 0) { $names = @($scanned) }
$out.Add("3) DISCOVERED PROJECTS: $($names.Count)")
foreach ($n in $names) { $out.Add("   - $n") }
$out.Add('')
$out.Add('4) DESKTOP ICON')
if ($shortcutPath -and (Test-Path -LiteralPath $shortcutPath)) { $out.Add("   NEXUS icon installed: $shortcutPath  (double-click to launch)") }
else { $out.Add('   NEXUS icon NOT installed (see the shortcut step above).') }
$out.Add('')
$out.Add("Rust: $rust")
$out.Add('')
$out.Add('STEP RESULTS')
foreach ($k in $results.Keys) { $out.Add(("   [{0}] {1} {2}" -f $results[$k].Status, $k, $results[$k].Detail)) }
$out.Add($bar)
$text = $out -join "`n"
Write-Host "`n$text"
$file = Join-Path $P.LogDir ("verify-{0}.txt" -f (Get-Date -Format 'yyyyMMdd-HHmmss'))
Set-Content -LiteralPath $file -Value $text -Encoding UTF8
Write-Host "`nReport saved: $file  (contains no tokens; paste it back to Claude)" -ForegroundColor Cyan
$failed = @($results.Keys | Where-Object { $results[$_].Status -eq 'FAIL' })
if ($failed.Count -gt 0) { exit 1 } else { exit 0 }
