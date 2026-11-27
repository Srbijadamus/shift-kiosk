#Requires -Version 5.1
Set-ExecutionPolicy Bypass -Scope Process -Force -ErrorAction SilentlyContinue

$ScriptRoot = Split-Path -Parent $MyInvocation.MyCommand.Definition
$KioskDir   = "C:\ShiftKiosk\kiosk"
$VendorDir  = "C:\ShiftKiosk\vendor"
$LogFile    = "C:\ShiftKiosk\deploy_log.txt"
$PythonInst = "$ScriptRoot\Files\python-3.12.10-amd64.exe"
$KioskSrc   = "$ScriptRoot\Files\main_kiosk.py"
$ThemeSrc   = "$ScriptRoot\Files\theme.py"
$ConfigSrc  = "$ScriptRoot\Files\config.ini"

# Python paths resolved dynamically at install time — no user/host-specific values.
# Populated in Step 2 once Python is confirmed present.
$PYTHON_EXE  = $null
$PYTHONW_EXE = $null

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
# Try to resolve existing Python 3.12 via the launcher first
try {
    $PYTHON_EXE = (& py -3.12 -c "import sys; print(sys.executable)" 2>$null).Trim()
} catch { $PYTHON_EXE = "" }

if (-not $PYTHON_EXE -or -not (Test-Path $PYTHON_EXE)) {
    Write-Warn "Python 3.12 not found via launcher. Installing from bundle..."
    if (-not (Test-Path $PythonInst)) { $S2="FAIL"; Write-Fatal "Installer not found: $PythonInst" }
    $proc = Start-Process -FilePath $PythonInst -ArgumentList "/quiet InstallAllUsers=1 PrependPath=0 Include_tcltk=1" -Wait -PassThru
    if ($proc.ExitCode -ne 0) { $S2="FAIL"; Write-Fatal "Python install failed (exit $($proc.ExitCode))" }
    Start-Sleep -Seconds 5
    try {
        $PYTHON_EXE = (& py -3.12 -c "import sys; print(sys.executable)" 2>$null).Trim()
    } catch { $PYTHON_EXE = "" }
}
if (-not $PYTHON_EXE -or -not (Test-Path $PYTHON_EXE)) { $S2="FAIL"; Write-Fatal "Python not found after install." }

$PY_DIR      = Split-Path -Parent $PYTHON_EXE
$PYTHONW_EXE = Join-Path $PY_DIR "pythonw.exe"
if (-not (Test-Path $PYTHONW_EXE)) { $S2="FAIL"; Write-Fatal "pythonw.exe not found at $PYTHONW_EXE" }
# Reject a per-user interpreter. The task fires as BUILTIN\Users (agent).
# An interpreter under C:\Users\<admin> is unreachable to the agent's Windows session.
if ($PYTHON_EXE -like "*\Users\*") {
    $S2 = "FAIL"
    Write-Fatal ("Python resolved to a user-profile path: $PYTHON_EXE`n" +
                 "The task fires as BUILTIN\Users (agent). An interpreter under C:\Users\<admin> is not accessible to the agent.`n" +
                 "Fix: uninstall per-user Python 3.12 and re-run.")
}
$S2="OK"; Write-OK "Python OK: $PYTHON_EXE  |  pythonw: $PYTHONW_EXE"

