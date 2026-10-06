<#
.SYNOPSIS
    Novi agent: rucni unos -> jedan novi red u agents (ShiftKioskDB).
.DESCRIPTION
    Pokrece se dvoklikom na NOVI_AGENT.bat (precica "Novi agent" na Desktop-u).
    Tacno JEDAN Windows username po pokretanju. Samo administrator. Svi podaci
    se unose rucno ovde - server NIKAD sam ne pravi agente iz kiosk zahteva
    (nepoznat windows_username na kiosku i dalje dobija "nicht im System
    registriert", kao i pre ovog alata). Ne izmisljaj podatke: polje koje ne
    znas ostavi prazno (Enter) - bice NULL/'' u bazi, nikad pogodjena vrednost.
    Pre upisa radi se svez backup cele ShiftKioskDB baze.
    -TestDatabase: samo za testiranje (ShiftKioskTest preko SHIFTKIOSK_* promenljivih),
    bez backup-a.
#>
[CmdletBinding()]
param(
    [switch] $NoPause,
    [switch] $TestDatabase
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$LiveConfig = 'C:\ShiftKiosk\server\server_config.ini'
$BackupScript = 'C:\GSDDashboard_secure\Tools\Backup-LiveData.ps1'
$BackupRoot = 'C:\ProgramData\PulseDataProtection'
$AdminCli = Join-Path $PSScriptRoot 'admin_cli.py'
$Python = $env:SHIFTKIOSK_PACKAGE_PYTHON
if (-not $Python) { $Python = 'C:\Users\S69307\AppData\Local\Programs\Python\Python312-32\python.exe' }

function Stop-WithMessage([string] $Message) {
    throw [System.OperationCanceledException]::new($Message)
}

function Write-Ok([string] $Text) { Write-Host $Text -ForegroundColor Green }

# Trims; returns $null for a blank answer so we never pass '' where NULL is meant.
function Read-Optional([string] $Prompt) {
    $v = Read-Host $Prompt
    $v = if ($null -eq $v) { '' } else { $v.Trim() }
    if (-not $v) { return $null }
    return $v
}

function Read-Required([string] $Prompt) {
    while ($true) {
        $v = Read-Optional $Prompt
        if ($v) { return $v }
        Write-Host '  Obavezno polje - ne moze prazno.' -ForegroundColor Yellow
    }
}

# Obavezan parametar grupa: WIC, VOICE, VWIC ili BO - ne pogadja se, mora tacno
# jedna od ove cetiri vrednosti.
function Read-Group {
    $valid = @('WIC', 'VOICE', 'VWIC', 'BO')
    while ($true) {
        $v = Read-Host 'Grupa (WIC / VOICE / VWIC / BO)'
        $v = if ($null -eq $v) { '' } else { $v.Trim().ToUpperInvariant() }
        if ($valid -contains $v) { return $v }
        Write-Host "  Obavezno: upisi tacno jedno od WIC, VOICE, VWIC, BO." -ForegroundColor Yellow
    }
}

# Exactly one Windows username per run; same shape rules as kiosk hostnames
# are not appropriate here (usernames like A12345 are typically 6 chars,
# letter+digits), so just reject whitespace/commas (paste of multiple names).
function Get-ValidUsername([string] $Raw) {
    $name = if ($null -eq $Raw) { '' } else { $Raw.Trim().Trim('"').Trim() }
    if (-not $name) { Stop-WithMessage 'Windows username nije upisan.' }
    if ($name -match '[\s,;]') {
        Stop-WithMessage "Upisi tacno jedan Windows username (upisano: '$name'). Za drugog agenta pokreni ponovo."
    }
    return $name.ToUpperInvariant()
}

$exitCode = 0
try {
    $principal = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        Stop-WithMessage 'Potrebna su administratorska prava. Pokreni preko precice "Novi agent" i potvrdi UAC.'
    }
    Write-Host ''
    Write-Host '=== Novi agent (ShiftKioskDB agents) ===' -ForegroundColor Cyan
    Write-Host 'Tacno jedan Windows username po pokretanju. Nista se ne izmislja:'
    Write-Host 'ako ne znas neko polje, ostavi prazno (Enter) - ostaje prazno u bazi.'
    Write-Host ''

    if ($TestDatabase) {
        $config = $env:SHIFTKIOSK_CONFIG
        if (-not $config -or -not (Test-Path -LiteralPath $config -PathType Leaf) -or
            (Get-Content -LiteralPath $config -Raw) -notmatch '(?m)^\s*database\s*=\s*ShiftKioskTest\s*$') {
            Stop-WithMessage '-TestDatabase zahteva SHIFTKIOSK_CONFIG sa bazom ShiftKioskTest.'
        }
    } else {
        $config = $LiveConfig
    }
    foreach ($file in @($AdminCli, $Python, $config)) {
        if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { Stop-WithMessage "Nedostaje: $file" }
    }

    $username = Get-ValidUsername (Read-Host 'Windows username (npr. A12345)')
    $firstName = Read-Required 'Ime'
    $lastName = Read-Required 'Prezime'
    $teamLeader = Read-Required 'Team leader (tacno kao u agents, npr. "Delia Panaitescu")'
    $agentGroup = Read-Group
    $employeeId = Read-Optional 'Employee ID (Enter ako ne znas)'
    $engagementRaw = Read-Optional 'Engagement - Full Time / Chat / SME (Enter ako ne znas)'
    $wicLocation = Read-Optional 'WIC lokacija kao slobodan tekst, npr. "Augsburg | Landshut" (Enter ako ne znas/nema)'
    $secondaryKid = Read-Optional 'Secondary KID (Enter ako nema)'
    $infosysEmail = Read-Optional 'Infosys email (Enter ako ne znas)'
    $eonEmail = Read-Optional 'E.ON email (Enter ako ne znas)'

    # 1) Provera bez ikakve izmene - da li username vec postoji (bilo koja aktivnost).
    $checkArgs = @($AdminCli, '--config', $config)
    if (-not $TestDatabase) { $checkArgs += '--i-mean-production' }
    $createArgs = $checkArgs + @('agent', 'create', '--username', $username,
        '--first-name', $firstName, '--last-name', $lastName, '--team-leader', $teamLeader,
        '--group', $agentGroup)
    if ($employeeId) { $createArgs += @('--employee-id', $employeeId) }
    if ($engagementRaw) { $createArgs += @('--engagement', $engagementRaw) }
    if ($wicLocation) { $createArgs += @('--wic-location', $wicLocation) }
    if ($secondaryKid) { $createArgs += @('--secondary-kid', $secondaryKid) }
    if ($infosysEmail) { $createArgs += @('--infosys-email', $infosysEmail) }
    if ($eonEmail) { $createArgs += @('--eon-email', $eonEmail) }

    Write-Host ''
    Write-Host 'Provera i rezime pre upisa:' -ForegroundColor Cyan
    Write-Host "  windows_username : $username"
    Write-Host "  ime prezime      : $firstName $lastName"
    Write-Host "  team_leader      : $teamLeader"
    Write-Host "  grupa            : $agentGroup"
    Write-Host "  employee_id      : $(if ($employeeId) { $employeeId } else { '(prazno)' })"
    Write-Host "  engagement       : $(if ($engagementRaw) { $engagementRaw } else { '(prazno)' })"
    Write-Host "  wic_location     : $(if ($wicLocation) { $wicLocation } else { '(prazno)' })"
    $confirm = Read-Host 'Upisi ovog agenta? (da/ne)'
    if ($confirm.Trim().ToLowerInvariant() -notin @('da', 'd', 'y', 'yes')) {
        Stop-WithMessage 'Otkazano. Nista nije upisano.'
    }

    # 2) Svez backup pre izmene na zivom.
    if (-not $TestDatabase) {
        $backupDir = Join-Path $BackupRoot (Get-Date -Format 'yyyyMMdd-HHmmss')
        $null = & $BackupScript -OutputDirectory $backupDir *>&1
        if (-not (Test-Path -LiteralPath $backupDir) -or -not (Get-ChildItem -LiteralPath $backupDir -File)) {
            Stop-WithMessage 'Backup nije uspeo. Nista nije promenjeno.'
        }
        Write-Ok "Backup: $backupDir"
    }

    # 3) Upis - admin_cli.py agent create (atomski, odbija duplikat windows_username).
    $output = & $Python @createArgs 2>&1
    $rc = $LASTEXITCODE
    $output | ForEach-Object { Write-Host $_ }
    if ($rc -eq 3) {
        Stop-WithMessage "$username vec postoji u agents. Nista nije promenjeno."
    }
    if ($rc -ne 0) { Stop-WithMessage "Upis nije uspeo (exit $rc). Nista nije potvrdjeno kao promenjeno; proveri izlaz iznad." }

    Write-Host ''
    Write-Host "GOTOVO. Agent $username je upisan u agents." -ForegroundColor Green
    if (-not $wicLocation) {
        Write-Host '  WIC lokacija nije data: kiosk ON_SHIFT za ovog agenta ce tiho koristiti' -ForegroundColor Yellow
        Write-Host '  HOME_OFFICE (isto kao agent bez WIC uloge) dok se ne doda prava WIC' -ForegroundColor Yellow
        Write-Host '  lokacija preko wic_agent_roles - ovo NE blokira prijavu na kiosku.' -ForegroundColor Yellow
    }
    Write-Host '  Ako je ovo za novi kiosk racunar, pokreni sad i "Novi kiosk paket" za taj racunar.'
} catch [System.OperationCanceledException] {
    Write-Host ''
    Write-Host $_.Exception.Message -ForegroundColor Yellow
    $exitCode = 1
} catch {
    Write-Host ''
    Write-Host "Greska: $($_.Exception.Message)" -ForegroundColor Red
    $exitCode = 2
}
if (-not $NoPause) {
    Write-Host ''
    $null = Read-Host 'Pritisni Enter za zatvaranje'
}
exit $exitCode
