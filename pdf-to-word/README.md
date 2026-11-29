# PDF to Word Converter

← Back to the [Word → PDF converter](../README.md)

Bulk-convert PDF files to editable Word documents (.docx) in a simple Windows program.

## ⬇️ Download & install (no Python needed)

**[Download PDFToWord_Setup.exe](https://github.com/radharavi2496/WordToPDF-Converter/releases/download/pdf-to-word/PDFToWord_Setup.exe)**

1. Run `PDFToWord_Setup.exe` and click Next → Install → Finish.
2. Open **PDF to Word Converter** from the Start Menu or desktop.
3. Add PDFs or a folder → **Convert to Word**.

If Windows shows *"Windows protected your PC"*, click **More info → Run anyway** (the program is not code-signed).

**Nothing else is needed.** The converter is built in, so Microsoft Word does not have to be
installed. If Word 2013 or newer is on the laptop, you can pick it as an alternative engine.

A portable version that runs without installing is also on the
[PDF to Word release page](https://github.com/radharavi2496/WordToPDF-Converter/releases/tag/pdf-to-word) (`PDFToWord.exe`).

## Features
- Add individual PDFs or whole folders (with subfolders)
- Keeps text, layout, tables and images (built-in engine, [pdf2docx](https://github.com/ArtifexSoftware/pdf2docx))
- Convert only some pages, e.g. `1-3, 5, 8-`
- Opens password-protected PDFs (enter the password under Options)
- Save Word files next to the PDFs, or all into one folder (optionally keeping subfolders)
- Skip or overwrite existing Word files
- Per-file status, progress bar, Stop button and log; double-click a finished file to open it
- Right-click → **Send to → PDF to Word Converter** (optional during install)

## Engines
| Engine | Needs | Notes |
|---|---|---|
| **Built-in (pdf2docx)** | nothing (bundled) | Default. Page ranges and passwords supported. |
| **Microsoft Word** | Word 2013+ on Windows | Uses Word's own PDF reflow. Converts all pages. |

**Scanned PDFs** (photos or scans of paper) contain pictures, not text, so they come out
as pictures in Word. Run them through OCR first if you need editable text.

## How the installer is built
Every push to `main` that changes this folder runs the **Build PDF to Word Installer**
GitHub Action (`.github/workflows/build-pdf-to-word.yml`). It test-converts a sample PDF, builds the program on a
Windows machine with PyInstaller and Inno Setup, and publishes a new Release, so the
download link above always gives the latest version. (It uses its own `pdf-to-word`
release, so the Word → PDF tool's download link is not affected.) You can also run it manually from
the **Actions** tab.

To build on your own PC instead, double-click `pdf-to-word\BUILD_INSTALLER.bat` (needs Python 3).
To run straight from source: `RUN_WITHOUT_INSTALLING.bat`, or
`pip install -r requirements.txt` then `python pdf_to_word_gui.py`.
