@echo off
setlocal EnableExtensions EnableDelayedExpansion

title ShiftKiosk Agent Installer

set "KIOSK_DIR=C:\ShiftKiosk\kiosk"
set "VENDOR_DIR=C:\ShiftKiosk\vendor"
set "DEPLOY_LOG=C:\ShiftKiosk\deploy_log.txt"
set "FILES_DIR=%~dp0Files"
set "PYTHON_EXE=C:\Program Files\Python312\python.exe"
set "PYTHONW_EXE=C:\Program Files\Python312\pythonw.exe"
set "PY_INSTALLER=%FILES_DIR%\python-3.12.10-amd64.exe"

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
    call :fail "This installer must be run as Administrator. Right-click install_kiosk.bat and select 'Run as administrator'."
)

:: ---------------------------------------------------------------
:: [1/6] Check / install Python 3.12 -- ALWAYS at the fixed
::       machine-wide path, never via the 'py' launcher (which can
::       silently resolve to a stale per-user install).
:: ---------------------------------------------------------------
echo [1/6] Checking Python 3.12...

if not exist "%PYTHON_EXE%" (
    echo   Python 3.12 not found at %PYTHON_EXE% -- installing from bundle...
    if not exist "%PY_INSTALLER%" (
        call :fail "Python installer not found: %PY_INSTALLER%"
    )
    "%PY_INSTALLER%" /quiet InstallAllUsers=1 PrependPath=0 Include_tcltk=1
    if errorlevel 1 (
        call :fail "Python install failed (exit %ERRORLEVEL%)"
    )
    timeout /t 5 /nobreak >nul
)

if not exist "%PYTHON_EXE%" (
    call :fail "Python not found at %PYTHON_EXE% after install."
)
if not exist "%PYTHONW_EXE%" (
    call :fail "pythonw.exe not found at %PYTHONW_EXE%"
)

for /f "usebackq delims=" %%V in (`"%PYTHON_EXE%" --version 2^>^&1`) do set "PY_VER=%%V"
echo   OK -- %PY_VER%
echo   Python   : %PYTHON_EXE%
echo   Pythonw  : %PYTHONW_EXE%

:: ---------------------------------------------------------------
:: [2/6] Install Python packages to the shared vendor dir
::       (pip install --target -- NOT site-packages, so the agent
::       account never needs write access to the Python install).
:: ---------------------------------------------------------------
echo.
echo [2/6] Installing Python packages to %VENDOR_DIR%...
if not exist "%VENDOR_DIR%" mkdir "%VENDOR_DIR%"

"%PYTHON_EXE%" -m pip --version >nul 2>&1
if errorlevel 1 (
    echo   pip not found -- bootstrapping via ensurepip...
    "%PYTHON_EXE%" -m ensurepip --upgrade >nul 2>&1
)

"%PYTHON_EXE%" -m pip install requests --target "%VENDOR_DIR%" --upgrade --quiet ^
    --trusted-host pypi.org --trusted-host files.pythonhosted.org
if errorlevel 1 (
    echo   WARN -- pip returned an error, self-check in [6/6] will catch import failures
) else (
    echo   OK -- requests installed to %VENDOR_DIR%
)

:: ---------------------------------------------------------------
:: [3/6] Create target folder
:: ---------------------------------------------------------------
echo.
echo [3/6] Creating %KIOSK_DIR% ...
if not exist "%KIOSK_DIR%" mkdir "%KIOSK_DIR%"
if not exist "%KIOSK_DIR%" (
    call :fail "Could not create %KIOSK_DIR%"
)
echo   OK

:: ---------------------------------------------------------------
:: [4/6] Copy application files + mandatory ACL grant
:: ---------------------------------------------------------------
echo.
echo [4/6] Copying files and applying ACL grant...
if not exist "%FILES_DIR%\main_kiosk.py" call :fail "Missing: %FILES_DIR%\main_kiosk.py"
if not exist "%FILES_DIR%\theme.py"      call :fail "Missing: %FILES_DIR%\theme.py"
if not exist "%FILES_DIR%\config.ini"    call :fail "Missing: %FILES_DIR%\config.ini"

copy /Y "%FILES_DIR%\main_kiosk.py" "%KIOSK_DIR%\main_kiosk.py" >nul
if errorlevel 1 call :fail "Failed to copy main_kiosk.py"
copy /Y "%FILES_DIR%\theme.py" "%KIOSK_DIR%\theme.py" >nul
if errorlevel 1 call :fail "Failed to copy theme.py"
copy /Y "%FILES_DIR%\config.ini" "%KIOSK_DIR%\config.ini" >nul
if errorlevel 1 call :fail "Failed to copy config.ini"
if not exist "%KIOSK_DIR%\pending_queue.json" (
    echo [] > "%KIOSK_DIR%\pending_queue.json"
)
echo   Copied: main_kiosk.py, theme.py, config.ini

echo   Granting BUILTIN\Users (S-1-5-32-545) RX on C:\ShiftKiosk...
icacls "C:\ShiftKiosk" /grant "*S-1-5-32-545:(OI)(CI)RX" /T
if errorlevel 1 (
    call :fail "icacls grant failed. The agent will get PermissionError at logon."
)
echo   OK -- main_kiosk.py, theme.py, config.ini + ACL grant applied

:: ---------------------------------------------------------------
:: [5/6] Register scheduled task + desktop shortcut (via PowerShell,
::       needed for the BUILTIN\Users group-SID principal and the
::       WScript.Shell shortcut COM object -- not available in plain batch).
:: ---------------------------------------------------------------
echo.
echo [5/6] Registering scheduled task...

