@echo off
setlocal EnableExtensions
title ShiftKiosk NOVI SA ZASTITOM - Installer

set "VENDOR_DIR=C:\ShiftKiosk\vendor"
set "FILES_DIR=%~dp0Files"
set "PYTHON_EXE=C:\Program Files\Python312\python.exe"
set "PYTHONW_EXE=C:\Program Files\Python312\pythonw.exe"
set "PY_INSTALLER=%FILES_DIR%\python-3.12.10-amd64.exe"
set "TOKEN=%~dp0%COMPUTERNAME%.token.json"
set "NG_INSTALLER=%~dp0kiosk-ng\install_kiosk_ng.bat"
set "NG_DIR=C:\ShiftKioskNG"
set "MSG="

echo.
echo ===== ShiftKiosk NOVI SA ZASTITOM - Installer =====
echo Computer: %COMPUTERNAME%   User: %USERNAME%
echo.

net session >nul 2>&1
if errorlevel 1 set "MSG=Run as Administrator." & goto :fail

echo [1/5] Python 3.12 ...
if not exist "%PYTHON_EXE%" (
    if not exist "%PY_INSTALLER%" set "MSG=Missing %PY_INSTALLER%" & goto :fail
    echo   Installing Python 3.12.10 ...
    "%PY_INSTALLER%" /quiet InstallAllUsers=1 PrependPath=0 Include_tcltk=1
    timeout /t 5 /nobreak >nul
)
if not exist "%PYTHON_EXE%" set "MSG=Python not found after install" & goto :fail
if not exist "%PYTHONW_EXE%" set "MSG=pythonw.exe not found" & goto :fail
echo   OK

echo [2/5] requests (machine-wide and vendor) ...
if not exist "%VENDOR_DIR%" mkdir "%VENDOR_DIR%"
"%PYTHON_EXE%" -m pip --version >nul 2>&1
if errorlevel 1 "%PYTHON_EXE%" -m ensurepip --upgrade >nul 2>&1
"%PYTHON_EXE%" -m pip install requests --quiet --trusted-host pypi.org --trusted-host files.pythonhosted.org
if errorlevel 1 (echo   WARN - pip machine-wide returned an error) else (echo   OK machine-wide)
"%PYTHON_EXE%" -m pip install requests --target "%VENDOR_DIR%" --upgrade --quiet --trusted-host pypi.org --trusted-host files.pythonhosted.org
if errorlevel 1 (echo   WARN - pip vendor returned an error) else (echo   OK vendor)
"%PYTHON_EXE%" -c "import requests; print('  requests', requests.__version__, requests.__file__)"
if errorlevel 1 set "MSG=requests not importable by python.exe" & goto :fail

echo [3/5] Device token ...
if not exist "%TOKEN%" set "MSG=Missing device token: %TOKEN%" & goto :fail
echo   OK

echo [4/5] Installing the new kiosk ...
if not exist "%NG_INSTALLER%" set "MSG=Missing %NG_INSTALLER%" & goto :fail
call "%NG_INSTALLER%" "%TOKEN%"
if errorlevel 1 set "MSG=New kiosk installer failed" & goto :fail

echo [5/5] Log file and desktop shortcut ...
type nul >> "%NG_DIR%\kiosk.log"
icacls "%NG_DIR%\kiosk.log" /grant "*S-1-5-32-545:(M)" >nul
if errorlevel 1 (echo   WARN - could not grant Users write on kiosk.log) else (echo   OK kiosk.log)
powershell -NoProfile -ExecutionPolicy Bypass -Command "try { $s=(New-Object -ComObject WScript.Shell).CreateShortcut('C:\Users\Public\Desktop\ShiftKiosk.lnk'); $s.TargetPath='%PYTHONW_EXE%'; $s.Arguments='\"%NG_DIR%\main_kiosk.py\"'; $s.WorkingDirectory='%NG_DIR%'; $s.Description='ShiftKiosk'; $s.Save(); Write-Host '  OK shortcut' } catch { Write-Host ('  WARN shortcut: ' + $_) }"

del /f /q "%TOKEN%" >nul 2>&1
echo.
echo ===== DONE. Token copy deleted. =====
exit /b 0

:fail
echo.
echo ERROR: %MSG%
timeout /t 30 /nobreak >nul
exit /b 1
