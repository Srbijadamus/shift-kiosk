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
    pause
    exit /b 1
)

:: ---------------------------------------------------------------
:: STEP 1  Check Python 3.12
:: ---------------------------------------------------------------
echo [1/5] Checking Python 3.12...
py -3.12 --version >nul 2>&1
if errorlevel 1 (
    echo.
    echo  ERROR: Python 3.12 not found.
    echo.
    echo  Please install Python 3.12:
    echo    1. Locate python-3.12.10-amd64.exe in the SupportFiles folder
    echo       (or download from https://www.python.org/downloads/)
    echo    2. Run the installer -- keep default settings
    echo    3. Re-run this script after installation completes
    echo.
    pause
    exit /b 1
)
for /f "usebackq delims=" %%V in (`py -3.12 --version 2^>^&1`) do set PY_VER=%%V
echo   OK -- %PY_VER%

:: ---------------------------------------------------------------
:: STEP 2  Install Python packages
:: ---------------------------------------------------------------
echo.
echo [2/5] Installing Python packages...
if exist "%~dp0install_requirements.bat" (
    call "%~dp0install_requirements.bat"
) else (
    py -3.12 -m pip install requests --quiet ^
        --trusted-host pypi.org ^
        --trusted-host files.pythonhosted.org
    if errorlevel 1 (
        echo   WARN: pip returned an error -- continuing anyway
    ) else (
        echo   OK
    )
)

:: ---------------------------------------------------------------
:: STEP 3  Create target folder
:: ---------------------------------------------------------------
echo.
echo [3/5] Creating C:\ShiftKiosk\kiosk ...
if not exist "C:\ShiftKiosk\kiosk\" mkdir "C:\ShiftKiosk\kiosk\"
if errorlevel 1 (
    echo  ERROR: Could not create C:\ShiftKiosk\kiosk
    pause
    exit /b 1
)
echo   OK

:: ---------------------------------------------------------------
:: STEP 4  Copy application files
:: ---------------------------------------------------------------
echo.
echo [4/5] Copying files from %~dp0 ...
copy /Y "%~dp0main_kiosk.py" "C:\ShiftKiosk\kiosk\main_kiosk.py" >nul
if errorlevel 1 ( echo  ERROR: Failed to copy main_kiosk.py & pause & exit /b 1 )
copy /Y "%~dp0config.ini"    "C:\ShiftKiosk\kiosk\config.ini"    >nul
if errorlevel 1 ( echo  ERROR: Failed to copy config.ini & pause & exit /b 1 )
if not exist "C:\ShiftKiosk\kiosk\pending_queue.json" (
    echo [] > "C:\ShiftKiosk\kiosk\pending_queue.json"
)
echo   OK -- main_kiosk.py, config.ini

:: ---------------------------------------------------------------
:: STEP 5  Register scheduled task
::   Principal : BUILTIN\Users (S-1-5-32-545), RunLevel Highest
::   Trigger   : AtLogOn (all users), 60-second delay
::   Action    : cmd.exe /c sets TCL/TK env vars then launches python
::   Idempotent: -Force replaces any existing ShiftKiosk task
:: ---------------------------------------------------------------
echo.
echo [5/5] Registering scheduled task...

:: Resolve python.exe from the launcher so the path is correct for this machine
for /f "usebackq delims=" %%P in (`py -3.12 -c "import sys; print(sys.executable)"`) do set PYTHON_EXE=%%P
echo   Python  : %PYTHON_EXE%

:: Derive TCL/TK paths relative to python.exe install root (matches Deploy-Application.ps1 logic)
for /f "usebackq delims=" %%D in (`py -3.12 -c "import sys,os; print(os.path.dirname(sys.executable))"`) do set PY_DIR=%%D
set TCL_LIB=%PY_DIR%\tcl\tcl8.6
set TK_LIB=%PY_DIR%\tcl\tk8.6
echo   TCL_LIB : %TCL_LIB%
echo   TK_LIB  : %TK_LIB%

:: Kill any running kiosk process first (idempotent)
wmic process where "commandline like '%%main_kiosk.py%%'" delete >nul 2>&1

:: Build task via PowerShell to support BUILTIN\Users group principal + RunLevel Highest
::   This replicates the exact registration from Deploy-Application.ps1 step 5
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$cmdArg = '/c set TCL_LIBRARY=%TCL_LIB% && set TK_LIBRARY=%TK_LIB% && \"%PYTHON_EXE%\" \"C:\ShiftKiosk\kiosk\main_kiosk.py\"'; " ^
  "$action   = New-ScheduledTaskAction -Execute 'cmd.exe' -Argument $cmdArg; " ^
  "$trigger  = New-ScheduledTaskTrigger -AtLogOn; " ^
  "$trigger.Delay = 'PT1M'; " ^
  "$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1); " ^
  "$settings.StopIfGoingOnBatteries = $false; " ^
  "$settings.DisallowStartIfOnBatteries = $false; " ^
  "$principal = New-ScheduledTaskPrincipal -GroupId 'S-1-5-32-545' -RunLevel Highest; " ^
  "Register-ScheduledTask -TaskName 'ShiftKiosk' -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null"

if errorlevel 1 (
    echo  ERROR: Task registration failed
    pause
    exit /b 1
)
echo   OK -- task ShiftKiosk registered (BUILTIN\Users, at logon, RunLevel Highest)

:: ---------------------------------------------------------------
:: Verify
:: ---------------------------------------------------------------
schtasks /Query /TN "ShiftKiosk" >nul 2>&1
if errorlevel 1 (
    echo  ERROR: Task verification failed -- task not found after registration
    pause
    exit /b 1
)

:: ---------------------------------------------------------------
:: Done
:: ---------------------------------------------------------------
echo.
echo =============================================================
echo   INSTALLATION COMPLETE
echo.
echo   Files installed:
echo     C:\ShiftKiosk\kiosk\main_kiosk.py
echo     C:\ShiftKiosk\kiosk\config.ini
echo.
echo   Scheduled task:
echo     Name    : ShiftKiosk
echo     Trigger : At logon (all users, 60s delay)
echo     Runs as : BUILTIN\Users, elevated
echo     Command : cmd.exe /c [env] %PYTHON_EXE% main_kiosk.py
echo.
echo   The kiosk will start automatically on the next login.
echo =============================================================
echo.
pause
endlocal
