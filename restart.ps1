#Requires -Version 7.0
Get-Process python -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep 1
Set-Location C:\ShiftKiosk\server
python server.py
