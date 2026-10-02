<#
.SYNOPSIS
    Put the code back from a backup_code.ps1 snapshot, and restart the server.

.DESCRIPTION
    This is the rollback that set_profile.ps1 -Rollback is NOT. The two are
    different things and you may need either, or both, in this order:

      1. restore_code.ps1   - server.py, security\, server_config.ini, Pulse
      2. set_profile.ps1    - the [Security] flags only
      3. 001_..._rollback.sql - the database schema (revert the CODE FIRST)

    By default it restores ONLY the ShiftKiosk server. Pass -IncludePulse to
    restore the Pulse backend too.

    server_config.ini is NOT overwritten unless you pass -RestoreConfig, because
    the live file may have a newer api_key or notification settings than the
    snapshot. The flags inside it are set_profile's job.

.EXAMPLE
    .\restore_code.ps1 -From C:\CodeBackups\20261003-071500 -Restart
    .\restore_code.ps1 -From C:\CodeBackups\20261003-071500 -RestoreConfig -Restart -WhatIf
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [Parameter(Mandatory = $true)]
    [string] $From,

    [string] $KioskServer = 'C:\ShiftKiosk\server',
    [string] $PulseBackend = 'C:\GSDDashboard\Backend',
    [switch] $IncludePulse,
    [switch] $RestoreConfig,
    [switch] $Restart,
    [string] $TaskName = 'ShiftKioskServer'
)

$ErrorActionPreference = 'Stop'

function Die($m) { Write-Host "  FAIL $m" -ForegroundColor Red; exit 1 }

if (-not (Test-Path $From)) { Die "Snapshot not found: $From" }
$srcKiosk = Join-Path $From 'ShiftKiosk-server'
if (-not (Test-Path $srcKiosk)) { Die "Not a code snapshot (no ShiftKiosk-server folder): $From" }

Write-Host ''
Write-Host '  CODE RESTORE' -ForegroundColor Cyan
if (Test-Path (Join-Path $From 'MANIFEST.txt')) {
    Get-Content (Join-Path $From 'MANIFEST.txt') | Select-Object -First 6 |
        ForEach-Object { Write-Host "    $_" -ForegroundColor DarkGray }
}
Write-Host ''

# Snapshot what we are about to overwrite, so a wrong restore is also reversible.
$safety = Join-Path (Split-Path $From -Parent) ("pre-restore-" + (Get-Date -Format 'yyyyMMdd-HHmmss'))
if ($PSCmdlet.ShouldProcess($safety, 'snapshot the CURRENT code before overwriting it')) {
    New-Item -ItemType Directory -Path $safety -Force | Out-Null
    & robocopy $KioskServer (Join-Path $safety 'ShiftKiosk-server') /E /XJ /XD __pycache__ /R:1 /W:1 /NFL /NDL /NJH /NJS /NP | Out-Null
    Write-Host "  OK    current code snapshotted to $safety" -ForegroundColor Green
}

# Stop the service before swapping files, or a running process keeps handles.
if ($Restart -and $PSCmdlet.ShouldProcess($TaskName, 'stop before swapping files')) {
    Write-Host "  ..    stopping $TaskName" -ForegroundColor Gray
    & schtasks /End /TN $TaskName 2>&1 | Out-Null
    Start-Sleep -Seconds 3
}

if ($PSCmdlet.ShouldProcess($KioskServer, "restore from $srcKiosk")) {
    $xf = @()
    if (-not $RestoreConfig) { $xf = @('/XF', 'server_config.ini') }
    $args = @($srcKiosk, $KioskServer, '/E', '/XJ', '/R:1', '/W:1', '/NFL', '/NDL', '/NJH', '/NJS', '/NP') + $xf
    & robocopy @args | Out-Null
    if ($LASTEXITCODE -ge 8) { Die "robocopy failed ($LASTEXITCODE)" }
    Write-Host "  OK    ShiftKiosk server restored" -ForegroundColor Green
    if (-not $RestoreConfig) {
        Write-Host "        server_config.ini LEFT AS IS (pass -RestoreConfig to overwrite it)" -ForegroundColor Yellow
    }
}

if ($IncludePulse) {
    $srcPulse = Join-Path $From 'GSDDashboard-Backend'
    if (-not (Test-Path $srcPulse)) {
        Write-Host '  SKIP  no GSDDashboard-Backend in this snapshot' -ForegroundColor DarkGray
    }
    elseif ($PSCmdlet.ShouldProcess($PulseBackend, "restore from $srcPulse")) {
        & robocopy $srcPulse $PulseBackend /E /XJ /R:1 /W:1 /NFL /NDL /NJH /NJS /NP | Out-Null
        if ($LASTEXITCODE -ge 8) { Die "robocopy failed for Pulse ($LASTEXITCODE)" }
        Write-Host '  OK    Pulse backend restored' -ForegroundColor Green
        Write-Host '        Restart the Pulse service/task yourself - this script does not.' -ForegroundColor Yellow
    }
}

if ($Restart -and $PSCmdlet.ShouldProcess($TaskName, 'start')) {
    & schtasks /Run /TN $TaskName 2>&1 | Out-Null
    Start-Sleep -Seconds 6
    Write-Host "  OK    $TaskName restarted" -ForegroundColor Green
}

Write-Host ''
Write-Host '  NOW VERIFY, before you walk away:' -ForegroundColor Cyan
Write-Host '    python tools\verify_live.py --base http://localhost:8000 --key "<KEY>" --username <USR>' -ForegroundColor Gray
Write-Host ''
Write-Host '  Remember the three rollbacks are separate:' -ForegroundColor Cyan
Write-Host '    code   -> this script' -ForegroundColor Gray
Write-Host '    flags  -> set_profile.ps1 -Rollback' -ForegroundColor Gray
Write-Host '    schema -> 001_security_additive_rollback.sql (revert the CODE FIRST)' -ForegroundColor Gray
Write-Host ''
