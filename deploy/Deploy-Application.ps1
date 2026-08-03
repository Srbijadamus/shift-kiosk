#Requires -Version 5.1
Set-ExecutionPolicy Bypass -Scope Process -Force -ErrorAction SilentlyContinue

$ScriptRoot = Split-Path -Parent $MyInvocation.MyCommand.Definition
$KioskDir   = "C:\ShiftKiosk\kiosk"
$LogFile    = "C:\ShiftKiosk\deploy_log.txt"
$PythonInst = "$ScriptRoot\Files\python-3.12.10-amd64.exe"
$KioskSrc   = "$ScriptRoot\Files\main_kiosk.py"
$ThemeSrc   = "$ScriptRoot\Files\theme.py"
$ConfigSrc  = "$ScriptRoot\Files\config.ini"

$PYTHON_EXE = "C:\Users\LAPSADMIN\AppData\Local\Programs\Python\Python312\python.exe"
$TCL_LIB    = "C:\Users\LAPSADMIN\AppData\Local\Programs\Python\Python312\tcl\tcl8.6"
$TK_LIB     = "C:\Users\LAPSADMIN\AppData\Local\Programs\Python\Python312\tcl\tk8.6"

$S1="P";$S2="P";$S3="P";$S4="P";$S5="P";$S6="P";$S7="P"

function Write-OK   { param($m) Write-Host "[OK]    $m" -ForegroundColor Green  }
function Write-Warn { param($m) Write-Host "[WARN]  $m" -ForegroundColor Yellow }
function Write-Info { param($m) Write-Host "[INFO]  $m" -ForegroundColor Cyan   }
function Write-Err  { param($m) Write-Host "[ERROR] $m" -ForegroundColor Red    }
function Write-Log  {
    param($overall)
    try {
        New-Item -Path $KioskDir -ItemType Directory -Force | Out-Null
        $line = "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') | $env:COMPUTERNAME | $env:USERNAME | $PYTHON_EXE | S1:$S1|S2:$S2|S3:$S3|S4:$S4|S5:$S5|S6:$S6|S7:$S7 | $overall"
        Add-Content -Path $LogFile -Value $line -Encoding UTF8
    } catch {}
}
function Write-Fatal {
    param($m)
    Write-Host "[FATAL] $m" -ForegroundColor Red
    Write-Log "FAIL"
    exit 1
}

# Self-elevation
$wp = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $wp.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Start-Process powershell.exe -Verb RunAs -ArgumentList "-ExecutionPolicy Bypass -File `"$($MyInvocation.MyCommand.Definition)`""
    exit
}

Write-Host ""
Write-Host "=============================================" -ForegroundColor Cyan
Write-Host "  ShiftKiosk v2.1 - Installation"            -ForegroundColor Cyan
Write-Host "  Computer : $env:COMPUTERNAME"              -ForegroundColor White
Write-Host "  User     : $env:USERNAME"                  -ForegroundColor White
Write-Host "  Date     : $(Get-Date -Format 'yyyy-MM-dd HH:mm')" -ForegroundColor White
Write-Host "=============================================" -ForegroundColor Cyan
Write-Host ""

# STEP 1 - Version check
Write-Info "[STEP 1] Version check..."
try {
    $installedVer = (Get-ItemProperty "HKLM:\SOFTWARE\ShiftKiosk" -ErrorAction Stop).Version
    if ($installedVer -eq "2.1") {
        Write-OK "v2.1 already installed. Continuing to ensure task is correct..."
    }
} catch {}
$S1="OK"; Write-OK "Version check passed."

# STEP 2 - Python
Write-Info "[STEP 2] Python check..."
if (-not (Test-Path $PYTHON_EXE)) {
    Write-Warn "Python not found at $PYTHON_EXE. Installing..."
    if (-not (Test-Path $PythonInst)) { $S2="FAIL"; Write-Fatal "Installer not found: $PythonInst" }
    $proc = Start-Process -FilePath $PythonInst -ArgumentList "/quiet InstallAllUsers=0 PrependPath=0 Include_tcltk=1" -Wait -PassThru
    if ($proc.ExitCode -ne 0) { $S2="FAIL"; Write-Fatal "Python install failed (exit $($proc.ExitCode))" }
    Start-Sleep -Seconds 5
}
if (-not (Test-Path $PYTHON_EXE)) { $S2="FAIL"; Write-Fatal "Python not found after install: $PYTHON_EXE" }
if (-not (Test-Path $TCL_LIB))    { $S2="FAIL"; Write-Fatal "TCL lib not found: $TCL_LIB" }
$S2="OK"; Write-OK "Python OK: $PYTHON_EXE"

# STEP 3 - pip
Write-Info "[STEP 3] pip packages..."
$env:TCL_LIBRARY = $TCL_LIB
$env:TK_LIBRARY  = $TK_LIB
& $PYTHON_EXE -m pip install requests --quiet --trusted-host pypi.org --trusted-host files.pythonhosted.org 2>&1 | Out-Null
if ($LASTEXITCODE -ne 0) { $S3="WARN"; Write-Warn "pip exit $LASTEXITCODE" } else { $S3="OK"; Write-OK "requests OK" }

# STEP 4 - Fajlovi
Write-Info "[STEP 4] Deploying files..."
if (-not (Test-Path $KioskSrc))  { $S4="FAIL"; Write-Fatal "Missing: $KioskSrc" }
if (-not (Test-Path $ThemeSrc))  { $S4="FAIL"; Write-Fatal "Missing: $ThemeSrc" }
if (-not (Test-Path $ConfigSrc)) { $S4="FAIL"; Write-Fatal "Missing: $ConfigSrc" }
New-Item -Path $KioskDir -ItemType Directory -Force | Out-Null
Copy-Item $KioskSrc  "$KioskDir\main_kiosk.py" -Force
Copy-Item $ThemeSrc  "$KioskDir\theme.py"       -Force
Copy-Item $ConfigSrc "$KioskDir\config.ini"     -Force
if (-not (Test-Path "$KioskDir\pending_queue.json")) {
    Set-Content "$KioskDir\pending_queue.json" "[]" -Encoding UTF8
}
$S4="OK"; Write-OK "Files OK: $KioskDir"

# STEP 5 - Task Scheduler
Write-Info "[STEP 5] Task Scheduler..."
Get-WmiObject Win32_Process | Where-Object { $_.CommandLine -like "*main_kiosk.py*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Unregister-ScheduledTask -TaskName "ShiftKiosk" -Confirm:$false -ErrorAction SilentlyContinue

try {
    # cmd.exe wrapper  jedini način da TCL_LIBRARY/TK_LIBRARY budu postavljeni za sve usere
    $cmdArg   = "/c set TCL_LIBRARY=$TCL_LIB && set TK_LIBRARY=$TK_LIB && `"$PYTHON_EXE`" `"$KioskDir\main_kiosk.py`""
    $action   = New-ScheduledTaskAction -Execute "cmd.exe" -Argument $cmdArg
    $trigger  = New-ScheduledTaskTrigger -AtLogOn
    $trigger.Delay = "PT1M"
    $settings = New-ScheduledTaskSettingsSet -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -Priority 0
    $settings.StopIfGoingOnBatteries     = $false
    $settings.DisallowStartIfOnBatteries = $false
    # S-1-5-32-545 = BUILTIN\Users  radi na svim jezicima (njemački, engleski, itd.)
    $principal = New-ScheduledTaskPrincipal -GroupId "S-1-5-32-545" -RunLevel Highest
    Register-ScheduledTask -TaskName "ShiftKiosk" -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null
    $S5="OK"; Write-OK "Task ShiftKiosk registered (cmd.exe wrapper + TCL env)"
} catch { $S5="FAIL"; Write-Fatal "Task failed: $($_.Exception.Message)" }

