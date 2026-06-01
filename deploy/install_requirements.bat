@echo off
:: install_requirements.bat — ShiftKiosk pip installer
:: Language: English / German | Infosys - E.ON | v2.1

title ShiftKiosk — Installing Requirements / Pakete installieren

set PYTHON_EXE=
set LOG_FILE=%TEMP%\shiftkiosk_pip_log.txt

echo Installing packages... / Pakete werden installiert...

if exist "C:\Program Files\Python312\python.exe" (
    set PYTHON_EXE=C:\Program Files\Python312\python.exe
    goto :found
)
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" (
    set PYTHON_EXE=%LOCALAPPDATA%\Programs\Python\Python312\python.exe
    goto :found
)
if exist "C:\Program Files (x86)\Python312\python.exe" (
    set PYTHON_EXE=C:\Program Files (x86)\Python312\python.exe
    goto :found
)
for /f "usebackq tokens=*" %%p in (`where python 2^>nul`) do (
    set PYTHON_EXE=%%p
    goto :found
)

echo ERROR: Python not found / Python nicht gefunden
echo %DATE% %TIME% | %COMPUTERNAME% | ERROR: Python not found >> "%LOG_FILE%"
EXIT /B 1

:found
echo Using / Gefunden: %PYTHON_EXE%

"%PYTHON_EXE%" -m pip install requests --quiet ^
    --trusted-host pypi.org ^
    --trusted-host files.pythonhosted.org

set PIP_EXIT=%ERRORLEVEL%

if %PIP_EXIT% EQU 0 (
    echo Done / Fertig
    echo %DATE% %TIME% | %COMPUTERNAME% | pip:0 | %PYTHON_EXE% | OK >> "%LOG_FILE%"
) else (
    echo Error / Fehler (exit: %PIP_EXIT%^)
    echo %DATE% %TIME% | %COMPUTERNAME% | pip:%PIP_EXIT% | %PYTHON_EXE% | WARN >> "%LOG_FILE%"
)

EXIT /B %PIP_EXIT%