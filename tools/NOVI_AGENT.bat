@echo off
rem Novi agent: dvoklik, rucni unos podataka, upis jednog reda u agents (ShiftKioskDB).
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
pwsh.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0new_agent.ps1"
