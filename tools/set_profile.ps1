<#
.SYNOPSIS
    Switch the ShiftKiosk server between the staged security profiles.
    One command per transition. One command to roll back.

.DESCRIPTION
    Replaces ONLY the [Security] section of the target config with the chosen
    profile. Everything else in the file (database, api_key, notifications) is
    left byte-for-byte alone. The previous config is always backed up first, so
    -Rollback is exact rather than "apply the previous profile and hope".

    SCOPE OF -Rollback - READ THIS.
    -Rollback restores THE FLAGS ONLY. It restores server_config.ini from the
    backup this script took. It does NOT put server.py back, it does NOT remove
    the security\ folder, and it does NOT touch Pulse or the database.
    The three rollbacks are separate:
        flags  -> set_profile.ps1 -Rollback
        code   -> toolsestore_code.ps1 -From <snapshot>
        schema -> sql_security_additive_rollback.sql (revert the CODE FIRST)
    Take a code snapshot with toolsackup_code.ps1 BEFORE overwriting any file.

.EXAMPLE
    # look before you leap
    .\set_profile.ps1 -Profile dan1 -WhatIf

    # apply and restart
    .\set_profile.ps1 -Profile dan1 -Restart

    # undo the last change
    .\set_profile.ps1 -Rollback -Restart

.NOTES
    Does NOT touch tunnels, the database, or any kiosk.
    A profile change needs a service restart to take effect: configparser reads
    the file once at process start (server.py). There is deliberately no HTTP
    reload endpoint - a reload reachable over the network is a way to turn
    security off remotely.
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [ValidateSet('dan0', 'dan1', 'dan2', 'dan3')]
    [string] $Profile,

    [switch] $Rollback,

    [string] $Config = 'C:\ShiftKiosk\server\server_config.ini',

    [string] $ProfileDir = (Join-Path (Split-Path $PSScriptRoot -Parent) 'server\profiles'),

    [switch] $Restart,

    [string] $TaskName = 'ShiftKioskServer'
)

$ErrorActionPreference = 'Stop'

function Write-Step($m) { Write-Host "  $m" -ForegroundColor Cyan }
function Write-Ok($m)   { Write-Host "  OK  $m" -ForegroundColor Green }
function Write-Warn($m) { Write-Host "  !   $m" -ForegroundColor Yellow }
function Die($m)        { Write-Host "  FAIL $m" -ForegroundColor Red; exit 1 }

if (-not $Rollback -and -not $Profile) {
    Die "Give -Profile <dan0|dan1|dan2|dan3> or -Rollback."
}
if (-not (Test-Path $Config)) { Die "Config not found: $Config" }

# ---------------------------------------------------------------- rollback
if ($Rollback) {
    Write-Warn 'This restores the FLAGS only. Code: toolsestore_code.ps1. Schema: the rollback SQL.'
    $backups = Get-ChildItem -Path (Split-Path $Config -Parent) `
                             -Filter "$(Split-Path $Config -Leaf).bak-*" |
               Sort-Object LastWriteTime -Descending
    if (-not $backups) { Die "No backup found next to $Config - nothing to roll back to." }
    $latest = $backups[0]
    Write-Step "Restoring $($latest.Name)"
    if ($PSCmdlet.ShouldProcess($Config, "restore from $($latest.Name)")) {
        Copy-Item $latest.FullName $Config -Force
        Write-Ok "Config restored."
    }
}
else {
    # ------------------------------------------------------------- apply
    $profilePath = Join-Path $ProfileDir "$Profile.ini"
    if (-not (Test-Path $profilePath)) { Die "Profile not found: $profilePath" }

    $current = Get-Content $Config -Raw -Encoding UTF8
    $profileText = Get-Content $profilePath -Raw -Encoding UTF8

    # Keep only the [Security] block from the profile file.
    $idx = $profileText.IndexOf('[Security]')
    if ($idx -lt 0) { Die "No [Security] section in $profilePath" }
    $securityBlock = $profileText.Substring($idx).TrimEnd() + "`r`n"

    # Replace the existing [Security] section, or append one if absent.
    if ($current -match '(?ms)^\[Security\].*?(?=^\[|\Z)') {
        $new = [regex]::Replace($current, '(?ms)^\[Security\].*?(?=^\[|\Z)', $securityBlock)
    }
    else {
        Write-Warn "No [Security] section present yet - appending one."
        $new = $current.TrimEnd() + "`r`n`r`n" + $securityBlock
    }

    Write-Step "Profile : $Profile"
    Write-Step "Config  : $Config"
    Write-Host ""
    Write-Host ($securityBlock -split "`r?`n" | Where-Object { $_ -and $_ -notmatch '^\s*;' } |
                ForEach-Object { "      $_" }) -Separator "`n"
    Write-Host ""

    if ($PSCmdlet.ShouldProcess($Config, "apply profile $Profile")) {
        $stamp  = Get-Date -Format 'yyyyMMdd-HHmmss'
        $backup = "$Config.bak-$stamp"
        Copy-Item $Config $backup -Force
        Write-Ok "Backup written: $(Split-Path $backup -Leaf)"
        Set-Content -Path $Config -Value $new -Encoding UTF8 -NoNewline
        Write-Ok "Profile $Profile applied."
    }
}

# ---------------------------------------------------------------- restart
if ($Restart) {
    if ($PSCmdlet.ShouldProcess($TaskName, 'restart scheduled task')) {
        Write-Step "Restarting $TaskName ..."
        & schtasks /End /TN $TaskName 2>&1 | Out-Null
        Start-Sleep -Seconds 2
        & schtasks /Run /TN $TaskName 2>&1 | Out-Null
        Start-Sleep -Seconds 6
        Write-Ok "Restart requested."
        Write-Host ""
        Write-Warn "Now run the verifier before you walk away:"
        Write-Host "      python tools\verify_live.py --base http://localhost:8000 --key <legacy key>" -ForegroundColor Gray
    }
}
else {
    Write-Host ""
    Write-Warn "Not restarted. The change takes effect on the next restart of $TaskName."
    Write-Host "      Re-run with -Restart, or:  schtasks /End /TN $TaskName ; schtasks /Run /TN $TaskName" -ForegroundColor Gray
}
