@echo off
setlocal EnableExtensions

:: ===========================================================================
::  ShiftKiosk NG uninstaller — FULL ROLLBACK.
::
::  Removes only what install_kiosk_ng.bat added:
::      - the two ShiftKioskNG-* scheduled tasks
::      - the running broker and UI processes
::      - C:\ShiftKioskNG (including the device token)
::
::  It NEVER touches C:\ShiftKiosk, the `ShiftKiosk` scheduled task, Python, or
::  the vendor folder. After this script the laptop is exactly as it was before
::  the NG install, and the OLD kiosk keeps starting as it always did.
::
::  The device token is left enrolled on the SERVER on purpose. Revoke it there
::  if the laptop is being retired:
::      python tools\admin_cli.py device revoke --device-id <id>
:: ===========================================================================

title ShiftKiosk NG Uninstaller

set "NG_DIR=C:\ShiftKioskNG"

net session >nul 2>&1
if errorlevel 1 (
    echo Run as Administrator.
    exit /b 1
)

echo.
echo  Removing ShiftKiosk NG ...
echo.

echo  [1/4] Stopping scheduled tasks...
schtasks /End    /TN "ShiftKioskNG-UI"     >nul 2>&1
schtasks /End    /TN "ShiftKioskNG-Broker" >nul 2>&1
schtasks /Delete /TN "ShiftKioskNG-UI"     /F >nul 2>&1
schtasks /Delete /TN "ShiftKioskNG-Broker" /F >nul 2>&1
echo        done

echo  [2/4] Stopping running NG processes...
powershell -NoProfile -Command ^
  "Get-CimInstance Win32_Process -Filter \"Name='python.exe' OR Name='pythonw.exe'\" | Where-Object { $_.CommandLine -like '*ShiftKioskNG*' } | ForEach-Object { try { Stop-Process -Id $_.ProcessId -Force } catch {} }" >nul 2>&1
echo        done

:: Remove only the NG shortcut, never the old ShiftKiosk.lnk.
:: Non-fatal: a missing/un-removable shortcut must never block the real
:: cleanup below (C:\ShiftKioskNG removal, task/process teardown).
powershell -NoProfile -Command ^
  "$p=Join-Path $env:PUBLIC 'Desktop\ShiftKioskNG.lnk'; if(Test-Path -LiteralPath $p){$s=(New-Object -ComObject WScript.Shell).CreateShortcut($p); if($s.Arguments -like '*C:\ShiftKioskNG\main_kiosk.py*'){Remove-Item -LiteralPath $p -Force}}"
if errorlevel 1 (
    echo        WARNING: could not remove the NG desktop shortcut ^(non-fatal^).
) else (
    echo        done
)

echo  [3/4] Removing %NG_DIR% ...
if exist "%NG_DIR%" (
    rmdir /S /Q "%NG_DIR%" 2>nul
    if exist "%NG_DIR%" (
        echo        WARNING: could not remove %NG_DIR% ^(a file may be in use^).
        echo        Reboot and re-run this script.
    ) else (
        echo        done
    )
) else (
    echo        already absent
)

echo  [4/4] Verifying the OLD kiosk is intact...
schtasks /Query /TN "ShiftKiosk" >nul 2>&1
if errorlevel 1 (
    echo        NOTE: the old `ShiftKiosk` task is not registered on this machine.
    echo        That is how it was before this uninstall - nothing was removed by
    echo        this script.
) else (
    echo        OK -- the old `ShiftKiosk` task is still registered and unchanged
)
if exist "C:\ShiftKiosk\kiosk\main_kiosk.py" (
    echo        OK -- C:\ShiftKiosk\kiosk\main_kiosk.py untouched
)

echo.
if exist "%NG_DIR%" (
    echo  Rollback incomplete: %NG_DIR% still exists ^(reboot and re-run^).
    echo  Per-user logs/queues in LocalAppData are retained for diagnosis.
    echo.
    exit /b 1
)
echo  Rollback complete.
echo  Per-user logs/queues in LocalAppData are retained for diagnosis.
echo.
exit /b 0
