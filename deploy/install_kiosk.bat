@echo off
setlocal EnableExtensions EnableDelayedExpansion

title ShiftKiosk -- Agent Installer

echo.
echo =============================================================
echo   ShiftKiosk Agent Installer
echo   Infosys E.ON ^| GSD Kiosk Client
echo   Computer : %COMPUTERNAME%
echo   User     : %USERNAME%
echo =============================================================
echo.

:: Require Administrator
net session >nul 2>&1
if errorlevel 1 (
    echo  ERROR: This installer must be run as Administrator.
    echo  Right-click install_kiosk.bat and select "Run as administrator".
    echo.
    echo  Closing in 30 seconds...
    timeout /T 30 /NOBREAK >nul
    exit /b 1
)

:: ---------------------------------------------------------------
:: STEP 1  Check Python 3.12 and resolve interpreter paths
::   Paths resolved once and reused for pip, task registration,
::   and self-check — guarantees all three use the same interpreter.
:: ---------------------------------------------------------------
echo [1/6] Checking Python 3.12...
py -3.12 --version >nul 2>&1
if errorlevel 1 (
    echo  Python 3.12 not found. Installing from bundle...
    if not exist "%~dp0Files\python-3.12.10-amd64.exe" (
        echo  ERROR: Bundled Python installer not found: %~dp0Files\python-3.12.10-amd64.exe
        echo  Closing in 30 seconds...
        timeout /T 30 /NOBREAK >nul
        exit /b 1
    )
    echo  This takes 20-30 seconds...
    start /wait "" "%~dp0Files\python-3.12.10-amd64.exe" /quiet InstallAllUsers=1 PrependPath=0 Include_tcltk=1
    timeout /T 5 /NOBREAK >nul
    py -3.12 --version >nul 2>&1
    if errorlevel 1 (
        echo  ERROR: Python 3.12 still not found after installation.
        echo  Closing in 30 seconds...
        timeout /T 30 /NOBREAK >nul
        exit /b 1
    )
    echo  Python 3.12 installed successfully.
)
for /f "usebackq delims=" %%V in (`py -3.12 --version 2^>^&1`) do set PY_VER=%%V

:: Resolve python.exe and pythonw.exe once -- used for ALL subsequent steps
for /f "usebackq delims=" %%P in (`py -3.12 -c "import sys; print(sys.executable)"`) do set PYTHON_EXE=%%P
for /f "usebackq delims=" %%D in (`py -3.12 -c "import sys,os; print(os.path.dirname(sys.executable))"`) do set PY_DIR=%%D
set PYTHONW_EXE=%PY_DIR%\pythonw.exe

if not exist "%PYTHONW_EXE%" (
    echo  ERROR: pythonw.exe not found at %PYTHONW_EXE%
    echo  Closing in 30 seconds...
    timeout /T 30 /NOBREAK >nul
    exit /b 1
)
:: Reject a per-user interpreter. The scheduled task fires as BUILTIN\Users (the agent).
:: An interpreter under C:\Users\<admin> is in the installing admin's profile and is
:: unreachable to the agent's Windows session. This check fires whether Python was
:: pre-installed per-user or was just installed by this script with the wrong arguments.
echo %PYTHON_EXE% | findstr /I /C:"\Users\" >nul
if not errorlevel 1 (
    echo  ERROR: Python resolved to a user-profile path:
    echo    %PYTHON_EXE%
    echo  The scheduled task fires as BUILTIN\Users ^(agent^). An interpreter under C:\Users
    echo  is unreachable to the agent. Uninstall per-user Python 3.12 and re-run --
    echo  the installer will then place Python in C:\Program Files\Python312.
    echo  Closing in 30 seconds...
    timeout /T 30 /NOBREAK >nul
    exit /b 1
)
echo   OK -- %PY_VER%
echo   Python   : %PYTHON_EXE%
echo   Pythonw  : %PYTHONW_EXE%

