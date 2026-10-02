<#
.SYNOPSIS
    Run this ON THE TEST LAPTOP. It collects the facts that are still unknown
    and writes them to ONE file you can send back.

.DESCRIPTION
    Read-only. It changes nothing, installs nothing and contacts no server.
    Three of these answers decide what is possible next and cannot be read out
    of the repository:

      dsregcmd /status   -> is the laptop domain-joined and/or Entra-joined?
                            This decides whether Kerberos or Windows SSO can ever
                            replace the device token.
      gpresult /r        -> is there a management system (GPO / Intune / SCCM)?
                            This decides whether the remaining ~70 installs and
                            every future update can be pushed instead of visited.
      icacls C:\ShiftKiosk -> can a standard agent WRITE to the old kiosk folder?
                            The installer only grants Users RX; inherited rights
                            are not visible in source.

    Plus the NG install state, so support has one file to look at.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File collect_laptop_facts.ps1
    powershell -ExecutionPolicy Bypass -File collect_laptop_facts.ps1 -OutFile C:\temp\facts.txt
#>
[CmdletBinding()]
param(
    [string] $OutFile = "$env:USERPROFILE\Desktop\kiosk_laptop_facts_$env:COMPUTERNAME.txt"
)

$ErrorActionPreference = 'Continue'
$out = New-Object System.Collections.Generic.List[string]

function Section($title) {
    $out.Add('')
    $out.Add('=' * 72)
    $out.Add("  $title")
    $out.Add('=' * 72)
}

function Run($label, $block) {
    $out.Add("")
    $out.Add("--- $label ---")
    try   { $block.Invoke() | Out-String -Width 160 | ForEach-Object { $out.Add($_.TrimEnd()) } }
    catch { $out.Add("ERROR: $_") }
}

