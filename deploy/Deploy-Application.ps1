#Requires -Version 5.1
[CmdletBinding()]
Param(
    [Parameter(Mandatory=$false)][switch]$Reinstall,
    [Parameter(Mandatory=$false)][ValidateSet('Install','Uninstall','Repair')][string]$DeploymentType='Install',
    [Parameter(Mandatory=$false)][ValidateSet('Interactive','Silent','NonInteractive')][string]$DeployMode='Interactive',
    [Parameter(Mandatory=$false)][switch]$AllowRebootPassThru=$false,
    [Parameter(Mandatory=$false)][switch]$TerminalServerMode=$false,
    [Parameter(Mandatory=$false)][switch]$DisableLogging=$false
)

Set-ExecutionPolicy Bypass -Scope Process -Force -ErrorAction SilentlyContinue

$ScriptRoot = Split-Path -Parent $MyInvocation.MyCommand.Definition
$KioskDir   = "C:\ShiftKiosk\kiosk"
$LogFile    = "$KioskDir\install_log.txt"
$PythonInst = "$ScriptRoot\Files\python-3.12.10-amd64.exe"
$KioskSrc   = "$ScriptRoot\Files\main_kiosk.py"
$ConfigSrc  = "$ScriptRoot\Files\config.ini"
$RegPath    = "HKLM:\SOFTWARE\ShiftKiosk"
$pythonExe  = $null
$S1="PENDING";$S2="PENDING";$S3="PENDING";$S4="PENDING";$S5="PENDING";$S6="PENDING";$S7="PENDING"

function Write-OK    { param($m) Write-Host "[OK]    $m" -ForegroundColor Green  }
function Write-Warn  { param($m) Write-Host "[WARN]  $m" -ForegroundColor Yellow }
function Write-Info  { param($m) Write-Host "[INFO]  $m" -ForegroundColor Cyan   }
function Write-Err   { param($m) Write-Host "[ERROR] $m" -ForegroundColor Red    }
function Write-Fatal {
    param($m)
    Write-Host "[FATAL] $m" -ForegroundColor Red
    Write-InstallLog "FAIL"
    Exit 1
}

function Write-InstallLog {
    param($overall)
    try {
        New-Item -Path $KioskDir -ItemType Directory -Force | Out-Null
        $line = "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') | $env:COMPUTERNAME | $env:USERNAME | $pythonExe | S1:$S1 | S2:$S2 | S3:$S3 | S4:$S4 | S5:$S5 | S6:$S6 | S7:$S7 | Overall:$overall"
        Add-Content -Path $LogFile -Value $line -Encoding UTF8
    } catch {}
}

function Find-Python {
    foreach ($hive in @("HKLM:\SOFTWARE\Python\PythonCore","HKCU:\SOFTWARE\Python\PythonCore")) {
        foreach ($ver in @("3.12","3.12-32","3.12-64")) {
            $rp = "$hive\$ver\InstallPath"
            if (Test-Path $rp) {
                $ip = (Get-ItemProperty $rp -ErrorAction SilentlyContinue).'(default)'
                if ($ip) { $c = Join-Path $ip "python.exe"; if (Test-Path $c) { return $c } }
            }
        }
    }
    $paths = @(
        "C:\Program Files\Python312\python.exe",
        "C:\Program Files (x86)\Python312\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
    )
    foreach ($p in $paths) { if (Test-Path $p) { return $p } }
    $w = & where.exe python 2>$null
    if ($w) { $f = ($w -split "`n")[0].Trim(); if ($f -and (Test-Path $f)) { return $f } }
    return $null
}

