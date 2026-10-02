@echo off
setlocal EnableExtensions EnableDelayedExpansion

:: ===========================================================================
::  ShiftKiosk NG installer
::
::  INSTALLS SIDE BY SIDE. It writes only to C:\ShiftKioskNG and registers two
::  NEW scheduled tasks. It does not touch C:\ShiftKiosk, the `ShiftKiosk` task
::  or anything the old kiosk uses, so the old client keeps starting exactly as
::  it does today and you can roll back by simply uninstalling this one.
::
::  Idempotent: safe to re-run. Requires Administrator.
::
::  Usage:
::     install_kiosk_ng.bat <path-to-device.token.json>
::
::  The token file is issued per machine by the server:
::     python tools\admin_cli.py device enroll --hostname <HOST> --out <HOST>.token.json
:: ===========================================================================

title ShiftKiosk NG Installer

set "NG_DIR=C:\ShiftKioskNG"
set "OLD_DIR=C:\ShiftKiosk"
set "VENDOR_DIR=C:\ShiftKiosk\vendor"
set "SRC=%~dp0"
set "PYTHONW=C:\Program Files\Python312\pythonw.exe"
set "PYTHON=C:\Program Files\Python312\python.exe"
set "TOKEN_SRC=%~1"
set "LOG=%NG_DIR%\install.log"

echo.
echo =============================================================
echo   ShiftKiosk NG Installer   ^|  side-by-side, non-destructive
echo   Computer : %COMPUTERNAME%
echo   User     : %USERNAME%
echo =============================================================
echo.

net session >nul 2>&1
if errorlevel 1 call :fail "Run as Administrator (right-click, 'Run as administrator')."

if "%TOKEN_SRC%"=="" call :fail "No enrollment token given. Usage: install_kiosk_ng.bat <device.token.json>"
if not exist "%TOKEN_SRC%" call :fail "Enrollment token not found: %TOKEN_SRC%"

:: --- [1/6] Python -----------------------------------------------------------
echo [1/6] Checking Python 3.12...
if not exist "%PYTHONW%" call :fail "pythonw.exe not found at %PYTHONW%. Install the old kiosk prerequisites first, or install Python 3.12 machine-wide."
echo   OK -- %PYTHONW%

:: --- [2/6] Folders ----------------------------------------------------------
echo [2/6] Creating %NG_DIR% ...
if not exist "%NG_DIR%" mkdir "%NG_DIR%" || call :fail "Could not create %NG_DIR%"
echo   OK

:: --- [3/6] Files ------------------------------------------------------------
echo [3/6] Copying application files...
for %%F in (main_kiosk.py broker.py ngtransport.py theme.py config.ini) do (
    if not exist "%SRC%%%F" call :fail "Missing source file: %SRC%%%F"
    copy /Y "%SRC%%%F" "%NG_DIR%\%%F" >nul || call :fail "Copy failed: %%F"
)
if not exist "%NG_DIR%\broker_queue.json" echo [] > "%NG_DIR%\broker_queue.json"
echo   OK -- main_kiosk.py, broker.py, ngtransport.py, theme.py, config.ini

:: --- [4/6] ACLs -------------------------------------------------------------
:: The folder must be readable by the agent (the UI runs as the agent).
:: The DEVICE TOKEN must NOT be: it is restricted to SYSTEM + Administrators,
:: which is the entire point of the broker.
echo [4/6] Applying ACLs and installing the device token...
icacls "%NG_DIR%" /inheritance:r /grant:r "*S-1-5-18:(OI)(CI)(F)" /grant:r "*S-1-5-32-544:(OI)(CI)(F)" /grant:r "*S-1-5-32-545:(OI)(CI)(RX)" >nul || call :fail "icacls on %NG_DIR% failed"
copy /Y "%TOKEN_SRC%" "%NG_DIR%\device.token.json" >nul || call :fail "Could not install the device token"
icacls "%NG_DIR%\device.token.json" /inheritance:r /grant:r "*S-1-5-18:(F)" /grant:r "*S-1-5-32-544:(F)" >nul || call :fail "icacls on the device token failed"
echo   OK -- folder: Users RX ^| token: SYSTEM + Administrators only

