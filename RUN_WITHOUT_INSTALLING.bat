@echo off
rem Runs the converter straight from Python, no build needed.
cd /d "%~dp0"
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY (where python >nul 2>nul && set "PY=python")
if not defined PY (
    echo Python not found. Install it from https://www.python.org/downloads/
    pause
    exit /b 1
)
%PY% -m pip install --quiet pywin32
start "" %PY% word_to_pdf_gui.py %*
