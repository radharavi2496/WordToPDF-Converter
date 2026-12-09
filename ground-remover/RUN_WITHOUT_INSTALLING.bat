@echo off
rem Double-click to start Ground Remover (Windows).
rem Installs the needed Python packages the first time, then opens the window.
cd /d "%~dp0"
title Ground Remover

set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY (
    where python >nul 2>nul && set "PY=python"
)
if not defined PY goto :nopython
%PY% -c "import sys" >nul 2>nul || goto :nopython

%PY% -c "import numpy, scipy, laspy, lazrs, plyfile" >nul 2>nul
if errorlevel 1 (
    echo Installing required packages - first start only...
    %PY% -m pip install --disable-pip-version-check -r requirements.txt
    if errorlevel 1 (
        echo.
        echo Could not install the packages. Check your internet connection and try again.
        pause
        exit /b 1
    )
)

%PY% -c "import tkinter" >nul 2>nul
if errorlevel 1 (
    echo Your Python has no tkinter. Reinstall Python from python.org and keep
    echo "tcl/tk and IDLE" ticked in the installer options.
    pause
    exit /b 1
)

%PY% ground_remover_gui.py
if errorlevel 1 (
    echo.
    echo Ground Remover stopped with an error - see the message above.
    pause
)
exit /b 0

:nopython
echo Python 3 was not found.
echo Install it from https://www.python.org/downloads/
echo and tick "Add python.exe to PATH" in the installer, then run this file again.
pause
exit /b 1
