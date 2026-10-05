<#
.SYNOPSIS
    Novi kiosk: upisi ime racunara -> gotov paket u C:\ShiftKiosk\PAKETI\<IME>.
.DESCRIPTION
    Pokrece se dvoklikom na NOVI_KIOSK.bat (precica "Novi kiosk paket" na Desktop-u).
    Tacno jedno ime racunara po pokretanju. Pre bilo kakve izmene proverava ime,
    postojeci paket i postojeci aktivni uredjaj; zatim svez backup, upis uredjaja
    (device token za taj racunar), paket bez legacy kljuca i dopuna SPISAK.txt/csv.
    Kljucevi i tokeni se nikad ne ispisuju.
    -TestDatabase: samo za testiranje (ShiftKioskTest preko SHIFTKIOSK_* promenljivih),
    bez backup-a i bez izmene spiska.
#>
[CmdletBinding()]
param(
    [string] $Hostname,
    [switch] $NoPause,
    [switch] $TestDatabase
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$PaketiRoot = 'C:\ShiftKiosk\PAKETI'
$LiveConfig = 'C:\ShiftKiosk\server\server_config.ini'
$BackupScript = 'C:\GSDDashboard_secure\Tools\Backup-LiveData.ps1'
$BackupRoot = 'C:\ProgramData\PulseDataProtection'
$Builder = Join-Path $PSScriptRoot 'build_kiosk_package.ps1'
$AdminCli = Join-Path $PSScriptRoot 'admin_cli.py'
$Python = $env:SHIFTKIOSK_PACKAGE_PYTHON
if (-not $Python) { $Python = 'C:\Users\S69307\AppData\Local\Programs\Python\Python312-32\python.exe' }
$ServerNames = @($env:COMPUTERNAME.ToUpperInvariant(), 'CPCS69307-SSJE1')

function Stop-WithMessage([string] $Message) {
    throw [System.OperationCanceledException]::new($Message)
}

# Returns the normalized name or stops with a clear message.
function Get-ValidHostname([string] $Raw) {
    $name = if ($null -eq $Raw) { '' } else { $Raw.Trim().Trim('"').Trim() }
    if (-not $name) { Stop-WithMessage 'Ime racunara nije upisano.' }
    if ($name -match '[\s,;]') {
        Stop-WithMessage "Upisi tacno jedno ime racunara (upisano: '$name'). Za drugi racunar pokreni ponovo."
    }
    $name = $name.ToUpperInvariant()
    if ($name.Length -gt 15) {
        Stop-WithMessage "Ime '$name' ima $($name.Length) znakova; Windows ime racunara ima najvise 15. Proveri sa 'hostname' na tom racunaru."
    }
    if ($name -notmatch '^[A-Z0-9-]+$') {
        Stop-WithMessage "Ime '$name' sadrzi nedozvoljen znak. Dozvoljeno: slova A-Z, cifre i crtica (-)."
    }
    if ($name.StartsWith('-') -or $name.EndsWith('-')) {
        Stop-WithMessage "Ime '$name' ne sme da pocinje ni da se zavrsava crticom."
    }
    if ($name -match '^[0-9]+$') { Stop-WithMessage "Ime '$name' ne moze biti samo od cifara." }
    if ($name -in $ServerNames) { Stop-WithMessage "'$name' je server, ne kiosk." }
    return $name
}

function Write-Ok([string] $Text) { Write-Host $Text -ForegroundColor Green }

$exitCode = 0
try {
    $principal = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        Stop-WithMessage 'Potrebna su administratorska prava. Pokreni preko precice "Novi kiosk paket" i potvrdi UAC.'
    }
    Write-Host ''
    Write-Host '=== Novi kiosk paket (ShiftKiosk NG) ===' -ForegroundColor Cyan
    if (-not $Hostname) {
        Write-Host 'Upisi ime racunara (na tom racunaru: hostname). Samo jedno ime.'
        $Hostname = Read-Host 'Ime racunara'
    }
    $name = Get-ValidHostname $Hostname
    $packageDir = Join-Path $PaketiRoot $name

    if ($TestDatabase) {
        $config = $env:SHIFTKIOSK_CONFIG
        if (-not $config -or -not (Test-Path -LiteralPath $config -PathType Leaf) -or
            (Get-Content -LiteralPath $config -Raw) -notmatch '(?m)^\s*database\s*=\s*ShiftKioskTest\s*$') {
            Stop-WithMessage '-TestDatabase zahteva SHIFTKIOSK_CONFIG sa bazom ShiftKioskTest.'
        }
        $cliArgs = @($AdminCli, '--config', $config)
    } else {
        $config = $LiveConfig
        $cliArgs = @($AdminCli, '--config', $config, '--i-mean-production')
    }

    # 1) Provere bez ikakve izmene.
    if (Test-Path -LiteralPath $packageDir) {
        Stop-WithMessage "Paket za $name vec postoji: $packageDir. Nista nije promenjeno. Koristi postojeci paket (SPISAK.txt)."
    }
    foreach ($file in @($Builder, $AdminCli, $Python, $config)) {
        if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { Stop-WithMessage "Nedostaje: $file" }
    }
    $null = & $Python @cliArgs device check --hostname $name 2>&1
    if ($LASTEXITCODE -eq 3) {
        Stop-WithMessage "$name je vec dodat (ima aktivan uredjaj na serveru). Nista nije promenjeno. Ako treba nov paket za njega, javi administratoru (povlacenje starog uredjaja)."
    }
    if ($LASTEXITCODE -ne 0) { Stop-WithMessage 'Server baza nije dostupna za proveru uredjaja. Nista nije promenjeno; pokusaj ponovo.' }
    Write-Ok "Provera: ime $name je ispravno, paketa i uredjaja nema."

    # 2) Svez backup pre izmene na zivom.
    if (-not $TestDatabase) {
        $backupDir = Join-Path $BackupRoot (Get-Date -Format 'yyyyMMdd-HHmmss')
        $null = & $BackupScript -OutputDirectory $backupDir *>&1
        if (-not (Test-Path -LiteralPath $backupDir) -or -not (Get-ChildItem -LiteralPath $backupDir -File)) {
            Stop-WithMessage 'Backup nije uspeo. Nista nije promenjeno.'
        }
        Write-Ok "Backup: $backupDir"
    }

    # 3) Upis uredjaja + paket (device token za ovaj racunar, bez legacy kljuca).
    $buildLog = $null
    try {
        if ($TestDatabase) { $buildLog = & $Builder -Hostname $name *>&1 }
        else { $buildLog = & $Builder -Hostname $name -Production *>&1 }
    } catch {
        $reason = $_.Exception.Message
        if ($reason -match 'already has an active device') {
            Stop-WithMessage "$name je vec dodat (ima aktivan uredjaj). Nista nije promenjeno."
        }
        Stop-WithMessage "Paket nije napravljen: $reason"
    }

    # 4) Provera paketa.
    $tokenFile = Join-Path $packageDir "$name.token.json"
    if (-not (Test-Path -LiteralPath $tokenFile -PathType Leaf) -or
        -not (Test-Path -LiteralPath (Join-Path $packageDir 'install_kiosk.bat') -PathType Leaf)) {
        Stop-WithMessage "Paket $packageDir je nepotpun. Ne prenosi ga; javi administratoru."
    }
    $token = Get-Content -LiteralPath $tokenFile -Raw | ConvertFrom-Json
    if ([string]$token.hostname -ne $name) { Stop-WithMessage "Token u paketu nije za $name. Ne prenosi paket; javi administratoru." }
    $deviceId = [string]$token.device_id
    $token = $null
    Write-Ok "Paket: $packageDir (uredjaj $deviceId)"

    # 5) Dopuna spiska.
    if (-not $TestDatabase) {
        try {
            $csvPath = Join-Path $PaketiRoot 'SPISAK.csv'
            $txtPath = Join-Path $PaketiRoot 'SPISAK.txt'
            $command = "& `"C:\$name\install_kiosk.bat`""
            $number = 1
            if (Test-Path -LiteralPath $csvPath) {
                $rows = @(Import-Csv -LiteralPath $csvPath -Delimiter ';')
                if ($rows.Count) { $number = 1 + ($rows | ForEach-Object { [int]$_.Br } | Measure-Object -Maximum).Maximum }
            } else {
                '"Br";"Grupa";"Host";"Paket";"NaCilju";"Komanda";"Agent";"PoslednjiStatus";"DeviceId";"Gotovo"' |
                    Set-Content -LiteralPath $csvPath -Encoding ASCII
            }
            $q = { param($v) '"' + ([string]$v).Replace('"', '""') + '"' }
            $line = (@($number, 'N', $name, $packageDir, "C:\$name", $command, '', '', $deviceId, '') |
                ForEach-Object { & $q $_ }) -join ';'
            Add-Content -LiteralPath $csvPath -Value $line -Encoding ASCII
            $txt = if (Test-Path -LiteralPath $txtPath) { Get-Content -LiteralPath $txtPath -Raw } else { '' }
            $header = 'Novi kiosci (Novi kiosk paket):'
            $add = ''
            if ($txt -notmatch [regex]::Escape($header)) { $add += "`r`n$header`r`n" }
            $add += ('{0,2}. [N] {1,-16} dodato {2}  ->  {3}' -f $number, $name, (Get-Date -Format 'yyyy-MM-dd HH:mm'), $command) + "`r`n"
            if ($txt -and -not $txt.EndsWith("`n")) { $add = "`r`n" + $add }
            Add-Content -LiteralPath $txtPath -Value $add -Encoding ASCII -NoNewline
            Write-Ok "Spisak: dodat red $number u SPISAK.txt i SPISAK.csv"
        } catch {
            Write-Host "Paket je gotov, ali spisak nije dopunjen ($($_.Exception.Message)). Paket je ispravan." -ForegroundColor Yellow
        }
    }

    Write-Host ''
    Write-Host "GOTOVO. Paket za $name je spreman." -ForegroundColor Green
    Write-Host "  1. Prebaci folder $packageDir na racunar $name kao C:\$name"
    Write-Host '  2. Tamo, u administratorskom Windows PowerShell-u, pokreni:'
    Write-Host "       & `"C:\$name\install_kiosk.bat`"" -ForegroundColor White
    Write-Host "  3. Izlaz 0 = gotovo; obrisi C:\$name na tom racunaru."
    if (-not $NoPause -and -not $TestDatabase) {
        Start-Process explorer.exe -ArgumentList "/select,`"$packageDir`"" -ErrorAction SilentlyContinue
    }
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
