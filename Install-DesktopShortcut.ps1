<#
.SYNOPSIS
  Put a NEXUS icon on your Desktop that launches the Command Matrix with one double-click.

.DESCRIPTION
  Creates NEXUS.lnk (via WScript.Shell, using the real Desktop folder, OneDrive-redirected or not) that runs
  Start-NEXUS.ps1 with a hidden PowerShell window, and uses the dark-obsidian tri-accent icon
  assets\nexus.ico. If that file is missing it is regenerated with System.Drawing.
  -IncludeStopShortcut also creates "NEXUS Stop.lnk". -Uninstall removes both.
  Nothing outside the Desktop folder and assets\ is touched.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\Install-DesktopShortcut.ps1 -IncludeStopShortcut
#>
[CmdletBinding()]
param(
  [switch]$IncludeStopShortcut,
  [switch]$Uninstall,
  [switch]$RegenerateIcon,
  [string]$Name = 'NEXUS'
)

$ErrorActionPreference = 'Stop'
$RepoRoot = $PSScriptRoot
. (Join-Path $RepoRoot 'scripts\NexusCommon.ps1')
$P = Get-NexusPaths -RepoRoot $RepoRoot

# Draw the icon (obsidian tile, amber/cyan/emerald cores around a hub) into a multi-size, PNG-compressed .ico.
function New-NexusIconFile {
  param([Parameter(Mandatory = $true)][string]$Path)
  Add-Type -AssemblyName System.Drawing
  $sizes = @(16, 24, 32, 48, 64, 128, 256)
  $pngs = @()
  foreach ($size in $sizes) {
    $bmp = New-Object System.Drawing.Bitmap($size, $size, [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
    $g.Clear([System.Drawing.Color]::Transparent)
    $u = $size / 100.0
    $tile = New-Object System.Drawing.Drawing2D.GraphicsPath
    $r = 18 * $u
    $x0 = 3 * $u; $x1 = 97 * $u
    $tile.AddArc($x0, $x0, $r, $r, 180, 90); $tile.AddArc($x1 - $r, $x0, $r, $r, 270, 90)
    $tile.AddArc($x1 - $r, $x1 - $r, $r, $r, 0, 90); $tile.AddArc($x0, $x1 - $r, $r, $r, 90, 90)
    $tile.CloseFigure()
    $g.FillPath((New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(255, 7, 9, 13))), $tile)
    $g.DrawPath((New-Object System.Drawing.Pen([System.Drawing.Color]::FromArgb(255, 36, 46, 62), [Math]::Max(1, 1.4 * $u))), $tile)
    $hub = New-Object System.Drawing.PointF((50 * $u), (67 * $u))
    $cores = @(
      @{ X = 24.5; Y = 60;   Color = [System.Drawing.Color]::FromArgb(255, 224, 138, 94) },
      @{ X = 50;   Y = 29;   Color = [System.Drawing.Color]::FromArgb(255, 56, 189, 248) },
      @{ X = 75.5; Y = 60;   Color = [System.Drawing.Color]::FromArgb(255, 52, 211, 153) }
    )
    foreach ($c in $cores) {
      $pen = New-Object System.Drawing.Pen($c.Color, [Math]::Max(1, 2.4 * $u))
      $g.DrawLine($pen, $hub.X, $hub.Y, ($c.X * $u), ($c.Y * $u))
    }
    foreach ($c in $cores) {
      $cx = $c.X * $u; $cy = $c.Y * $u; $rad = 9.5 * $u
      $g.FillEllipse((New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(255, 7, 9, 13))), $cx - $rad - $u, $cy - $rad - $u, 2 * ($rad + $u), 2 * ($rad + $u))
      $g.FillEllipse((New-Object System.Drawing.SolidBrush($c.Color)), $cx - $rad, $cy - $rad, 2 * $rad, 2 * $rad)
      $g.FillEllipse((New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(255, 255, 255, 255))), $cx - 0.4 * $rad, $cy - 0.4 * $rad, 0.8 * $rad, 0.8 * $rad)
    }
    $hr = 9 * $u
    $g.FillEllipse((New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(255, 226, 232, 240))), $hub.X - $hr, $hub.Y - $hr, 2 * $hr, 2 * $hr)
    $g.FillEllipse((New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(255, 7, 9, 13))), $hub.X - 0.35 * $hr, $hub.Y - 0.35 * $hr, 0.7 * $hr, 0.7 * $hr)
    $g.Dispose()
    $ms = New-Object System.IO.MemoryStream
    $bmp.Save($ms, [System.Drawing.Imaging.ImageFormat]::Png)
    $bmp.Dispose()
    $pngs += , $ms.ToArray()
    $ms.Dispose()
  }
  $dir = Split-Path -Parent $Path
  if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
  $fs = [System.IO.File]::Create($Path)
  $w = New-Object System.IO.BinaryWriter($fs)
  try {
    $w.Write([uint16]0); $w.Write([uint16]1); $w.Write([uint16]$sizes.Count)
    $offset = 6 + 16 * $sizes.Count
    for ($i = 0; $i -lt $sizes.Count; $i++) {
      $dim = $sizes[$i]; if ($dim -ge 256) { $dim = 0 }
      $w.Write([byte]$dim); $w.Write([byte]$dim); $w.Write([byte]0); $w.Write([byte]0)
      $w.Write([uint16]1); $w.Write([uint16]32)
      $w.Write([uint32]$pngs[$i].Length); $w.Write([uint32]$offset)
      $offset += $pngs[$i].Length
    }
    foreach ($png in $pngs) { $w.Write($png) }
  } finally { $w.Dispose(); $fs.Dispose() }
}