if ($DeploymentType -ine 'Uninstall') {

    Write-Host ""
    Write-Host "=============================================" -ForegroundColor Cyan
    Write-Host "  ShiftKiosk v2.1 — Installation"            -ForegroundColor Cyan
    Write-Host "  Computer : $env:COMPUTERNAME"               -ForegroundColor White
    Write-Host "  User     : $env:USERNAME"                   -ForegroundColor White
    Write-Host "  Date     : $(Get-Date -Format 'yyyy-MM-dd HH:mm')" -ForegroundColor White
    Write-Host "=============================================" -ForegroundColor Cyan
    Write-Host ""

    Write-Info "[STEP 1] Version check..."
    if (-not $Reinstall) {
        try {
            $installedVer = (Get-ItemProperty $RegPath -ErrorAction Stop).Version
            if ($installedVer -eq "2.1") {
                Write-OK "ShiftKiosk v2.1 already installed — skipping. Use -Reinstall to force."
                $S1="OK"; Write-InstallLog "SUCCESS"; Exit 0
            }
        } catch {}
    }
    $S1="OK"; Write-OK "Version check passed."

    Write-Info "[STEP 2] Python 3.12 detection..."
    $pythonExe = Find-Python
    if (-not $pythonExe) {
        Write-Warn "Python not found. Installing..."
        if (-not (Test-Path $PythonInst)) { $S2="FAIL"; Write-Fatal "Installer not found: $PythonInst" }
        $proc = Start-Process -FilePath $PythonInst -ArgumentList "InstallAllUsers=1 PrependPath=1 Include_test=0 /quiet /norestart" -Wait -PassThru
        Start-Sleep -Seconds 5
        $pythonExe = Find-Python
    }
    if (-not $pythonExe) { $S2="FAIL"; Write-Fatal "Python not found after installation." }
    $S2="OK"; Write-OK "Python: $pythonExe"

    Write-Info "[STEP 3] pip packages..."
    & $pythonExe -m ensurepip --upgrade 2>&1 | Out-Null
    & $pythonExe -m pip install requests --quiet --trusted-host pypi.org --trusted-host files.pythonhosted.org 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0) { $S3="WARN"; Write-Warn "pip exit $LASTEXITCODE — continuing" } else { $S3="OK"; Write-OK "requests installed" }

    Write-Info "[STEP 4] Deploying files..."
    if (-not (Test-Path $KioskSrc)) { $S4="FAIL"; Write-Fatal "Missing: $KioskSrc" }
    if (-not (Test-Path $ConfigSrc)) { $S4="FAIL"; Write-Fatal "Missing: $ConfigSrc" }
    New-Item -Path $KioskDir -ItemType Directory -Force | Out-Null
    Copy-Item $KioskSrc  "$KioskDir\main_kiosk.py" -Force
    Copy-Item $ConfigSrc "$KioskDir\config.ini"    -Force
    Set-Content "$KioskDir\pending_queue.json" "[]" -Encoding UTF8
    $S4="OK"; Write-OK "Files deployed to $KioskDir"

    Write-Info "[STEP 5] Task Scheduler..."
    Get-WmiObject Win32_Process | Where-Object { $_.CommandLine -like "*main_kiosk.py*" } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Unregister-ScheduledTask -TaskName "ShiftKiosk" -Confirm:$false -ErrorAction SilentlyContinue
    try {
        $action   = New-ScheduledTaskAction -Execute $pythonExe -Argument "`"$KioskDir\main_kiosk.py`""
        $trigger  = New-ScheduledTaskTrigger -AtLogOn
        $trigger.Delay = "PT1M"
        $settings = New-ScheduledTaskSettingsSet -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -Priority 0
        $settings.StopIfGoingOnBatteries = $false
        $settings.DisallowStartIfOnBatteries = $false
        $principal = New-ScheduledTaskPrincipal -GroupId "BUILTIN\Users" -RunLevel Highest
        Register-ScheduledTask -TaskName "ShiftKiosk" -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null
        $S5="OK"; Write-OK "Task ShiftKiosk registered — starts 1 min after login"
    } catch { $S5="FAIL"; Write-Fatal "Task Scheduler failed: $($_.Exception.Message)" }

    Write-Info "[STEP 6] Registry..."
    try {
        if (-not (Test-Path $RegPath)) { New-Item -Path $RegPath -Force | Out-Null }
        Set-ItemProperty -Path $RegPath -Name "Installed"    -Value 1                               -Type DWord
        Set-ItemProperty -Path $RegPath -Name "Version"      -Value "2.1"                           -Type String
        Set-ItemProperty -Path $RegPath -Name "InstallDate"  -Value (Get-Date -Format "yyyy-MM-dd") -Type String
        Set-ItemProperty -Path $RegPath -Name "PythonPath"   -Value $pythonExe                      -Type String
        Set-ItemProperty -Path $RegPath -Name "ComputerName" -Value $env:COMPUTERNAME               -Type String
        $S6="OK"; Write-OK "Registry written"
    } catch { $S6="WARN"; Write-Warn "Registry failed (non-fatal): $($_.Exception.Message)" }

    Write-Info "[STEP 7] Verification..."
    $ok=$true
    if (-not (Test-Path "$KioskDir\main_kiosk.py")) { Write-Err "main_kiosk.py missing!"; $ok=$false }
    if (-not (Test-Path "$KioskDir\config.ini"))    { Write-Err "config.ini missing!";    $ok=$false }
    if (-not (Test-Path $pythonExe))                { Write-Err "python.exe missing!";    $ok=$false }
    & schtasks /Query /TN "ShiftKiosk" 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0) { Write-Err "Task not found!"; $ok=$false }
    if (-not $ok) { $S7="FAIL"; Write-Fatal "Verification failed." }
    $S7="OK"; Write-OK "All checks passed"

    Write-InstallLog "SUCCESS"

    Write-Host ""
    Write-Host "=============================================" -ForegroundColor Green
    Write-Host "  DONE / FERTIG: $env:COMPUTERNAME"           -ForegroundColor Green
    Write-Host "  [S1] Version check  : $S1"                  -ForegroundColor White
    Write-Host "  [S2] Python         : $S2"                  -ForegroundColor White
    Write-Host "  [S3] pip packages   : $S3"                  -ForegroundColor White
    Write-Host "  [S4] Kiosk files    : $S4"                  -ForegroundColor White
    Write-Host "  [S5] Task Scheduler : $S5"                  -ForegroundColor White
    Write-Host "  [S6] Registry       : $S6"                  -ForegroundColor White
    Write-Host "  [S7] Verification   : $S7"                  -ForegroundColor White
    Write-Host "  KIOSK STARTS AUTOMATICALLY ON NEXT LOGIN"   -ForegroundColor Green
    Write-Host "=============================================" -ForegroundColor Green
    Write-Host ""
}
ElseIf ($DeploymentType -ieq 'Uninstall') {
    Get-WmiObject Win32_Process | Where-Object { $_.CommandLine -like "*main_kiosk.py*" } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Unregister-ScheduledTask -TaskName "ShiftKiosk" -Confirm:$false -ErrorAction SilentlyContinue
    Remove-Item "$KioskDir\main_kiosk.py" -Force -ErrorAction SilentlyContinue
    Remove-Item "$KioskDir\config.ini"    -Force -ErrorAction SilentlyContinue
    Remove-Item $RegPath -Recurse -Force  -ErrorAction SilentlyContinue
    Write-OK "ShiftKiosk uninstalled"
}