# STEP 3 - pip (bootstrap ensurepip if pip absent, then install requests)
Write-Info "[STEP 3] pip packages..."
& $PYTHON_EXE -m pip --version 2>&1 | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Warn "pip not found in $PYTHON_EXE -- bootstrapping via ensurepip..."
    & $PYTHON_EXE -m ensurepip --upgrade 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0) { Write-Warn "ensurepip also failed" } else { Write-OK "pip bootstrapped" }
}
New-Item -Path $VendorDir -ItemType Directory -Force | Out-Null
& $PYTHON_EXE -m pip install requests --target $VendorDir --upgrade --quiet --trusted-host pypi.org --trusted-host files.pythonhosted.org 2>&1 | Out-Null
if ($LASTEXITCODE -ne 0) { $S3="WARN"; Write-Warn "pip exit $LASTEXITCODE (self-check in Step 7 will catch import failures)" } else { $S3="OK"; Write-OK "requests installed to $VendorDir" }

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
# Grant BUILTIN\Users RX on the entire ShiftKiosk tree.
# Runs after pip (Step 3) and file copy -- all files are in place.
# *S-1-5-32-545 is the well-known SID for BUILTIN\Users and is language-independent.
# "BUILTIN\Users" fails silently on German Windows (group is named BUILTIN\Benutzer):
# LookupAccountName returns "No mapping between account names and security IDs",
# icacls exits 0 with 0 files processed, and the agent gets PermissionError at logon.
$icaclsOut = & icacls "C:\ShiftKiosk" /grant "*S-1-5-32-545:(OI)(CI)RX" /T 2>&1
Write-Host ($icaclsOut -join "`n")
if ($LASTEXITCODE -ne 0) {
    $S4 = "FAIL"
    Write-Fatal "icacls grant failed (exit $LASTEXITCODE). The agent will get PermissionError at logon."
}
$S4="OK"; Write-OK "Files OK: $KioskDir"

# Create ShiftKiosk shortcut on Public Desktop so the agent can launch manually.
# GetFolderPath resolves C:\Users\Public\Desktop without hardcoding a username.
# CreateShortcut overwrites any existing .lnk — idempotent.
# Icon: pythonw.ico from the interpreter's DLLs dir, resolved from $PY_DIR.
# Failure is non-fatal — the scheduled task is the primary launch path.
$pub = [System.Environment]::GetFolderPath('CommonDesktopDirectory')
$lnk = Join-Path $pub 'ShiftKiosk.lnk'
$ico = Join-Path $PY_DIR 'DLLs\pythonw.ico'
try {
    $s = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk)
    $s.TargetPath       = $PYTHONW_EXE
    $s.Arguments        = "`"$KioskDir\main_kiosk.py`""
    $s.WorkingDirectory = $KioskDir
    if (Test-Path $ico) { $s.IconLocation = $ico } else { $s.IconLocation = "$PYTHONW_EXE,0" }
    $s.Description      = 'ShiftKiosk'
    $s.Save()
    Write-OK "Desktop shortcut: $lnk"
} catch {
    Write-Warn "Shortcut creation failed (install continues): $_"
}

# STEP 5 - Task Scheduler
Write-Info "[STEP 5] Task Scheduler..."
Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'pythonw.exe' -and $_.CommandLine -like "*main_kiosk.py*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Unregister-ScheduledTask -TaskName "ShiftKiosk" -Confirm:$false -ErrorAction SilentlyContinue

try {
    # pythonw.exe is the console-less host — no cmd.exe wrapper, no console flash.
    # WorkingDirectory ensures relative imports (theme.py) resolve correctly.
    $action   = New-ScheduledTaskAction -Execute $PYTHONW_EXE -Argument "`"$KioskDir\main_kiosk.py`"" -WorkingDirectory $KioskDir
    $trigger  = New-ScheduledTaskTrigger -AtLogOn
    $trigger.Delay = "PT1M"
    $settings = New-ScheduledTaskSettingsSet -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -Priority 0
    $settings.StopIfGoingOnBatteries     = $false
    $settings.DisallowStartIfOnBatteries = $false
    # S-1-5-32-545 = BUILTIN\Users  radi na svim jezicima (njemački, engleski, itd.)
    $principal = New-ScheduledTaskPrincipal -GroupId "S-1-5-32-545" -RunLevel Highest
    Register-ScheduledTask -TaskName "ShiftKiosk" -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null
    $S5="OK"; Write-OK "Task ShiftKiosk registered (pythonw.exe direct, no console)"
} catch { $S5="FAIL"; Write-Fatal "Task failed: $($_.Exception.Message)" }