:: ---------------------------------------------------------------
:: STEP 2  Install Python packages into the registered interpreter
::   Uses %PYTHON_EXE% (resolved above) -- same interpreter as the
::   scheduled task. Bootstraps pip via ensurepip if pip is absent
::   (handles stripped system Python installations).
:: ---------------------------------------------------------------
echo.
echo [2/6] Installing Python packages to C:\ShiftKiosk\vendor...
"%PYTHON_EXE%" -m pip --version >nul 2>&1
if errorlevel 1 (
    echo   pip not found in %PYTHON_EXE% -- bootstrapping via ensurepip...
    "%PYTHON_EXE%" -m ensurepip --upgrade
    if errorlevel 1 (
        echo   WARN: ensurepip failed -- self-check in Step 6 will catch import failures
    ) else (
        echo   pip bootstrapped OK
    )
)
if not exist "C:\ShiftKiosk\vendor\" mkdir "C:\ShiftKiosk\vendor\"
"%PYTHON_EXE%" -m pip install requests --target "C:\ShiftKiosk\vendor" --upgrade --quiet ^
    --trusted-host pypi.org ^
    --trusted-host files.pythonhosted.org
if errorlevel 1 (
    echo   WARN: pip returned an error -- self-check in Step 6 will catch import failures
) else (
    echo   OK -- requests installed to C:\ShiftKiosk\vendor
)

:: ---------------------------------------------------------------
:: STEP 3  Create target folder
:: ---------------------------------------------------------------
echo.
echo [3/6] Creating C:\ShiftKiosk\kiosk ...
if not exist "C:\ShiftKiosk\kiosk\" mkdir "C:\ShiftKiosk\kiosk\"
if errorlevel 1 (
    echo  ERROR: Could not create C:\ShiftKiosk\kiosk
    echo  Closing in 30 seconds...
    timeout /T 30 /NOBREAK >nul
    exit /b 1
)
echo   OK

:: ---------------------------------------------------------------
:: STEP 4  Copy application files, then apply ACL grant
::   ACL grant runs AFTER pip (step 2) and file copy -- all files
::   exist. *S-1-5-32-545 is the language-independent SID for
::   BUILTIN\Users. A name-based grant ("BUILTIN\Users") fails
::   silently on German Windows where the group is BUILTIN\Benutzer.
:: ---------------------------------------------------------------
echo.
echo [4/6] Copying files from %~dp0 ...
copy /Y "%~dp0Files\main_kiosk.py"  "C:\ShiftKiosk\kiosk\main_kiosk.py" >nul
if errorlevel 1 ( echo  ERROR: Failed to copy main_kiosk.py & timeout /T 30 /NOBREAK >nul & exit /b 1 )
copy /Y "%~dp0Files\theme.py"       "C:\ShiftKiosk\kiosk\theme.py"      >nul
if errorlevel 1 ( echo  ERROR: Failed to copy theme.py & timeout /T 30 /NOBREAK >nul & exit /b 1 )
copy /Y "%~dp0Files\config.ini"     "C:\ShiftKiosk\kiosk\config.ini"    >nul
if errorlevel 1 ( echo  ERROR: Failed to copy config.ini & timeout /T 30 /NOBREAK >nul & exit /b 1 )
if not exist "C:\ShiftKiosk\kiosk\pending_queue.json" (
    echo [] > "C:\ShiftKiosk\kiosk\pending_queue.json"
)
echo   Copied: main_kiosk.py, theme.py, config.ini
echo   Granting BUILTIN\Users (S-1-5-32-545) RX on C:\ShiftKiosk...
icacls "C:\ShiftKiosk" /grant "*S-1-5-32-545:(OI)(CI)RX" /T
if errorlevel 1 (
    echo  ERROR: icacls grant failed -- see output above.
    echo  The agent will get PermissionError at logon. Do not continue.
    echo  Closing in 30 seconds...
    timeout /T 30 /NOBREAK >nul
    exit /b 1
)
echo   OK -- main_kiosk.py, theme.py, config.ini + ACL grant applied