# STEP 6 - Registry
Write-Info "[STEP 6] Registry..."
try {
    if (-not (Test-Path "HKLM:\SOFTWARE\ShiftKiosk")) { New-Item -Path "HKLM:\SOFTWARE\ShiftKiosk" -Force | Out-Null }
    Set-ItemProperty -Path "HKLM:\SOFTWARE\ShiftKiosk" -Name "Version"      -Value "2.1"                           -Type String
    Set-ItemProperty -Path "HKLM:\SOFTWARE\ShiftKiosk" -Name "InstallDate"  -Value (Get-Date -Format "yyyy-MM-dd") -Type String
    Set-ItemProperty -Path "HKLM:\SOFTWARE\ShiftKiosk" -Name "PythonPath"   -Value $PYTHON_EXE                     -Type String
    Set-ItemProperty -Path "HKLM:\SOFTWARE\ShiftKiosk" -Name "ComputerName" -Value $env:COMPUTERNAME              -Type String
    $S6="OK"; Write-OK "Registry OK"
} catch { $S6="WARN"; Write-Warn "Registry failed: $($_.Exception.Message)" }

# STEP 7 - Verifikacija
Write-Info "[STEP 7] Verification..."
$ok=$true
if (-not (Test-Path "$KioskDir\main_kiosk.py")) { Write-Err "main_kiosk.py missing!"; $ok=$false }
if (-not (Test-Path "$KioskDir\theme.py"))      { Write-Err "theme.py missing!";      $ok=$false }
if (-not (Test-Path "$KioskDir\config.ini"))    { Write-Err "config.ini missing!";    $ok=$false }
if (-not (Test-Path $PYTHON_EXE))               { Write-Err "python.exe missing!";    $ok=$false }
& schtasks /Query /TN "ShiftKiosk" 2>&1 | Out-Null
if ($LASTEXITCODE -ne 0) { Write-Err "Task not found!"; $ok=$false }
if (-not $ok) { $S7="FAIL"; Write-Fatal "Verification failed." }
$S7="OK"; Write-OK "All checks passed"

Write-Log "SUCCESS"
Write-Host ""
Write-Host "=============================================" -ForegroundColor Green
Write-Host "  DONE: $env:COMPUTERNAME"                   -ForegroundColor Green
Write-Host "  [S1] Version check  : $S1"                 -ForegroundColor White
Write-Host "  [S2] Python         : $S2"                 -ForegroundColor White
Write-Host "  [S3] pip packages   : $S3"                 -ForegroundColor White
Write-Host "  [S4] Kiosk files    : $S4"                 -ForegroundColor White
Write-Host "  [S5] Task Scheduler : $S5"                 -ForegroundColor White
Write-Host "  [S6] Registry       : $S6"                 -ForegroundColor White
Write-Host "  [S7] Verification   : $S7"                 -ForegroundColor White
Write-Host "  KIOSK STARTS AUTOMATICALLY ON NEXT LOGIN"  -ForegroundColor Green
Write-Host "=============================================" -ForegroundColor Green
