<#
.SYNOPSIS
    Snapshot the CODE before it is overwritten. Run this before any step that
    copies files onto the live server.

.DESCRIPTION
    set_profile.ps1 -Rollback restores THE FLAGS ONLY - it rewrites the
    [Security] section of server_config.ini and nothing else. It does not put
    server.py back, it does not remove the security\ folder, and it does not
    touch Pulse. This script is the other half of the rollback story.

    Copies, with the date in the folder name:
      C:\ShiftKiosk\server\        (server.py, security\, server_config.ini)
      C:\GSDDashboard\Backend\     (the Pulse binaries + appsettings, optional)

    Read-only toward the live system: it only reads and copies. It starts
    nothing, stops nothing and touches no database.

.EXAMPLE
    .\backup_code.ps1
    .\backup_code.ps1 -Root D:\CodeBackups -IncludePulse:$false
#>
[CmdletBinding()]
param(
    [string] $Root = 'C:\CodeBackups',
    [string] $KioskServer = 'C:\ShiftKiosk\server',
    [string] $PulseBackend = 'C:\GSDDashboard\Backend',
    # A [switch] defaulting to $true cannot be turned off cleanly, so the
    # negative form is the switch. Pulse is included unless you say otherwise.
    [switch] $SkipPulse,
    [string] $Label = ''
)

$ErrorActionPreference = 'Stop'

$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$name  = if ($Label) { "$stamp-$Label" } else { $stamp }
$dest  = Join-Path $Root $name

Write-Host ''
Write-Host '  CODE BACKUP (not a database backup)' -ForegroundColor Cyan
Write-Host "  destination: $dest"
Write-Host ''

New-Item -ItemType Directory -Path $dest -Force | Out-Null

function Copy-Tree($src, $leaf, $exclude) {
    if (-not (Test-Path $src)) {
        Write-Host "  SKIP  $src (not present)" -ForegroundColor DarkGray
        return $false
    }
    $target = Join-Path $dest $leaf
    New-Item -ItemType Directory -Path $target -Force | Out-Null
    # /MIR would delete; we only ever copy. /XJ avoids junction loops.
    $args = @($src, $target, '/E', '/XJ', '/R:1', '/W:1', '/NFL', '/NDL', '/NJH', '/NJS', '/NP')
    foreach ($x in $exclude) { $args += @('/XD', $x) }
    & robocopy @args | Out-Null
    # robocopy: 0-7 is success, 8+ is failure
    if ($LASTEXITCODE -ge 8) { throw "robocopy failed ($LASTEXITCODE) for $src" }
    $n = (Get-ChildItem $target -Recurse -File | Measure-Object).Count
    $mb = [math]::Round(((Get-ChildItem $target -Recurse -File | Measure-Object Length -Sum).Sum / 1MB), 1)
    Write-Host ("  OK    {0,-28} {1} files, {2} MB" -f $leaf, $n, $mb) -ForegroundColor Green
    return $true
}

$didKiosk = Copy-Tree $KioskServer 'ShiftKiosk-server' @('__pycache__')
$didPulse = $false
if (-not $SkipPulse) {
    # obj/ is build scratch and is large; bin/ IS the deployed artifact, keep it.
    $didPulse = Copy-Tree $PulseBackend 'GSDDashboard-Backend' @('obj')
}

# A manifest, so a future you knows exactly what this snapshot was.
$manifest = @()
$manifest += "CODE BACKUP"
$manifest += "==========="
$manifest += "Taken    : $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')"
$manifest += "By       : $env:USERNAME on $env:COMPUTERNAME"
$manifest += "Sources  :"
$manifest += "  $KioskServer  -> ShiftKiosk-server     (copied: $didKiosk)"
if (-not $SkipPulse) { $manifest += "  $PulseBackend -> GSDDashboard-Backend  (copied: $didPulse)" }
$manifest += ""
$manifest += "RESTORE WITH:"
$manifest += "  powershell -ExecutionPolicy Bypass -File tools\restore_code.ps1 -From `"$dest`" -Restart"
$manifest += ""
$manifest += "NOTE: this is CODE only. The database is a separate backup"
$manifest += "      (tools\backup_live_db.sql), and the flags are a third thing"
$manifest += "      (set_profile.ps1 -Rollback)."
if (Test-Path (Join-Path $dest 'ShiftKiosk-server\server_config.ini')) {
    $manifest += ""
    $manifest += "WARNING: this snapshot CONTAINS server_config.ini, which holds the"
    $manifest += "         api_key and the SMTP password. Keep the folder restricted."
}
Set-Content -Path (Join-Path $dest 'MANIFEST.txt') -Value ($manifest -join "`r`n") -Encoding UTF8

# The snapshot contains secrets. Lock it down.
& icacls $dest /inheritance:r /grant:r '*S-1-5-32-544:(OI)(CI)(F)' /grant:r '*S-1-5-18:(OI)(CI)(F)' | Out-Null

Write-Host ''
Write-Host "  Manifest: $dest\MANIFEST.txt" -ForegroundColor Gray
Write-Host '  ACL restricted to Administrators + SYSTEM (it contains server_config.ini).' -ForegroundColor Yellow
Write-Host ''
Write-Host '  Restore with:' -ForegroundColor Cyan
Write-Host "    powershell -ExecutionPolicy Bypass -File tools\restore_code.ps1 -From `"$dest`" -Restart" -ForegroundColor Gray
Write-Host ''
if (-not $didKiosk) { exit 1 }