$shell = New-Object -ComObject WScript.Shell
$desktop = $shell.SpecialFolders.Item('Desktop')
if (-not $desktop -or -not (Test-Path -LiteralPath $desktop)) { throw 'Could not locate your Desktop folder.' }
$mainLink = Join-Path $desktop "$Name.lnk"
$stopLink = Join-Path $desktop "$Name Stop.lnk"

if ($Uninstall) {
  foreach ($link in @($mainLink, $stopLink)) {
    if (Test-Path -LiteralPath $link) { Remove-Item -LiteralPath $link -Force; Write-Host "Removed $link" }
  }
  exit 0
}

if ($RegenerateIcon -or -not (Test-Path -LiteralPath $P.Icon)) {
  Write-Host 'Generating nexus.ico ...'
  New-NexusIconFile -Path $P.Icon
}

$powershell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
if (-not (Test-Path -LiteralPath $powershell)) { $powershell = 'powershell.exe' }

function New-NexusShortcut {
  param([string]$LinkPath, [string]$Script, [string]$Description)
  $lnk = $shell.CreateShortcut($LinkPath)
  $lnk.TargetPath = $powershell
  $lnk.Arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$Script`""
  $lnk.WorkingDirectory = $RepoRoot
  $lnk.IconLocation = "$($P.Icon),0"
  $lnk.WindowStyle = 7
  $lnk.Description = $Description
  $lnk.Save()
  if (-not (Test-Path -LiteralPath $LinkPath)) { throw "Failed to create $LinkPath" }
  Write-Host "Created $LinkPath" -ForegroundColor Green
}

New-NexusShortcut -LinkPath $mainLink -Script (Join-Path $RepoRoot 'Start-NEXUS.ps1') -Description 'NEXUS // Industrial Command Matrix (Claude + Antigravity + Codex)'
if ($IncludeStopShortcut) {
  New-NexusShortcut -LinkPath $stopLink -Script (Join-Path $RepoRoot 'Stop-NEXUS.ps1') -Description 'Stop the NEXUS server'
} elseif (Test-Path -LiteralPath $stopLink) {
  Remove-Item -LiteralPath $stopLink -Force
  Write-Host "Removed redundant $stopLink (closing the NEXUS window now auto-stops the backend)." -ForegroundColor Yellow
}
Write-Host "Double-click '$Name' on your Desktop to launch."
exit 0
