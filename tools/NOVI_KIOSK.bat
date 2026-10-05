@echo off
rem Novi kiosk paket: dvoklik, upisi ime racunara, paket je u C:\ShiftKiosk\PAKETI\<IME>.
net session >nul 2>&1
if errorlevel 1 (
    powershell.exe -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)
where pwsh.exe >nul 2>&1
if errorlevel 1 (
    echo PowerShell 7 ^(pwsh.exe^) nije pronadjen.
    pause
    exit /b 2
)
pwsh.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0new_kiosk.ps1"