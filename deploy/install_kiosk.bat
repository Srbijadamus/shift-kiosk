@echo off
title Shift Kiosk Installer -- Infosys E.ON

net session >nul 2>&1
if %errorLevel% neq 0 (
    echo [ERROR] Run as Administrator / Als Administrator ausfuehren
    pause
    exit /b 1
)

echo [1/5] Creating folders / Ordner erstellen...
if not exist "C:\ShiftKiosk\kiosk" mkdir "C:\ShiftKiosk\kiosk"

echo [2/5] Copying files / Dateien kopieren...
copy /Y "%~dp0main_kiosk.py" "C:\ShiftKiosk\kiosk\main_kiosk.py" >nul
copy /Y "%~dp0config.ini"    "C:\ShiftKiosk\kiosk\config.ini"    >nul

echo [3/5] Checking Python / Python pruefen...
set PYTHON_CMD=
where python >nul 2>&1 && set PYTHON_CMD=python
if "%PYTHON_CMD%"=="" where py >nul 2>&1 && set PYTHON_CMD=py
if "%PYTHON_CMD%"=="" (
    echo Downloading Python 3.12...
    powershell -Command "Invoke-WebRequest -Uri 'https://www.python.org/ftp/python/3.12.4/python-3.12.4-amd64.exe' -OutFile '%TEMP%\python_install.exe'"
    "%TEMP%\python_install.exe" /quiet InstallAllUsers=1 PrependPath=1 Include_test=0
    set PYTHON_CMD=python
)

echo [4/5] Installing packages / Pakete installieren...
%PYTHON_CMD% -m pip install requests --quiet

echo [5/5] Registering Task Scheduler / Aufgabenplanung...
for /f "usebackq tokens=*" %%p in (`where %PYTHON_CMD%`) do set PYTHON_EXE=%%p & goto :found
:found
schtasks /delete /tn "ShiftKiosk" /f >nul 2>&1
schtasks /create /tn "ShiftKiosk" /tr "\"%PYTHON_EXE%\" \"C:\ShiftKiosk\kiosk\main_kiosk.py\"" /sc ONLOGON /rl HIGHEST /f /delay 0000:15 >nul 2>&1

echo %DATE% %TIME% -- Installed on %COMPUTERNAME% >> "C:\ShiftKiosk\kiosk\install_log.txt"

echo.
echo ============================================
echo  DONE / FERTIG -- %COMPUTERNAME%
echo  Kiosk starts on next login / Beim naechsten Login
echo  Exit: Ctrl+Shift+Alt+A
echo ============================================
set /p NOW="Start now? / Jetzt starten? (Y/N): "
if /i "%NOW%"=="Y" start "" "%PYTHON_EXE%" "C:\ShiftKiosk\kiosk\main_kiosk.py"
pause
