<#
.SYNOPSIS
  Link skills-hive skills into Windows agent harnesses (Copilot, Claude Code, etc.).

.DESCRIPTION
  The Windows counterpart to install.sh. Creates directory JUNCTIONS (mklink /J
  equivalent) from each harness's skills dir into this repo's canonical skills/
  dir, so every harness reads the same files and you edit each skill once.

  Junctions are used (not symlinks) because they match how Copilot already links
  skills and, unlike symlinks, do not require Administrator or Developer Mode.

  Scope: personal folders only; there is no project scope here. A junction is a
  development link, not a release snapshot: the harness reads this checkout, so an edit
  or pull changes what is installed. plugins-hive's install_plan.py reports a linked
  install that way.

.PARAMETER Only
  Install into a single registry harness id; old short labels remain deprecated aliases.

.PARAMETER Force
  Replace an existing file/junction at the target.

.PARAMETER DryRun
  Show what would happen without changing anything.

.EXAMPLE
  .\scripts\install.ps1
.EXAMPLE
  .\scripts\install.ps1 -Only grok-build -DryRun
#>
[CmdletBinding()]
param(
  [string]$Only = "",
  [switch]$Force,
  [switch]$DryRun
)

$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot  = Split-Path -Parent $ScriptDir
$Src       = Join-Path $RepoRoot "skills"

# Keep the Windows installer's existing targets/order; paths and aliases live in
# the shared registry. USERPROFILE is deliberate: Windows junctions use this home.
$HouseRoot = Split-Path -Parent (Split-Path -Parent $RepoRoot)
$Registry = Get-Content (Join-Path $HouseRoot "harnesses.json") -Raw | ConvertFrom-Json
$Harnesses = [ordered]@{}
$Detect = @{}
$Aliases = @{}
foreach ($h in ($Registry.harnesses | Where-Object { $_.surfaces.skills.windows_order } |
                Sort-Object { $_.surfaces.skills.windows_order })) {
  if (-not ($h.surfaces.skills.global -is [string]) -or
      -not $h.surfaces.skills.global.StartsWith('~/')) {
    throw "Harness '$($h.id)' needs a global skills path under ~/ in harnesses.json"
  }
  $Harnesses[$h.id] = Join-Path $env:USERPROFILE ($h.surfaces.skills.global -replace '^~[/\\]', '')
  # A harness whose skills folder is shared (such as ~/.agents/skills) names its own
  # folder to show it is installed; otherwise the skills folder's parent does.
  $Detect[$h.id] = if ($h.surfaces.skills.windows_detect) {
    Join-Path $env:USERPROFILE ($h.surfaces.skills.windows_detect -replace '^~[/\\]', '')
  } else { Split-Path -Parent $Harnesses[$h.id] }
  foreach ($alias in $h.surfaces.skills.windows_aliases) { $Aliases[$alias] = $h.id }
}
# A harness's former id (from before a rename, such as cursor) still works, with a note.
$Former = @{}
foreach ($h in $Registry.harnesses) {
  foreach ($old in $h.former_ids) { $Former[$old] = $h.id }
}
if ($Only -and $Former.ContainsKey($Only)) {
  Write-Warning "Harness '$Only' is now '$($Former[$Only])'."
  $Only = $Former[$Only]
}
if ($Only -and $Aliases.ContainsKey($Only)) {
  $canonical = $Aliases[$Only]
  Write-Warning "Harness '$Only' is deprecated; use '$canonical'."
  $Only = $canonical
}

if (-not (Test-Path $Src)) {
  throw "No skills\ directory found at $Src"
}

if ($Only -and -not $Harnesses.Contains($Only)) {
  throw "Unknown harness: $Only  (known: $($Harnesses.Keys -join ', '))"
}

function Remove-Target($target) {
  # Remove a junction without touching the content it points at.
  $item = Get-Item $target -Force
  if ($item.LinkType) {
    cmd /c rmdir "`"$target`"" | Out-Null
  } else {
    Remove-Item $target -Recurse -Force
  }
}

function Install-Into($label, $hdir) {
  # Skip harnesses that aren't installed, unless the user named one explicitly.
  if (-not $Only -and -not (Test-Path $Detect[$label])) { return }

  Write-Host "-> $label ($hdir)"
  if (-not $DryRun -and -not (Test-Path $hdir)) {
    New-Item -ItemType Directory -Path $hdir -Force | Out-Null
  }

  Get-ChildItem -Path $Src -Directory | ForEach-Object {
    $name   = $_.Name
    $srcDir = $_.FullName
    $target = Join-Path $hdir $name

    $existing = Get-Item $target -Force -ErrorAction SilentlyContinue
    if ($existing) {
      $linkTarget = @($existing.Target) | Select-Object -First 1
      if ($existing.LinkType -and $linkTarget -eq $srcDir) {
        Write-Host "   = $name (already linked)"
        return
      }
      if ($Force) {
        if (-not $DryRun) { Remove-Target $target }
      } else {
        Write-Host "   ! $name exists (skip; use -Force to replace)"
        return
      }
    }

    if ($DryRun) {
      Write-Host "   + $name (would link)"
    } else {
      New-Item -ItemType Junction -Path $target -Value $srcDir | Out-Null
      Write-Host "   + $name"
    }
  }
}

foreach ($label in $Harnesses.Keys) {
  if ($Only -and $Only -ne $label) { continue }
  Install-Into $label $Harnesses[$label]
}

Write-Host "Done."
