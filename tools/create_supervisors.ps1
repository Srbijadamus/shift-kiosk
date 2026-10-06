<#
.SYNOPSIS
    Creates the nine supervisor accounts plus the break-glass account, and
    writes every one-time secret to ONE file with a restricted ACL.

.DESCRIPTION
    The nine people and their KIDs come from the live AppUserRoles table as read
    on 2026-10-02 (9 active rows with real KIDs). Note that
    documentation/auth_rbac.md was stale: it still describes the six TEAM_LEAD
    rows as inactive placeholders with Kid=''.

    Each account gets:
      * a one-time password (must be changed at first sign-in)
      * a TOTP secret + otpauth:// URI (and an ASCII QR when the optional
        `qrcode` package is installed)
      * ten single-use recovery codes

    Idempotent in the sense that it SKIPS an account that already exists rather
    than resetting it - re-running will not invalidate somebody's authenticator.

.EXAMPLE
    # against the test database first - always do this once
    .\create_supervisors.ps1 -Config ..\server\server_config.test.ini

    # production, after the migration
    .\create_supervisors.ps1 -Config C:\ShiftKiosk\server\server_config.ini -Production
#>
[CmdletBinding()]
param(
    [string] $Config = 'C:\ShiftKiosk\server\server_config.ini',
    [switch] $Production,
    [string] $OutFile = 'C:\ShiftKiosk\server\SUPERVISOR_SECRETS.txt',
    [string] $Python = 'C:\Users\S69307\AppData\Local\Programs\Python\Python312-32\python.exe'
)

$ErrorActionPreference = 'Stop'
$toolsDir = $PSScriptRoot
$cli = Join-Path $toolsDir 'admin_cli.py'

if (-not (Test-Path $cli))    { Write-Host "admin_cli.py not found next to this script." -ForegroundColor Red; exit 1 }
if (-not (Test-Path $Python)) { Write-Host "Python not found: $Python" -ForegroundColor Red; exit 1 }
if (-not (Test-Path $Config)) { Write-Host "Config not found: $Config" -ForegroundColor Red; exit 1 }

# KID + role + team_leader scope, from AppUserRoles (2026-10-02).
# team_leader must match the agents.team_leader value exactly - that is the
# column Team-Lead scoping will filter on when it is implemented.
$accounts = @(
    @{ user='n.stojnic';       name='Stojnic Nebojsa';       role='DEV';       kid='S69307'; tl=$null }
    @{ user='s.angelova';      name='Silvija Angelova';      role='RTM';       kid='S60028'; tl=$null }
    @{ user='y.qiang';         name='Yiting Qiang';          role='RTM';       kid='Y6525';  tl=$null }
    @{ user='t.rossberg';      name='Tobias Rossberg';       role='TEAM_LEAD'; kid='T31561'; tl='Tobias Rossberg' }
    @{ user='d.panaitescu';    name='Delia Panaitescu';      role='TEAM_LEAD'; kid='M73784'; tl='Delia Panaitescu' }
    @{ user='o.schleusen';     name='Oliver Schleusen';      role='TEAM_LEAD'; kid='O7164';  tl='Oliver Schleusen' }
    @{ user='k.coric';         name='Karlo Coric';           role='TEAM_LEAD'; kid='K33261'; tl='Karlo Coric' }
    @{ user='i.ciuceanu';      name='Ion Ciuceanu';          role='TEAM_LEAD'; kid='I15078'; tl='Ion Ciuceanu' }
    @{ user='j.brzeszkiewicz'; name='Jaroslaw Brzeszkiewicz'; role='TEAM_LEAD'; kid='J51904'; tl='Jaroslaw Brzeszkiewicz' }
)

$prodFlag = if ($Production) { '--i-mean-production' } else { $null }

Write-Host ''
Write-Host '  Creating supervisor accounts' -ForegroundColor Cyan
Write-Host "  config : $Config"
Write-Host "  output : $OutFile"
Write-Host ''