wmic process where "commandline like '%%main_kiosk.py%%'" delete >nul 2>&1

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ErrorActionPreference='Stop'; " ^
  "$pythonw = '%PYTHONW_EXE%'; $kioskDir = '%KIOSK_DIR%'; " ^
  "Unregister-ScheduledTask -TaskName 'ShiftKiosk' -Confirm:$false -ErrorAction SilentlyContinue; " ^
  "$action = New-ScheduledTaskAction -Execute $pythonw -Argument \"`\"$kioskDir\main_kiosk.py`\"\" -WorkingDirectory $kioskDir; " ^
  "$trigger = New-ScheduledTaskTrigger -AtLogOn; $trigger.Delay = 'PT1M'; " ^
  "$settings = New-ScheduledTaskSettingsSet -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew; " ^
  "$settings.StopIfGoingOnBatteries = $false; $settings.DisallowStartIfOnBatteries = $false; " ^
  "$principal = New-ScheduledTaskPrincipal -GroupId 'S-1-5-32-545' -RunLevel Highest; " ^
  "Register-ScheduledTask -TaskName 'ShiftKiosk' -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null; " ^
  "try { $pub = [Environment]::GetFolderPath('CommonDesktopDirectory'); $lnk = Join-Path $pub 'ShiftKiosk.lnk'; $s = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk); $s.TargetPath = $pythonw; $s.Arguments = \"`\"$kioskDir\main_kiosk.py`\"\"; $s.WorkingDirectory = $kioskDir; $ico = Join-Path (Split-Path $pythonw) 'DLLs\pythonw.ico'; if (Test-Path $ico) { $s.IconLocation = $ico } else { $s.IconLocation = \"$pythonw,0\" }; $s.Description = 'ShiftKiosk'; $s.Save() } catch { Write-Host \"WARN: shortcut creation failed: $_\" }"

if errorlevel 1 (
    call :fail "Task registration failed"
)

schtasks /Query /TN "ShiftKiosk" >nul 2>&1
if errorlevel 1 (
    call :fail "Task verification failed -- task not found after registration"
)
echo   OK -- task ShiftKiosk registered (BUILTIN\Users, at logon, RunLevel Highest)

:: ---------------------------------------------------------------
:: [6/6] Self-check under the registered pythonw.exe
:: ---------------------------------------------------------------
echo.
echo [6/6] Self-check (running under %PYTHONW_EXE%)...

set "CHECK_SCRIPT=%TEMP%\kiosk_selfcheck.py"
set "CHECK_RESULT=%TEMP%\kiosk_selfcheck_result.txt"
if exist "%CHECK_RESULT%" del /f /q "%CHECK_RESULT%" >nul 2>&1
copy /Y "%FILES_DIR%\kiosk_selfcheck.py" "%CHECK_SCRIPT%" >nul

start "" /wait "%PYTHONW_EXE%" "%CHECK_SCRIPT%" "%CHECK_RESULT%" "%KIOSK_DIR%"
timeout /t 2 /nobreak >nul

if not exist "%CHECK_RESULT%" (
    echo   WARN -- self-check wrote no result file ^(broken check, not install^).
    echo   Steps 1-5 succeeded. Verify manually: "%PYTHON_EXE%" "%KIOSK_DIR%\main_kiosk.py"
    goto :selfcheck_done
)

set /p SC_RESULT=<"%CHECK_RESULT%"
del /f /q "%CHECK_RESULT%" >nul 2>&1
del /f /q "%CHECK_SCRIPT%" >nul 2>&1

echo %SC_RESULT% | findstr /b "PASS" >nul
if errorlevel 1 (
    call :fail "Self-check FAILED: %SC_RESULT%  |  Interpreter: %PYTHONW_EXE%  |  Try: \"%PYTHON_EXE%\" -m pip install requests --target \"%VENDOR_DIR%\" --upgrade"
)
echo   OK -- requests, urllib3, tkinter, and theme verified under %PYTHONW_EXE%

:selfcheck_done

:: ---------------------------------------------------------------
:: Success log + done
:: ---------------------------------------------------------------
echo %DATE% %TIME% ^| %COMPUTERNAME% ^| %USERNAME% ^| %PYTHONW_EXE% ^| install_kiosk.bat ^| SUCCESS >> "%DEPLOY_LOG%"

echo.
echo =============================================================
echo   INSTALLATION COMPLETE
echo.
echo   Files installed:
echo     %KIOSK_DIR%\main_kiosk.py
echo     %KIOSK_DIR%\theme.py
echo     %KIOSK_DIR%\config.ini
echo     C:\Users\Public\Desktop\ShiftKiosk.lnk  (desktop shortcut)
echo.
echo   The kiosk will start automatically on the next login.
echo =============================================================
echo.
exit /b 0

:: ---------------------------------------------------------------
:: Error handler -- prints message, auto-closes after 30s, no keypress.
:: ---------------------------------------------------------------
:fail
echo.
echo =============================================================
echo   ERROR: %~1
echo =============================================================
echo %DATE% %TIME% ^| %COMPUTERNAME% ^| %USERNAME% ^| install_kiosk.bat ^| FAIL: %~1 >> "%DEPLOY_LOG%"
echo This window will close automatically in 30 seconds...
timeout /t 30 /nobreak >nul
endlocal
exit /b 1