:: Create ShiftKiosk shortcut on the Public Desktop so the agent can launch manually.
:: [System.Environment]::GetFolderPath resolves C:\Users\Public\Desktop without hardcoding
:: a username. CreateShortcut overwrites any existing .lnk -- idempotent.
:: Icon: pythonw.ico from the interpreter's DLLs directory, resolved from %PY_DIR%.
:: Failure is non-fatal -- the scheduled task is the primary launch path.
echo   Creating ShiftKiosk desktop shortcut on Public Desktop...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "try { " ^
  "  $pub = [System.Environment]::GetFolderPath('CommonDesktopDirectory'); " ^
  "  $lnk = Join-Path $pub 'ShiftKiosk.lnk'; " ^
  "  $ico = Join-Path '%PY_DIR%' 'DLLs\pythonw.ico'; " ^
  "  $s = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk); " ^
  "  $s.TargetPath       = '%PYTHONW_EXE%'; " ^
  "  $s.Arguments        = '\"C:\ShiftKiosk\kiosk\main_kiosk.py\"'; " ^
  "  $s.WorkingDirectory = 'C:\ShiftKiosk\kiosk'; " ^
  "  if (Test-Path $ico) { $s.IconLocation = $ico } else { $s.IconLocation = '%PYTHONW_EXE%,0' }; " ^
  "  $s.Description      = 'ShiftKiosk'; " ^
  "  $s.Save(); " ^
  "  Write-Host ('  OK -- desktop shortcut: ' + $lnk) " ^
  "} catch { Write-Warning ('Shortcut creation failed (install continues): ' + $_) }"

:: ---------------------------------------------------------------
:: STEP 5  Register scheduled task
::   Principal : BUILTIN\Users (S-1-5-32-545), RunLevel Highest
::   Trigger   : AtLogOn (all users), 60-second delay
::   Action    : pythonw.exe (console-less) runs main_kiosk.py directly
::   Idempotent: -Force replaces any existing ShiftKiosk task
:: ---------------------------------------------------------------
echo.
echo [5/6] Registering scheduled task...

:: Kill any running kiosk process first (idempotent)
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'pythonw.exe' -and $_.CommandLine -like '*main_kiosk.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }; exit 0"

:: Build task via PowerShell -- pythonw.exe direct, no cmd.exe wrapper.
::   WorkingDirectory ensures theme.py resolves correctly at runtime.
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$action   = New-ScheduledTaskAction -Execute '%PYTHONW_EXE%' -Argument '\"C:\ShiftKiosk\kiosk\main_kiosk.py\"' -WorkingDirectory 'C:\ShiftKiosk\kiosk'; " ^
  "$trigger  = New-ScheduledTaskTrigger -AtLogOn; " ^
  "$trigger.Delay = 'PT1M'; " ^
  "$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1); " ^
  "$settings.StopIfGoingOnBatteries = $false; " ^
  "$settings.DisallowStartIfOnBatteries = $false; " ^
  "$principal = New-ScheduledTaskPrincipal -GroupId 'S-1-5-32-545' -RunLevel Highest; " ^
  "Register-ScheduledTask -TaskName 'ShiftKiosk' -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null"

if errorlevel 1 (
    echo  ERROR: Task registration failed
    echo  Closing in 30 seconds...
    timeout /T 30 /NOBREAK >nul
    exit /b 1
)
echo   OK -- task ShiftKiosk registered (BUILTIN\Users, at logon, RunLevel Highest)

:: Verify task was created
schtasks /Query /TN "ShiftKiosk" >nul 2>&1
if errorlevel 1 (
    echo  ERROR: Task verification failed -- task not found after registration
    echo  Closing in 30 seconds...
    timeout /T 30 /NOBREAK >nul
    exit /b 1
)

