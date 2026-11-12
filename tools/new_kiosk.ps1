<#
.SYNOPSIS
    Novi kiosk: upisi ime racunara -> gotov paket u C:\ShiftKiosk\PAKETI\<IME>.
.DESCRIPTION
    Pokrece se dvoklikom na NOVI_KIOSK.bat (precica "Novi kiosk paket" na Desktop-u).
    Tacno jedno ime racunara po pokretanju. Pre bilo kakve izmene proverava ime,
    postojeci paket i postojeci aktivni uredjaj; zatim svez backup, upis uredjaja
    (device token za taj racunar), paket bez legacy kljuca i dopuna SPISAK.txt/csv.
    Gotova komanda za operatera je kratka (jedan red) i alat je sam stavi u clipboard.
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

# Gotova komanda za operatera: kratka, u jednom redu (staje u sirinu konzole).
# Ime paketa je vec unutra - nema mesta za zamenu. Provera "nema fajla / ima ih
# vise" je izostavljena: sam install_kiosk.bat proverava da je paket potpun, a ako
# fajla nema, PowerShell na ciljnom racunaru prijavi gresku.
function Get-InstallCommand([string] $HostName) {
    return '& (Get-ChildItem ''C:\Users\*\Downloads\' + $HostName + '\install_kiosk.bat'').FullName'
}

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

    # Gotova komanda za operatera: ime paketa je vec unutra, nista se ne zamenjuje.
    $command = Get-InstallCommand $name

    # Komanda odmah ide u clipboard: operater je na ciljnom racunaru samo nalepi.
    $clipboardOk = $false
    try { Set-Clipboard -Value $command -ErrorAction Stop; $clipboardOk = $true } catch { $clipboardOk = $false }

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

    # 4b) Svaki fajl u paketu mora biti identican sablonu.
    #     Bez ovoga paket moze tiho da nosi stariju verziju programa: tacno to se
    #     dogodilo 05/06.10.2026, kada je 53 paketa imalo novi main_kiosk.py a sam
    #     sablon (C:\ShiftKiosk_secure\kiosk-ng) je ostao na starom. Provera poredi
    #     paket sa SABLONOM koji je sada u repou, pa hvata i slucaj da je sablon
    #     vracen na staro. config.ini je izuzet: njega builder namerno prepisuje po
    #     racunaru (url, verify_tls, bez kljuca), pa se ne poredi.
    $clientDir = Join-Path (Split-Path $PSScriptRoot -Parent) 'kiosk-ng'
    $templateFiles = @('broker.py', 'main_kiosk.py', 'ngtransport.py', 'kiosk_runtime.py',
                       'kiosk_selfcheck.py', 'theme.py', 'install_kiosk_ng.bat',
                       'install_kiosk_ng.ps1', 'uninstall_kiosk_ng.bat', 'remove_old_kiosk.ps1')
    $hashMismatch = @()
    foreach ($f in $templateFiles) {
        $tpl = Join-Path $clientDir $f
        $pkg = Join-Path (Join-Path $packageDir 'kiosk-ng') $f
        if (-not (Test-Path -LiteralPath $tpl -PathType Leaf) -or -not (Test-Path -LiteralPath $pkg -PathType Leaf)) {
            $hashMismatch += "$f (nema ga u sablonu ili u paketu)"
            continue
        }
        $th = (Get-FileHash -LiteralPath $tpl -Algorithm SHA256).Hash
        $ph = (Get-FileHash -LiteralPath $pkg -Algorithm SHA256).Hash
        if ($th -ne $ph) { $hashMismatch += "$f (paket $($ph.Substring(0,12)) <> sablon $($th.Substring(0,12)))" }
    }
    $tplInstaller = Join-Path $clientDir 'deploy\install_kiosk.bat'
    $pkgInstaller = Join-Path $packageDir 'install_kiosk.bat'
    if ((Test-Path -LiteralPath $tplInstaller -PathType Leaf) -and (Test-Path -LiteralPath $pkgInstaller -PathType Leaf)) {
        if ((Get-FileHash -LiteralPath $tplInstaller -Algorithm SHA256).Hash -ne (Get-FileHash -LiteralPath $pkgInstaller -Algorithm SHA256).Hash) {
            $hashMismatch += 'install_kiosk.bat (paket <> sablon)'
        }
    } else {
        $hashMismatch += 'install_kiosk.bat (nema ga u sablonu ili u paketu)'
    }
    if ($hashMismatch.Count) {
        Stop-WithMessage ("Paket $name ne odgovara sadasnjem sablonu: " +
            ($hashMismatch -join '; ') +
            (". Paket NIJE upisan u SPISAK. Ako je sablon menjan posle pravljenja paketa, " +
             "ovo je ocekivano: napravi paket ponovo. Inace javi administratoru i ne deli ovaj paket."))
    }
    Write-Ok "Sadrzaj paketa: svih $($templateFiles.Count + 1) fajlova identicno sablonu."

    # 5) Dopuna spiska.
    if (-not $TestDatabase) {
        try {
            $csvPath = Join-Path $PaketiRoot 'SPISAK.csv'
            $txtPath = Join-Path $PaketiRoot 'SPISAK.txt'
            # Komanda za spisak je pripremljena iznad ($command).
            $number = 1
            if (Test-Path -LiteralPath $csvPath) {
                $rows = @(Import-Csv -LiteralPath $csvPath -Delimiter ';')
                if ($rows.Count) { $number = 1 + ($rows | ForEach-Object { [int]$_.Br } | Measure-Object -Maximum).Maximum }
            } else {
                '"Br";"Grupa";"Host";"Paket";"NaCilju";"Komanda";"Agent";"PoslednjiStatus";"DeviceId";"Gotovo"' |
                    Set-Content -LiteralPath $csvPath -Encoding ASCII
            }
            $q = { param($v) '"' + ([string]$v).Replace('"', '""') + '"' }
            $line = (@($number, 'N', $name, $packageDir, '(Downloads na cilju - vidi PILOT_STEPS.txt)', $command, '', '', $deviceId, '') |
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
    Write-Host "Najnoviji paket je i u: C:\ShiftKiosk\PAKETI\_POSLEDNJI\$name (prvi folder u listi)" -ForegroundColor Green
    Write-Host "GOTOVO. Paket za $name je spreman." -ForegroundColor Green
    Write-Host "  1. Prebaci folder $packageDir na racunar $name u Downloads tog korisnika."
    Write-Host '     Komanda ispod nalazi paket u Downloads-u bilo kog profila na tom racunaru.'
    if ($clipboardOk) {
        Write-Host '  2. Tamo, u administratorskom Windows PowerShell-u, samo nalepi ovu komandu (Ctrl+V):' -ForegroundColor Green
        Write-Host '     Komanda je vec u clipboard-u; ime paketa je unutra - nista se ne zamenjuje.'
    } else {
        Write-Host '  2. Tamo, u administratorskom Windows PowerShell-u, pokreni ovu gotovu komandu'
        Write-Host '     (ime paketa je vec unutra - nista ne treba da zamenjujes):'
        Write-Host '     Clipboard nije dostupan; prepisi komandu rucno.' -ForegroundColor Yellow
    }
    Write-Host ('       ' + $command) -ForegroundColor White
    Write-Host '     Ako paketa nema u Downloads-u, PowerShell prijavi gresku.'
    Write-Host '  3. Izlaz 0 / DONE = gotovo; obrisi taj folder na tom racunaru.'
    Write-Host "  Podsetnik: $name mora vec da ima aktivnog agenta (Dashboard Import/Admin)" -ForegroundColor Yellow
    Write-Host '  pre testa, inace kiosk javlja "nicht im System registriert".' -ForegroundColor Yellow
    Write-Host '  Ako agent jos ne postoji, pokreni prvo precicu "Novi agent" (NOVI_AGENT.bat).' -ForegroundColor Yellow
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