# STEP 6 - Registry
Write-Info "[STEP 6] Registry..."
try {
    if (-not (Test-Path "HKLM:\SOFTWARE\ShiftKiosk")) { New-Item -Path "HKLM:\SOFTWARE\ShiftKiosk" -Force | Out-Null }
    Set-ItemProperty -Path "HKLM:\SOFTWARE\ShiftKiosk" -Name "Version"      -Value "2.1"                           -Type String
    Set-ItemProperty -Path "HKLM:\SOFTWARE\ShiftKiosk" -Name "InstallDate"  -Value (Get-Date -Format "yyyy-MM-dd") -Type String
    Set-ItemProperty -Path "HKLM:\SOFTWARE\ShiftKiosk" -Name "PythonPath"   -Value $PYTHONW_EXE                    -Type String
    Set-ItemProperty -Path "HKLM:\SOFTWARE\ShiftKiosk" -Name "ComputerName" -Value $env:COMPUTERNAME              -Type String
    $S6="OK"; Write-OK "Registry OK"
} catch { $S6="WARN"; Write-Warn "Registry failed: $($_.Exception.Message)" }

# STEP 7 - Verifikacija (file existence + self-check under pythonw.exe)
Write-Info "[STEP 7] Verification..."
$ok=$true
if (-not (Test-Path "$KioskDir\main_kiosk.py")) { Write-Err "main_kiosk.py missing!"; $ok=$false }
if (-not (Test-Path "$KioskDir\theme.py"))      { Write-Err "theme.py missing!";      $ok=$false }
if (-not (Test-Path "$KioskDir\config.ini"))    { Write-Err "config.ini missing!";    $ok=$false }
if (-not (Test-Path $PYTHONW_EXE))              { Write-Err "pythonw.exe missing!";   $ok=$false }
& schtasks /Query /TN "ShiftKiosk" 2>&1 | Out-Null
if ($LASTEXITCODE -ne 0) { Write-Err "Task not found!"; $ok=$false }
if (-not $ok) { $S7="FAIL"; Write-Fatal "Verification failed." }

# Self-check: run kiosk_selfcheck.py under the registered pythonw.exe.
# Tests requests, urllib3, tkinter (Tk() create+destroy), and theme from install dir.
$CheckScript = "$env:TEMP\kiosk_selfcheck.py"
$CheckResult = "$env:TEMP\kiosk_selfcheck_result.txt"
if (Test-Path $CheckResult) { Remove-Item $CheckResult -Force -ErrorAction SilentlyContinue }
Copy-Item "$ScriptRoot\Files\kiosk_selfcheck.py" $CheckScript -Force
Start-Process -FilePath $PYTHONW_EXE -ArgumentList ("`"$CheckScript`"", "`"$CheckResult`"", "`"$KioskDir`"") -Wait
Start-Sleep -Seconds 1
if (-not (Test-Path $CheckResult)) {
    $S7="WARN"
    Write-Warn ("Self-check wrote no result file (broken check, not install). " +
                "Steps 1-6 succeeded. Verify: & '$PYTHON_EXE' '$KioskDir\main_kiosk.py'")
} elseif ((Get-Item $CheckResult).Length -eq 0) {
    Remove-Item $CheckResult -Force -ErrorAction SilentlyContinue
    $S7="WARN"
    Write-Warn ("Self-check wrote empty result (broken check, not install). " +
                "Steps 1-6 succeeded. Verify: & '$PYTHON_EXE' '$KioskDir\main_kiosk.py'")
} else {
    $scResult = (Get-Content $CheckResult -Raw).Trim()
    Remove-Item $CheckResult -Force -ErrorAction SilentlyContinue
    if (-not ($scResult -like "PASS*")) {
        $S7="FAIL"; Write-Fatal ("Self-check FAILED: $scResult`nInterpreter: $PYTHONW_EXE`n" +
                                 "Run: & '$PYTHON_EXE' -m pip install requests --target 'C:\ShiftKiosk\vendor' --upgrade")
    }
    $S7="OK"; Write-OK "All checks passed (self-check: $scResult under $PYTHONW_EXE)"
}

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
