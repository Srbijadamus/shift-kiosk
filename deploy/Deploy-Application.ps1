# ShiftKiosk v2.1 — Deploy-Application.ps1
# Infosys - E.ON | Standalone installer

[CmdletBinding()]
Param (
    [Parameter(Mandatory=$false)][ValidateSet('Install','Uninstall','Repair')][string]$DeploymentType = 'Install',
    [Parameter(Mandatory=$false)][ValidateSet('Interactive','Silent','NonInteractive')][string]$DeployMode = 'Interactive',
    [Parameter(Mandatory=$false)][switch]$AllowRebootPassThru = $false,
    [Parameter(Mandatory=$false)][switch]$TerminalServerMode  = $false,
    [Parameter(Mandatory=$false)][switch]$DisableLogging      = $false
)

Set-ExecutionPolicy -ExecutionPolicy ByPass -Scope Process -Force -ErrorAction SilentlyContinue

$ScriptRoot = Split-Path -Parent $MyInvocation.MyCommand.Definition
$KioskDir   = "C:\ShiftKiosk\kiosk"
$InstallLog = "$KioskDir\install_log.txt"
$PythonInst = "$ScriptRoot\Files\python-3.12.9-amd64.exe"
$KioskSrc   = "$ScriptRoot\Files\main_kiosk.py"
$ConfigSrc  = "$ScriptRoot\Files\config.ini"
$Step1="PENDING";$Step2="PENDING";$Step3="PENDING";$Step4="PENDING";$Step5="PENDING";$Step6="PENDING"
$pythonExe  = $null

function Log-Info  { param($m) Write-Host "[INFO]  $m" -ForegroundColor Cyan   }
function Log-OK    { param($m) Write-Host "[OK]    $m" -ForegroundColor Green  }
function Log-Warn  { param($m) Write-Host "[WARN]  $m" -ForegroundColor Yellow }
function Log-Fatal {
    param($m)
    Write-Host "[FATAL] $m" -ForegroundColor Red
    Write-InstallLog
    Exit 1
}

function Find-Python {
    $candidates = @(
        "C:\Program Files\Python312\python.exe",
        "C:\Program Files (x86)\Python312\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
    )
    foreach ($hive in @("HKLM:\SOFTWARE\Python\PythonCore","HKCU:\SOFTWARE\Python\PythonCore")) {
        foreach ($ver in @("3.12","3.12-32","3.12-64")) {
            $rp = "$hive\$ver\InstallPath"
            if (Test-Path $rp) {
                $ip = (Get-ItemProperty $rp -ErrorAction SilentlyContinue).'(default)'
                if ($ip) { $c = Join-Path $ip "python.exe"; if (Test-Path $c) { return $c } }
            }
        }
    }
    foreach ($c in $candidates) { if (Test-Path $c) { return $c } }
    $w = where.exe python 2>$null
    if ($w) { $f = ($w -split "`n")[0].Trim(); if ($f -and (Test-Path $f)) { return $f } }
    return $null
}

function Write-InstallLog {
    $overall = if ($Step1-eq"FAIL"-or$Step3-eq"FAIL"-or$Step4-eq"FAIL"-or$Step6-eq"FAIL"){"FAIL"}else{"SUCCESS"}
    $line = "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') | $env:COMPUTERNAME | $env:USERNAME | $pythonExe | Step1:$Step1 | Step2:$Step2 | Step3:$Step3 | Step4:$Step4 | Step5:$Step5 | Step6:$Step6 | Overall:$overall"
    try { New-Item -Path $KioskDir -ItemType Directory -Force | Out-Null; Add-Content -Path $InstallLog -Value $line -Encoding UTF8 } catch {}
}

