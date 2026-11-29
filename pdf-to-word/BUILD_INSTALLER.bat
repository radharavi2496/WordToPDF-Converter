@echo off
setlocal
title PDF to Word Converter - Build Installer
cd /d "%~dp0"

echo ============================================================
echo   PDF to Word Converter - building the Windows installer
echo ============================================================
echo.

rem ---------- 1. Find Python ----------
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY (where python >nul 2>nul && set "PY=python")
if not defined PY goto :nopython
%PY% --version >nul 2>nul || goto :nopython
for /f "delims=" %%v in ('%PY% --version') do echo Found %%v
echo.

rem ---------- 2. Install build tools ----------
echo [1/3] Installing PyInstaller, pdf2docx and pywin32 ...
%PY% -m pip install --upgrade pip >nul
%PY% -m pip install --upgrade pyinstaller -r requirements.txt
if errorlevel 1 goto :piperror
echo.

rem ---------- 3. Build the .exe ----------
echo [2/3] Building PDFToWord.exe ...
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
%PY% -m PyInstaller --noconfirm --clean --onefile --windowed ^
    --name PDFToWord ^
    --icon app.ico ^
    --add-data "app.ico;." ^
    --hidden-import win32timezone ^
    --collect-all pdf2docx ^
    --collect-all pymupdf ^
    --collect-data docx ^
    pdf_to_word_gui.py
if not exist "dist\PDFToWord.exe" goto :builderror
echo.
echo     OK: dist\PDFToWord.exe
echo.

rem ---------- 4. Build the installer (Inno Setup) ----------
echo [3/3] Creating installer ...
call :findiscc
if not defined ISCC (
    where winget >nul 2>nul
    if not errorlevel 1 (
        echo Inno Setup is not installed. It is free and is needed to make Setup.exe.
        choice /M "Install Inno Setup now using winget"
        if not errorlevel 2 (
            winget install -e --id JRSoftware.InnoSetup --accept-package-agreements --accept-source-agreements
            call :findiscc
        )
    )
)
if not defined ISCC goto :noinno

"%ISCC%" installer.iss
if errorlevel 1 goto :innoerror
echo.
echo ============================================================
echo   DONE!
echo   Installer:  Output\PDFToWord_Setup.exe
echo   Portable:   dist\PDFToWord.exe
echo ============================================================
explorer "Output"
pause
exit /b 0

:findiscc
set "ISCC="
if exist "%LocalAppData%\Programs\Inno Setup 6\ISCC.exe" set "ISCC=%LocalAppData%\Programs\Inno Setup 6\ISCC.exe"
if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
exit /b 0

:nopython
echo ERROR: Python was not found.
echo Install Python 3 from https://www.python.org/downloads/
echo and tick "Add python.exe to PATH" during setup. Then run this file again.
pause
exit /b 1

:piperror
echo ERROR: pip could not install PyInstaller / pdf2docx / pywin32. Check your internet connection.
pause
exit /b 1

:builderror
echo ERROR: PyInstaller did not produce dist\PDFToWord.exe. See the messages above.
pause
exit /b 1

:noinno
echo.
echo The program was built, but the installer was NOT created because
echo Inno Setup was not found.
echo   - Portable program (works now):  dist\PDFToWord.exe
echo   - For a Setup.exe: install Inno Setup 6 from https://jrsoftware.org/isdl.php
echo     then run this file again.
explorer "dist"
pause
exit /b 0

:innoerror
echo ERROR: Inno Setup failed to build the installer. See the messages above.
echo The portable program is still available at dist\PDFToWord.exe
pause
exit /b 1
