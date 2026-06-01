@echo off
:: install_requirements.bat — ShiftKiosk v2.1
:: Infosys E.ON | pip installer utility
:: Language: English / German

title ShiftKiosk — Installing Requirements / Pakete werden installiert

set PYTHON_EXE=
set LOG=%TEMP%\shiftkiosk_pip.log

echo. >> "%LOG%"
echo ======================================== >> "%LOG%"
echo %DATE% %TIME% -- %COMPUTERNAME% -- %USERNAME% >> "%LOG%"
echo ======================================== >> "%LOG%"

echo Installing packages... / Pakete werden installiert...
echo.

if exist "C:\Program Files\Python312\python.exe" (
    set PYTHON_EXE=C:\Program Files\Python312\python.exe
    goto :found
)
if exist "C:\Program Files (x86)\Python312\python.exe" (
    set PYTHON_EXE=C:\Program Files (x86)\Python312\python.exe
    goto :found
)
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" (
    set PYTHON_EXE=%LOCALAPPDATA%\Programs\Python\Python312\python.exe
    goto :found
)
for /f "usebackq tokens=*" %%p in (`where python 2^>nul`) do (
    if exist "%%p" ( set PYTHON_EXE=%%p & goto :found )
)

echo ERROR: Python not found / Python nicht gefunden
echo ERROR: Python not found >> "%LOG%"
EXIT /B 1

:found
echo Using / Gefunden: %PYTHON_EXE%
echo Python: %PYTHON_EXE% >> "%LOG%"

"%PYTHON_EXE%" -m pip install requests --quiet ^
    --trusted-host pypi.org ^
    --trusted-host files.pythonhosted.org >> "%LOG%" 2>&1

set PIP_EXIT=%ERRORLEVEL%

if %PIP_EXIT% EQU 0 (
    echo Done / Fertig
    echo pip: OK >> "%LOG%"
) else (
    echo Warning / Warnung - exit: %PIP_EXIT%
    echo pip: WARN %PIP_EXIT% >> "%LOG%"
)

echo Log: %LOG%
EXIT /B %PIP_EXIT%