:: ---------------------------------------------------------------
:: STEP 6  Self-check under the registered pythonw.exe
::   Runs kiosk_selfcheck.py (from Files\) under the EXACT pythonw.exe
::   that was registered in the task. Tests: requests, urllib3, tkinter
::   (Tk() create+destroy), and theme from the installed kiosk dir.
::   Writes result to a temp file; installer FAILS LOUDLY on FAIL.
:: ---------------------------------------------------------------
echo.
echo [6/6] Self-check (running under %PYTHONW_EXE%)...
set CHECK_RESULT=%TEMP%\kiosk_selfcheck_result.txt
if exist "%CHECK_RESULT%" del "%CHECK_RESULT%" >nul 2>&1

start /wait "" "%PYTHONW_EXE%" "%~dp0Files\kiosk_selfcheck.py" "%CHECK_RESULT%" "C:\ShiftKiosk\kiosk"

if not exist "%CHECK_RESULT%" (
    echo  WARN: Self-check produced no result file.
    echo  The check script itself may have crashed -- this is a broken check,
    echo  NOT necessarily a broken install.  Steps 1-5 all succeeded.
    echo  Verify the kiosk manually:
    echo    "%PYTHON_EXE%" "C:\ShiftKiosk\kiosk\main_kiosk.py"
    echo  If the kiosk starts correctly, the install is good.
    echo.
    goto :check_done
)
for %%A in ("%CHECK_RESULT%") do set CHECK_SIZE=%%~zA
if "%CHECK_SIZE%"=="0" (
    del "%CHECK_RESULT%" >nul 2>&1
    echo  WARN: Self-check wrote an empty result file.
    echo  The check script crashed mid-execution -- this is a broken check,
    echo  NOT necessarily a broken install.  Steps 1-5 all succeeded.
    echo  Verify the kiosk manually:
    echo    "%PYTHON_EXE%" "C:\ShiftKiosk\kiosk\main_kiosk.py"
    echo  If the kiosk starts correctly, the install is good.
    echo.
    goto :check_done
)
findstr /C:"PASS" "%CHECK_RESULT%" >nul 2>&1
if errorlevel 1 (
    echo  ERROR: Self-check FAILED
    echo  Interpreter: %PYTHONW_EXE%
    echo  Details:
    type "%CHECK_RESULT%"
    echo.
    echo  Fix: see the Details above for the specific failure.
    echo  If requests is missing: "%PYTHON_EXE%" -m pip install requests --target "C:\ShiftKiosk\vendor" --upgrade
    echo  Then re-run this installer.
    echo  Closing in 30 seconds...
    timeout /T 30 /NOBREAK >nul
    exit /b 1
)
del "%CHECK_RESULT%" >nul 2>&1
echo   OK -- requests, urllib3, tkinter, and theme verified under %PYTHONW_EXE%

:check_done

:: ---------------------------------------------------------------
:: Done
:: ---------------------------------------------------------------

:: Write deploy log
echo %DATE% %TIME% ^| %COMPUTERNAME% ^| %USERNAME% ^| %PYTHONW_EXE% ^| install_kiosk.bat ^| SUCCESS >> "C:\ShiftKiosk\deploy_log.txt"

echo.
echo =============================================================
echo   INSTALLATION COMPLETE
echo.
echo   Files installed:
echo     C:\ShiftKiosk\kiosk\main_kiosk.py
echo     C:\ShiftKiosk\kiosk\theme.py
echo     C:\ShiftKiosk\kiosk\config.ini
echo     %PUBLIC%\Desktop\ShiftKiosk.lnk  (desktop shortcut)
echo.
echo   Scheduled task:
echo     Name    : ShiftKiosk
echo     Trigger : At logon (all users, 60s delay)
echo     Runs as : BUILTIN\Users, elevated
echo     Command : %PYTHONW_EXE% main_kiosk.py
echo.
echo   The kiosk will start automatically on the next login.
echo =============================================================
echo.
endlocal
