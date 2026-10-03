@echo off
setlocal EnableExtensions
title ShiftKiosk NG - Installer
set "PYTHON=C:\Program Files\Python312\python.exe"
set "PYTHONW=C:\Program Files\Python312\pythonw.exe"
set "PY_INSTALLER=%~dp0Files\python-3.12.10-amd64.exe"
set "TOKEN=%~dp0%COMPUTERNAME%.token.json"
set "NG_INSTALLER=%~dp0kiosk-ng\install_kiosk_ng.bat"

net session >nul 2>&1
if errorlevel 1 (
    echo ERROR: Run from administrator cmd using the approved elevation account.
    exit /b 1
)
if not exist "%TOKEN%" (
    echo ERROR: Missing this computer's token file.
    exit /b 1
)
if not exist "%NG_INSTALLER%" (
    echo ERROR: Incomplete kiosk package.
    exit /b 1
)
if not exist "%PYTHON%" (
    if not exist "%PY_INSTALLER%" (
        echo ERROR: Missing Python installer.
        exit /b 1
    )
    start "" /wait "%PY_INSTALLER%" /quiet InstallAllUsers=1 TargetDir="C:\Program Files\Python312" PrependPath=0 Include_tcltk=1
    if errorlevel 3011 (
        echo ERROR: Python installation failed.
        exit /b 1
    )
    if errorlevel 3010 (
        echo ERROR: Python requires a reboot. Reboot then rerun this installer.
        exit /b 1
    )
    if errorlevel 1 (
        echo ERROR: Python installation failed.
        exit /b 1
    )
)
if not exist "%PYTHONW%" (
    echo ERROR: pythonw.exe missing.
    exit /b 1
)
"%PYTHON%" -E -s -c "import tkinter, urllib.request, ctypes"
if errorlevel 1 (
    echo ERROR: Python/Tk prerequisites missing.
    exit /b 1
)
call "%NG_INSTALLER%" "%TOKEN%"
if errorlevel 1 (
    echo ERROR: NG installation failed. Keep package for diagnosis; do not retire the old client.
    exit /b 1
)
echo DONE. No requests, pip, or shared vendor directory required.
exit /b 0