# What already exists, so a re-run cannot reset somebody's authenticator.
$existing = @()
try {
    $listArgs = @($cli, '--config', $Config) + @($prodFlag | Where-Object { $_ }) + @('account', 'list')
    $existing = (& $Python @listArgs 2>&1) -split "`n" |
                ForEach-Object { ($_ -split '\s+')[0] } |
                Where-Object { $_ -and $_ -ne 'username' -and $_ -ne '[database:' }
} catch { }

$lines = @()
$lines += 'ShiftKiosk SUPERVISOR ACCOUNTS - ONE-TIME SECRETS'
$lines += '================================================='
$lines += "Created : $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')"
$lines += "Database: $Config"
$lines += ''
$lines += 'Hand each person THEIR OWN block, in person or over a channel you trust.'
$lines += 'Everyone must change their password at first sign-in.'
$lines += 'Then DELETE THIS FILE.'
$lines += ''

$created = 0; $skipped = 0; $failed = 0

foreach ($a in $accounts) {
    if ($existing -contains $a.user) {
        Write-Host ("  SKIP   {0,-20} already exists" -f $a.user) -ForegroundColor DarkGray
        $skipped++
        continue
    }
    $argv = @($cli, '--config', $Config) + @($prodFlag | Where-Object { $_ }) +
            @('account', 'create', '--username', $a.user, '--name', $a.name, '--role', $a.role)
    if ($a.kid) { $argv += @('--kid', $a.kid) }
    if ($a.tl)  { $argv += @('--team-leader', $a.tl) }

    $out = & $Python @argv 2>&1
    if ($LASTEXITCODE -ne 0) {
        Write-Host ("  FAIL   {0,-20} {1}" -f $a.user, ($out | Select-Object -Last 1)) -ForegroundColor Red
        $failed++
        continue
    }
    Write-Host ("  OK     {0,-20} {1}" -f $a.user, $a.role) -ForegroundColor Green
    $created++
    $lines += '-------------------------------------------------'
    $lines += "ACCOUNT: $($a.user)   ROLE: $($a.role)   NAME: $($a.name)"
    $lines += '-------------------------------------------------'
    $lines += ($out | Out-String).TrimEnd()
    $lines += ''
}

# Break-glass last, so it is at the bottom of the file where you will see it.
if ($existing -notcontains 'breakglass') {
    $argv = @($cli, '--config', $Config) + @($prodFlag | Where-Object { $_ }) + @('breakglass')
    $out = & $Python @argv 2>&1
    if ($LASTEXITCODE -eq 0) {
        Write-Host '  OK     breakglass           DEV (emergency)' -ForegroundColor Yellow
        $lines += '================================================='
        $lines += 'BREAK-GLASS - see BREAKGLASS.txt for the escape procedure'
        $lines += '================================================='
        $lines += ($out | Out-String).TrimEnd()
    }
} else {
    Write-Host '  SKIP   breakglass           already exists' -ForegroundColor DarkGray
}

$dir = Split-Path $OutFile -Parent
if ($dir -and -not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
Set-Content -Path $OutFile -Value ($lines -join "`r`n") -Encoding UTF8

& icacls $OutFile /inheritance:r /grant:r '*S-1-5-32-544:(F)' /grant:r '*S-1-5-18:(F)' | Out-Null
Write-Host ''
Write-Host "  created=$created  skipped=$skipped  failed=$failed" -ForegroundColor Cyan
Write-Host "  Secrets written to: $OutFile" -ForegroundColor Yellow
Write-Host '  ACL restricted to Administrators + SYSTEM.' -ForegroundColor Yellow
Write-Host ''
Write-Host '  NEXT, IN THIS ORDER:' -ForegroundColor Cyan
Write-Host '    1. Hand out the blocks, then delete the file.'
Write-Host '    2. TEST THE ESCAPE before enforcing anything:'
Write-Host '         set session_auth = off and supervisor_auth = off, restart the task,'
Write-Host '         confirm /dashboard opens with no cookie.'
Write-Host '    3. Only then sign in yourself at http://<server>:8000/login'
Write-Host '    4. Only then move to profile dan3 (the last rung).'
Write-Host ''
if ($failed -gt 0) { exit 1 }
