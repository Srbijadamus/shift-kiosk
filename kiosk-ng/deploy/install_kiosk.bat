@echo off
setlocal EnableExtensions
title ShiftKiosk NG - Installer
set "PYTHON=C:\Program Files\Python312\python.exe"
set "PYTHONW=C:\Program Files\Python312\pythonw.exe"
set "PY_INSTALLER=%~dp0Files\python-3.12.10-amd64.exe"
set "TOKEN=%~dp0%COMPUTERNAME%.token.json"
set "NG_INSTALLER=%~dp0kiosk-ng\install_kiosk_ng.bat"
set "KIOSK_PACKAGE_ROOT=%~dp0."

net session >nul 2>&1
if errorlevel 1 (
    echo ERROR: Run from administrator cmd using the approved elevation account.
    exit /b 1
)
:: Repair transferred package before reading its scripts/token; no icacls /T.
takeown /F "%~dp0." /A >nul 2>&1
if errorlevel 1 (
    echo ERROR: Cannot take ownership of package directory.
    exit /b 1
)
icacls "%~dp0." /grant:r "*S-1-5-32-544:(OI)(CI)(F)" >nul
if errorlevel 1 exit /b 1
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; $root=[IO.Path]::GetFullPath($env:KIOSK_PACKAGE_ROOT); $q=New-Object 'Collections.Generic.Queue[string]'; $q.Enqueue($root); while($q.Count){$p=$q.Dequeue(); $item=Get-Item -LiteralPath $p -Force; if($item.Attributes -band [IO.FileAttributes]::ReparsePoint){throw 'Package links are forbidden'}; & takeown /F $p /A >$null; if($LASTEXITCODE){throw 'Package ownership repair failed'}; $acl=New-Object Security.AccessControl.FileSecurity; $inherit=[Security.AccessControl.InheritanceFlags]::None; if($item.PSIsContainer){$acl=New-Object Security.AccessControl.DirectorySecurity; $inherit=[Security.AccessControl.InheritanceFlags]'ContainerInherit,ObjectInherit'}; $acl.SetAccessRuleProtection($true,$false); $acl.SetOwner((New-Object Security.Principal.SecurityIdentifier('S-1-5-32-544'))); foreach($s in @('S-1-5-18','S-1-5-32-544')){$acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule((New-Object Security.Principal.SecurityIdentifier($s)),[Security.AccessControl.FileSystemRights]::FullControl,$inherit,[Security.AccessControl.PropagationFlags]::None,[Security.AccessControl.AccessControlType]::Allow)))}; Set-Acl -LiteralPath $p -AclObject $acl; if($item.PSIsContainer){foreach($child in Get-ChildItem -LiteralPath $p -Force){$q.Enqueue($child.FullName)}}}"
if errorlevel 1 (
    echo ERROR: Package ACL repair failed. Installation stopped.
    exit /b 1
)
if not exist "%NG_INSTALLER%" (
    echo ERROR: Incomplete kiosk package.
    exit /b 1
)
:: NOTE: exit/b is never used nested two-or-more parens deep below - CMD can
:: silently lose that exit code when the script is run directly (verified in
:: sandbox). Every failure path here uses goto to a top-level label instead.
if exist "%PYTHON%" goto :py_present
if not exist "%PY_INSTALLER%" (
    echo ERROR: Missing Python installer.
    goto :py_fail
)
start "" /wait "%PY_INSTALLER%" /quiet InstallAllUsers=1 TargetDir="C:\Program Files\Python312" PrependPath=0 Include_tcltk=1 Include_pip=0
if errorlevel 3011 (
    echo ERROR: Python installation failed.
    goto :py_fail
)
if errorlevel 3010 (
    echo ERROR: Python requires a reboot. Reboot then rerun this installer.
    goto :py_fail
)
if errorlevel 1 (
    echo ERROR: Python installation failed.
    goto :py_fail
)
:py_present
if exist "%PYTHONW%" goto :pyw_present
start "" /wait "%PY_INSTALLER%" /repair /quiet
if errorlevel 1 goto :py_fail
:pyw_present
"%PYTHON%" -E -s -c "import tkinter, urllib.request, ctypes"
if not errorlevel 1 goto :tk_ok
start "" /wait "%PY_INSTALLER%" /quiet InstallAllUsers=1 TargetDir="C:\Program Files\Python312" Include_tcltk=1 Include_pip=0
if errorlevel 1 goto :py_fail
"%PYTHON%" -E -s -c "import tkinter, urllib.request, ctypes"
if errorlevel 1 goto :py_fail
:tk_ok
goto :py_section_done
:py_fail
exit /b 1
:py_section_done
call "%NG_INSTALLER%" "%TOKEN%"
if errorlevel 1 (
    echo ERROR: NG installation failed. Old kiosk was not touched.
    exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0kiosk-ng\remove_old_kiosk.ps1" -CleanupManifest "%~dp0cleanup.json"
if errorlevel 1 (
    echo ERROR: NG is installed, but some old-kiosk items could not be removed. See the list above.
    exit /b 2
)
echo DONE. ShiftKiosk NG installed; old kiosk and local legacy-key copies removed.
exit /b 0