Section 'IDENTITY OF THIS MACHINE'
$out.Add("Collected      : $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')")
$out.Add("Computer       : $env:COMPUTERNAME")
$out.Add("User           : $env:USERNAME")
$out.Add("User domain    : $env:USERDOMAIN")
$out.Add("Logon server   : $env:LOGONSERVER")
$out.Add("OS             : $((Get-CimInstance Win32_OperatingSystem).Caption)")
$isAdmin = ([Security.Principal.WindowsPrincipal] `
    [Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)
$out.Add("Running as admin: $isAdmin")

Section 'QUESTION 1 - IS THIS LAPTOP DOMAIN / ENTRA JOINED?'
$out.Add('Decides whether Kerberos or Windows SSO can ever replace the device token.')
Run 'dsregcmd /status' { dsregcmd /status }
Run 'Win32_ComputerSystem (domain / workgroup)' {
    Get-CimInstance Win32_ComputerSystem |
        Select-Object Name, Domain, PartOfDomain, Workgroup
}

Section 'QUESTION 2 - IS THERE A MANAGEMENT SYSTEM (GPO / INTUNE / SCCM)?'
$out.Add('Decides whether the remaining installs and all future updates can be')
$out.Add('pushed remotely instead of visiting each laptop.')
Run 'gpresult /r' { gpresult /r }
Run 'Intune / MDM enrollment' {
    Get-ChildItem 'HKLM:\SOFTWARE\Microsoft\Enrollments' -ErrorAction SilentlyContinue |
        ForEach-Object { Get-ItemProperty $_.PSPath -ErrorAction SilentlyContinue } |
        Where-Object { $_.UPN -or $_.ProviderID } |
        Select-Object ProviderID, UPN, EnrollmentState
}
Run 'SCCM / ConfigMgr agent' {
    $svc = Get-Service -Name CcmExec -ErrorAction SilentlyContinue
    if ($svc) { $svc | Select-Object Name, Status, StartType }
    else { 'CcmExec service not present - no SCCM agent' }
}

Section 'QUESTION 3 - CAN A STANDARD AGENT WRITE TO THE OLD KIOSK FOLDER?'
$out.Add('The installer grants BUILTIN\Users RX. Inherited rights are not visible')
$out.Add('in source, so this has to be read off a real machine.')
Run 'icacls C:\ShiftKiosk' { if (Test-Path 'C:\ShiftKiosk') { icacls 'C:\ShiftKiosk' } else { 'C:\ShiftKiosk not present' } }
Run 'icacls C:\ShiftKiosk\kiosk\config.ini' {
    if (Test-Path 'C:\ShiftKiosk\kiosk\config.ini') { icacls 'C:\ShiftKiosk\kiosk\config.ini' }
    else { 'not present' }
}

Section 'OLD KIOSK STATE (must keep working)'
Run 'Scheduled task ShiftKiosk' { schtasks /Query /TN 'ShiftKiosk' /V /FO LIST 2>&1 | Select-Object -First 25 }
Run 'Old kiosk files' {
    if (Test-Path 'C:\ShiftKiosk\kiosk') {
        Get-ChildItem 'C:\ShiftKiosk\kiosk' -File | Select-Object Name, Length, LastWriteTime
    } else { 'not installed' }
}
Run 'Old kiosk log (last 15 lines)' {
    if (Test-Path 'C:\ShiftKiosk\kiosk\kiosk.log') { Get-Content 'C:\ShiftKiosk\kiosk\kiosk.log' -Tail 15 }
    else { 'no kiosk.log' }
}

Section 'NEW KIOSK (NG) STATE'
Run 'Scheduled tasks ShiftKioskNG-*' {
    foreach ($t in 'ShiftKioskNG-Broker', 'ShiftKioskNG-UI') {
        schtasks /Query /TN $t /FO LIST 2>&1 | Select-Object -First 6
    }
}
Run 'NG files' {
    if (Test-Path 'C:\ShiftKioskNG') {
        Get-ChildItem 'C:\ShiftKioskNG' -File | Select-Object Name, Length, LastWriteTime
    } else { 'NG not installed' }
}
Run 'icacls C:\ShiftKioskNG\device.token.json (must NOT list Users)' {
    if (Test-Path 'C:\ShiftKioskNG\device.token.json') { icacls 'C:\ShiftKioskNG\device.token.json' }
    else { 'not present' }
}
Run 'Broker log (last 20 lines)' {
    if (Test-Path 'C:\ShiftKioskNG\broker.log') { Get-Content 'C:\ShiftKioskNG\broker.log' -Tail 20 }
    else { 'no broker.log' }
}
Run 'Broker named pipe present?' {
    $p = [System.IO.Directory]::GetFiles('\\.\pipe\') | Where-Object { $_ -like '*ShiftKioskBroker*' }
    if ($p) { "PRESENT: $p" } else { 'NOT PRESENT - broker is not running' }
}
Run 'Transport diagnostics' {
    $py = 'C:\Program Files\Python312\python.exe'
    if ((Test-Path $py) -and (Test-Path 'C:\ShiftKioskNG\ngtransport.py')) {
        & $py -c "import sys;sys.path.insert(0,r'C:\ShiftKioskNG');import ngtransport as t;print(t.diagnostics())"
    } else { 'cannot run - python or ngtransport.py missing' }
}

Section 'PYTHON'
Run 'Python 3.12' {
    $py = 'C:\Program Files\Python312\python.exe'
    if (Test-Path $py) { & $py --version } else { 'C:\Program Files\Python312\python.exe NOT FOUND' }
}

$dir = Split-Path $OutFile -Parent
if ($dir -and -not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
Set-Content -Path $OutFile -Value ($out -join "`r`n") -Encoding UTF8

Write-Host ''
Write-Host "  Written: $OutFile" -ForegroundColor Green
Write-Host '  Send that one file back. It contains no passwords and no device token' -ForegroundColor Gray
Write-Host '  (only the ACL of the token file, not its contents).' -ForegroundColor Gray
Write-Host ''
