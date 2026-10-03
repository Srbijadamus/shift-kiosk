@echo off
setlocal EnableExtensions
if "%~1"=="" (
    echo Usage: install_kiosk_ng.bat ^<device-token.json^>
    exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install_kiosk_ng.ps1" -TokenPath "%~1"
exit /b %ERRORLEVEL%