if ($DeploymentType -ine 'Uninstall' -and $DeploymentType -ine 'Repair') {

    Log-Info "=============================================="
    Log-Info " ShiftKiosk v2.1 — Installation"
    Log-Info " Computer: $env:COMPUTERNAME | User: $env:USERNAME"
    Log-Info "=============================================="

    # STEP 1 Python
    Log-Info "[STEP 1] Python detection..."
    $pythonExe = Find-Python
    if (-not $pythonExe) {
        Log-Warn "Python not found. Installing..."
        if (-not (Test-Path $PythonInst)) { $Step1="FAIL"; Log-Fatal "Installer not found: $PythonInst" }
        $proc = Start-Process -FilePath $PythonInst -ArgumentList "InstallAllUsers=1 PrependPath=1 Include_test=0 /quiet /norestart" -Wait -PassThru
        Start-Sleep 5
        $pythonExe = Find-Python
    }
    if (-not $pythonExe) { $Step1="FAIL"; Log-Fatal "Python not found after install." }
    $Step1="OK"; Log-OK "Python: $pythonExe"

    # STEP 2 pip
    Log-Info "[STEP 2] pip packages..."
    & $pythonExe -m ensurepip --upgrade 2>&1 | Out-Null
    & $pythonExe -m pip install requests --quiet --trusted-host pypi.org --trusted-host files.pythonhosted.org 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0) { $Step2="WARN"; Log-Warn "pip non-zero: $LASTEXITCODE" } else { $Step2="OK"; Log-OK "requests installed" }

    # STEP 3 Files
    Log-Info "[STEP 3] Deploying files..."
    if (-not (Test-Path $KioskSrc)) { $Step3="FAIL"; Log-Fatal "Missing: $KioskSrc" }
    if (-not (Test-Path $ConfigSrc)) { $Step3="FAIL"; Log-Fatal "Missing: $ConfigSrc" }
    New-Item -Path $KioskDir -ItemType Directory -Force | Out-Null
    Copy-Item $KioskSrc  "$KioskDir\main_kiosk.py" -Force
    Copy-Item $ConfigSrc "$KioskDir\config.ini"    -Force
    $Step3="OK"; Log-OK "Files deployed to $KioskDir"

    # STEP 4 Task Scheduler
    Log-Info "[STEP 4] Task Scheduler..."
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
        $Step4="OK"; Log-OK "Task ShiftKiosk registered"
    } catch { $Step4="FAIL"; Log-Fatal "Task Scheduler failed: $($_.Exception.Message)" }

    # STEP 5 Registry
    Log-Info "[STEP 5] Registry..."
    try {
        $rp = "HKLM:\SOFTWARE\ShiftKiosk"
        if (-not (Test-Path $rp)) { New-Item -Path $rp -Force | Out-Null }
        Set-ItemProperty -Path $rp -Name "Installed"   -Value 1 -Type DWord
        Set-ItemProperty -Path $rp -Name "InstallDate" -Value (Get-Date -Format "yyyy-MM-dd") -Type String
        Set-ItemProperty -Path $rp -Name "PythonPath"  -Value $pythonExe -Type String
        Set-ItemProperty -Path $rp -Name "Version"     -Value "2.1" -Type String
        $Step5="OK"; Log-OK "Registry written"
    } catch { $Step5="WARN"; Write-Host "[WARN] Registry: $($_.Exception.Message)" -ForegroundColor Yellow }

    # STEP 6 Verify
    Log-Info "[STEP 6] Verification..."
    $ok=$true
    if (-not (Test-Path "$KioskDir\main_kiosk.py")) { Write-Host "[ERROR] main_kiosk.py missing" -ForegroundColor Red; $ok=$false }
    if (-not (Test-Path $pythonExe)) { Write-Host "[ERROR] python.exe missing" -ForegroundColor Red; $ok=$false }
    schtasks /Query /TN "ShiftKiosk" 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0) { Write-Host "[ERROR] Task not found" -ForegroundColor Red; $ok=$false }
    if (-not $ok) { $Step6="FAIL"; Log-Fatal "Verification failed." }
    $Step6="OK"; Log-OK "All checks passed"

    Write-InstallLog

    Write-Host ""
    Write-Host "==============================================" -ForegroundColor Cyan
    Write-Host " DONE / FERTIG: $env:COMPUTERNAME"             -ForegroundColor Green
    Write-Host " Python : $pythonExe"                          -ForegroundColor White
    Write-Host " Kiosk  : $KioskDir\main_kiosk.py"             -ForegroundColor White
    Write-Host " Task   : ShiftKiosk (1 min after login)"      -ForegroundColor White
    Write-Host "==============================================" -ForegroundColor Cyan
}
ElseIf ($DeploymentType -ieq 'Uninstall') {
    Get-WmiObject Win32_Process | Where-Object { $_.CommandLine -like "*main_kiosk.py*" } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Unregister-ScheduledTask -TaskName "ShiftKiosk" -Confirm:$false -ErrorAction SilentlyContinue
    Remove-Item "$KioskDir\main_kiosk.py" -Force -ErrorAction SilentlyContinue
    Remove-Item "$KioskDir\config.ini"    -Force -ErrorAction SilentlyContinue
    Remove-Item "HKLM:\SOFTWARE\ShiftKiosk" -Recurse -Force -ErrorAction SilentlyContinue
    Write-Host "ShiftKiosk uninstalled / Deinstalliert" -ForegroundColor Green
}