:: --- [5/6] Scheduled tasks --------------------------------------------------
:: Two tasks, both NEW names. The old `ShiftKiosk` task is never touched.
echo [5/6] Registering scheduled tasks...
schtasks /Query /TN "ShiftKioskNG-Broker" >nul 2>&1 && schtasks /Delete /TN "ShiftKioskNG-Broker" /F >nul 2>&1
schtasks /Query /TN "ShiftKioskNG-UI" >nul 2>&1 && schtasks /Delete /TN "ShiftKioskNG-UI" /F >nul 2>&1

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ErrorActionPreference='Stop';" ^
  "$pw='%PYTHONW%'; $dir='%NG_DIR%';" ^
  "$a=New-ScheduledTaskAction -Execute $pw -Argument ('\"'+$dir+'\broker.py\"') -WorkingDirectory $dir;" ^
  "$t=New-ScheduledTaskTrigger -AtStartup;" ^
  "$s=New-ScheduledTaskSettingsSet -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew;" ^
  "$s.StopIfGoingOnBatteries=$false; $s.DisallowStartIfOnBatteries=$false;" ^
  "$p=New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest;" ^
  "Register-ScheduledTask -TaskName 'ShiftKioskNG-Broker' -Action $a -Trigger $t -Settings $s -Principal $p -Force | Out-Null;" ^
  "$a2=New-ScheduledTaskAction -Execute $pw -Argument ('\"'+$dir+'\main_kiosk.py\"') -WorkingDirectory $dir;" ^
  "$t2=New-ScheduledTaskTrigger -AtLogOn; $t2.Delay='PT1M';" ^
  "$s2=New-ScheduledTaskSettingsSet -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew;" ^
  "$s2.StopIfGoingOnBatteries=$false; $s2.DisallowStartIfOnBatteries=$false;" ^
  "$p2=New-ScheduledTaskPrincipal -GroupId 'S-1-5-32-545' -RunLevel Highest;" ^
  "Register-ScheduledTask -TaskName 'ShiftKioskNG-UI' -Action $a2 -Trigger $t2 -Settings $s2 -Principal $p2 -Force | Out-Null"
if errorlevel 1 call :fail "Task registration failed"

schtasks /Query /TN "ShiftKioskNG-Broker" >nul 2>&1 || call :fail "Broker task missing after registration"
schtasks /Query /TN "ShiftKioskNG-UI"     >nul 2>&1 || call :fail "UI task missing after registration"
echo   OK -- ShiftKioskNG-Broker (SYSTEM, at startup) + ShiftKioskNG-UI (Users, at logon)

:: --- [6/6] Start the broker and self-check ----------------------------------
echo [6/6] Starting the broker and running the self-check...
schtasks /Run /TN "ShiftKioskNG-Broker" >nul 2>&1
timeout /t 5 /nobreak >nul

"%PYTHON%" -c "import sys; sys.path.insert(0, r'%NG_DIR%'); import ngtransport as t; d=t.diagnostics(); print('   broker:', d.get('broker'), '| mode:', d.get('mode'), '| identity:', d.get('identity')); sys.exit(0 if d.get('broker') else 1)"
if errorlevel 1 (
    echo   WARNING: the broker did not answer. The client will still work on the
    echo            legacy credential. Check %NG_DIR%\broker.log
) else (
    echo   OK -- broker answered
)

echo.
echo =============================================================
echo   DONE. The OLD kiosk is untouched and still starts as before.
echo.
echo   Installed : %NG_DIR%
echo   Tasks     : ShiftKioskNG-Broker, ShiftKioskNG-UI
echo   Logs      : %NG_DIR%\broker.log, %NG_DIR%\kiosk.log
echo.
echo   NOW DELETE YOUR COPY OF THE ENROLLMENT TOKEN:
echo       del "%TOKEN_SRC%"
echo.
echo   To roll back completely:  uninstall_kiosk_ng.bat
echo =============================================================
echo.
exit /b 0

:fail
echo.
echo   INSTALL FAILED: %~1
echo.
exit /b 1
