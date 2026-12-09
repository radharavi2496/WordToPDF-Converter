# Word to PDF Converter

Bulk-convert Word documents (.docx, .doc, .docm, .dotx, .rtf, .odt) to PDF in a simple Windows program.

## ⬇️ Download & install (no Python needed)

**[Download WordToPDF_Setup.exe](https://github.com/radharavi2496/WordToPDF-Converter/releases/latest/download/WordToPDF_Setup.exe)**

1. Run `WordToPDF_Setup.exe` and click Next → Install → Finish.
2. Open **Word to PDF Converter** from the Start Menu or desktop.
3. Add files or a folder → **Convert to PDF**.

If Windows shows *"Windows protected your PC"*, click **More info → Run anyway** (the program is not code-signed).

**Each laptop needs one of these to do the conversion:**
- Microsoft Word (best quality), or
- [LibreOffice](https://www.libreoffice.org) (free)

A portable version that runs without installing is also on the
[Releases page](https://github.com/radharavi2496/WordToPDF-Converter/releases/latest) (`WordToPDF.exe`).

## Features
- Add individual files or whole folders (with subfolders)
- Save PDFs next to the originals, or all into one folder (optionally keeping subfolders)
- Skip or overwrite existing PDFs
- Per-file status, progress bar, Stop button and log
- Right-click → **Send to → Word to PDF Converter** (optional during install)

## How the installer is built
Every push to `main` runs the **Build Windows Installer** GitHub Action
(`.github/workflows/build.yml`). It builds the program on a Windows machine with
PyInstaller and Inno Setup and publishes a new Release, so the download link above
always gives the latest version. You can also run it manually from the **Actions** tab.

To build on your own PC instead, double-click `BUILD_INSTALLER.bat` (needs Python 3).
To run straight from source: `RUN_WITHOUT_INSTALLING.bat` or `python word_to_pdf_gui.py`.

## Also in this repo: PDF to Word Converter
Need to go the other way? The **[PDF to Word Converter](pdf-to-word/README.md)** turns PDFs
back into editable Word files, also in bulk, with its own one-click installer:
**[Download PDFToWord_Setup.exe](https://github.com/radharavi2496/WordToPDF-Converter/releases/download/pdf-to-word/PDFToWord_Setup.exe)**

## Also in this repo: Ground Remover (point clouds)
The **[Ground Remover](ground-remover/README.md)** classifies and/or removes the ground
and noise in LAS / LAZ point clouds and saves the result in the same format, ready
for Agisoft Metashape.
**[Download GroundRemover.exe](https://github.com/radharavi2496/WordToPDF-Converter/releases/download/ground-remover/GroundRemover.exe)**
