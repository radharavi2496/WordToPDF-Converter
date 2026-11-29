#!/usr/bin/env python3
"""
Bulk PDF -> Word Converter (GUI)
================================

A small desktop tool to convert many PDF files to editable Word (.docx)
documents in one go.

Conversion engines (picked automatically, or choose one):
  1. Built-in (pdf2docx) - any OS, no Word needed. Keeps layout, tables,
                           images. Supports page ranges and passwords.
                           Needs: pip install pdf2docx
  2. Microsoft Word      - Windows with Word 2013 or newer (uses Word's own
                           "PDF Reflow"). Needs: pip install pywin32

Note: scanned PDFs (pictures of pages) come out as pictures in Word.
They need OCR first to become editable text.

Run:
    python pdf_to_word_gui.py
"""

import os
import sys
import queue
import logging
import platform
import subprocess
import threading
import time
from pathlib import Path

import tkinter as tk
from tkinter import ttk, filedialog, messagebox

APP_TITLE = "Bulk PDF → Word Converter"
SUPPORTED_EXT = {".pdf"}
SYSTEM = platform.system()  # 'Windows', 'Darwin', 'Linux'

# A windowed .exe has no console; give libraries somewhere harmless to print.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w")

ENGINE_BUILTIN = "Built-in (pdf2docx)"
ENGINE_WORD = "Microsoft Word"


# --------------------------------------------------------------------------
# Engine detection
# --------------------------------------------------------------------------
def has_pdf2docx():
    try:
        import pdf2docx  # noqa: F401
        return True
    except Exception:
        return False


def has_word_com():
    if SYSTEM != "Windows":
        return False
    try:
        import win32com.client  # noqa: F401
    except ImportError:
        return False
    try:  # is Word actually installed?
        import winreg
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, "Word.Application"))
        return True
    except OSError:
        return False


def available_engines():
    engines = []
    if has_pdf2docx():
        engines.append(ENGINE_BUILTIN)
    if has_word_com():
        engines.append(ENGINE_WORD)
    return engines


# --------------------------------------------------------------------------
# Page ranges
# --------------------------------------------------------------------------
def parse_page_range(text, page_count):
    """'1-3, 5, 8-' -> sorted 0-based page indexes. Empty/'all' -> None."""
    text = (text or "").strip().lower()
    if text in ("", "all"):
        return None
    pages = set()
    for part in text.replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            a = int(a) if a.strip() else 1
            b = int(b) if b.strip() else page_count
        else:
            a = b = int(part)
        if a < 1 or b < a:
            raise ValueError(f"Bad page range: '{part}'")
        for p in range(a, min(b, page_count) + 1):
            pages.add(p - 1)
    if not pages:
        raise ValueError(f"No pages in range (document has {page_count} page(s)).")
    return sorted(pages)


def validate_page_range_syntax(text):
    """Check the range text before starting (raises ValueError)."""
    parse_page_range(text, 10 ** 6)


# --------------------------------------------------------------------------
# Converters (each one handles a whole batch so it can reuse resources)
# --------------------------------------------------------------------------
class StopRequested(Exception):
    pass


class Pdf2DocxConverter:
    supports_pages = True
    supports_password = True

    def __init__(self, page_range="", password=""):
        self.page_range = page_range
        self.password = password or None

    def __enter__(self):
        from pdf2docx import Converter
        try:
            import pymupdf as fitz
        except ImportError:
            import fitz
        self._Converter = Converter
        self._fitz = fitz
        return self

    def convert(self, src: Path, dst: Path):
        # Open once with PyMuPDF to check the password and count pages.
        with self._fitz.open(str(src)) as d:
            if d.needs_pass:
                if not self.password:
                    raise RuntimeError("PDF is password-protected. "
                                       "Enter the password under Options.")
                if not d.authenticate(self.password):
                    raise RuntimeError("Wrong PDF password.")
            n_pages = d.page_count
        pages = parse_page_range(self.page_range, n_pages)

        kwargs = {"password": self.password} if self.password else {}
        cv = self._Converter(str(src), **kwargs)
        try:
            if pages is None:
                cv.convert(str(dst))
            else:
                cv.convert(str(dst), pages=pages)
        finally:
            cv.close()
        if not dst.exists():
            raise RuntimeError("No Word file was produced.")

    def __exit__(self, *exc):
        pass


class WordComConverter:
    """Opens each PDF in one hidden Word instance and saves it as .docx."""
    supports_pages = False
    supports_password = False
    WD_FORMAT_DOCX = 16  # wdFormatDocumentDefault

    def __init__(self, page_range="", password=""):
        pass

    @staticmethod
    def _silence_pdf_prompt():
        """Stop Word asking 'Word will now convert your PDF…' for each file."""
        try:
            import winreg
            for ver in ("15.0", "16.0"):
                key = winreg.CreateKey(
                    winreg.HKEY_CURRENT_USER,
                    rf"Software\Microsoft\Office\{ver}\Word\Options")
                winreg.SetValueEx(key, "DisableConvertPdfWarning", 0,
                                  winreg.REG_DWORD, 1)
                winreg.CloseKey(key)
        except Exception:
            pass

    def __enter__(self):
        import pythoncom
        import win32com.client
        pythoncom.CoInitialize()
        self._silence_pdf_prompt()
        self.word = win32com.client.DispatchEx("Word.Application")
        self.word.Visible = False
        self.word.DisplayAlerts = 0
        return self

    def convert(self, src: Path, dst: Path):
        doc = self.word.Documents.Open(
            str(src), ConfirmConversions=False, ReadOnly=True,
            AddToRecentFiles=False, Visible=False)
        try:
            doc.SaveAs2(str(dst), FileFormat=self.WD_FORMAT_DOCX)
        finally:
            doc.Close(SaveChanges=False)

    def __exit__(self, *exc):
        try:
            self.word.Quit()
        except Exception:
            pass
        import pythoncom
        pythoncom.CoUninitialize()


ENGINE_CLASSES = {
    ENGINE_BUILTIN: Pdf2DocxConverter,
    ENGINE_WORD: WordComConverter,
}


class QueueLogHandler(logging.Handler):
    """Sends pdf2docx warnings to the GUI log."""

    def __init__(self, q):
        super().__init__(level=logging.WARNING)
        self.q = q

    def emit(self, record):
        try:
            self.q.put(("log", "  note: " + record.getMessage()))
        except Exception:
            pass


# --------------------------------------------------------------------------
# GUI
# --------------------------------------------------------------------------
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        if SYSTEM == "Windows":
            base = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
            ico = base / "app.ico"
            if ico.exists():
                try:
                    self.iconbitmap(default=str(ico))
                except Exception:
                    pass
        self.geometry("900x660")
        self.minsize(760, 560)

        self.files = []                # list[Path]
        self.item_for = {}             # Path -> treeview item id
        self._roots = {}               # Path -> folder it was added from
        self.msg_q = queue.Queue()
        self.worker = None
        self.stop_flag = threading.Event()

        logging.getLogger().addHandler(QueueLogHandler(self.msg_q))

        self.engines = available_engines()
        self.engine_var = tk.StringVar(value="Auto")
        self.out_mode = tk.StringVar(value="same")   # 'same' | 'custom'
        self.out_dir = tk.StringVar(value="")
        self.recursive = tk.BooleanVar(value=True)
        self.overwrite = tk.BooleanVar(value=False)
        self.keep_tree = tk.BooleanVar(value=True)
        self.page_range = tk.StringVar(value="")
        self.password = tk.StringVar(value="")
        self.last_out_dir = None

        self._build_ui()
        self.after(100, self._poll_queue)

        if not self.engines:
            messagebox.showwarning(
                "No converter found",
                "No conversion engine was detected.\n\n"
                "Install ONE of the following, then restart:\n"
                "  • Any OS:  pip install pdf2docx\n"
                "  • Windows + MS Word 2013 or newer:  pip install pywin32")

    # ---------- layout ----------
    def _build_ui(self):
        pad = {"padx": 8, "pady": 4}
        style = ttk.Style(self)
        if "clam" in style.theme_names() and SYSTEM == "Linux":
            style.theme_use("clam")

        # Top buttons
        top = ttk.Frame(self)
        top.pack(fill="x", **pad)
        ttk.Button(top, text="➕ Add PDFs…", command=self.add_files).pack(side="left")
        ttk.Button(top, text="📁 Add Folder…", command=self.add_folder).pack(side="left", padx=4)
        ttk.Checkbutton(top, text="Include subfolders", variable=self.recursive).pack(side="left", padx=6)
        ttk.Button(top, text="Clear All", command=self.clear_all).pack(side="right")
        ttk.Button(top, text="Remove Selected", command=self.remove_selected).pack(side="right", padx=4)

        # File list
        mid = ttk.Frame(self)
        mid.pack(fill="both", expand=True, **pad)
        cols = ("file", "folder", "status")
        self.tree = ttk.Treeview(mid, columns=cols, show="headings", selectmode="extended")
        self.tree.heading("file", text="File")
        self.tree.heading("folder", text="Folder")
        self.tree.heading("status", text="Status")
        self.tree.column("file", width=280)
        self.tree.column("folder", width=420)
        self.tree.column("status", width=120, anchor="center")
        vsb = ttk.Scrollbar(mid, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self.tree.tag_configure("ok", foreground="#1a7f37")
        self.tree.tag_configure("err", foreground="#c62828")
        self.tree.tag_configure("skip", foreground="#8a6d00")
        self.tree.bind("<Delete>", lambda e: self.remove_selected())
        self.tree.bind("<Double-1>", self._open_result)

        # Options
        opt = ttk.LabelFrame(self, text="Options")
        opt.pack(fill="x", **pad)

        ttk.Label(opt, text="Engine:").grid(row=0, column=0, sticky="w", padx=6, pady=4)
        engine_choices = ["Auto"] + self.engines
        cb = ttk.Combobox(opt, textvariable=self.engine_var, values=engine_choices,
                          state="readonly", width=20)
        cb.grid(row=0, column=1, sticky="w")
        cb.bind("<<ComboboxSelected>>", lambda e: self._toggle_engine_opts())
        detected = ", ".join(self.engines) if self.engines else "none"
        ttk.Label(opt, text=f"Detected: {detected}", foreground="#666").grid(
            row=0, column=2, columnspan=3, sticky="w", padx=8)

        ttk.Label(opt, text="Pages:").grid(row=1, column=0, sticky="w", padx=6, pady=2)
        self.pages_entry = ttk.Entry(opt, textvariable=self.page_range, width=22)
        self.pages_entry.grid(row=1, column=1, sticky="w")
        ttk.Label(opt, text="blank = all pages, or e.g. 1-3, 5, 8-", foreground="#666").grid(
            row=1, column=2, columnspan=3, sticky="w", padx=8)

        ttk.Label(opt, text="PDF password:").grid(row=2, column=0, sticky="w", padx=6, pady=2)
        self.pw_entry = ttk.Entry(opt, textvariable=self.password, width=22, show="•")
        self.pw_entry.grid(row=2, column=1, sticky="w")
        ttk.Label(opt, text="only for locked PDFs (same password for all)",
                  foreground="#666").grid(row=2, column=2, columnspan=3, sticky="w", padx=8)

        ttk.Radiobutton(opt, text="Save Word file next to each PDF", value="same",
                        variable=self.out_mode, command=self._toggle_out).grid(
            row=3, column=0, columnspan=2, sticky="w", padx=6, pady=(6, 0))
        ttk.Radiobutton(opt, text="Save all Word files to:", value="custom",
                        variable=self.out_mode, command=self._toggle_out).grid(
            row=4, column=0, sticky="w", padx=6)
        self.out_entry = ttk.Entry(opt, textvariable=self.out_dir, width=60)
        self.out_entry.grid(row=4, column=1, columnspan=3, sticky="we", pady=2)
        self.out_btn = ttk.Button(opt, text="Browse…", command=self.pick_out_dir)
        self.out_btn.grid(row=4, column=4, padx=6)
        self.keep_chk = ttk.Checkbutton(opt, text="Keep subfolder structure (for added folders)",
                                        variable=self.keep_tree)
        self.keep_chk.grid(row=5, column=1, columnspan=3, sticky="w")
        ttk.Checkbutton(opt, text="Overwrite existing Word files", variable=self.overwrite).grid(
            row=6, column=0, columnspan=2, sticky="w", padx=6, pady=(0, 6))
        opt.columnconfigure(3, weight=1)
        self._toggle_out()
        self._toggle_engine_opts()

        # Progress + action buttons
        bot = ttk.Frame(self)
        bot.pack(fill="x", **pad)
        self.progress = ttk.Progressbar(bot, mode="determinate")
        self.progress.pack(fill="x", side="top", pady=(0, 4))
        self.status_lbl = ttk.Label(bot, text="Add PDF files or a folder to begin.")
        self.status_lbl.pack(side="left")
        self.open_btn = ttk.Button(bot, text="Open Output Folder", command=self.open_output,
                                   state="disabled")
        self.open_btn.pack(side="right")
        self.stop_btn = ttk.Button(bot, text="■ Stop", command=self.stop, state="disabled")
        self.stop_btn.pack(side="right", padx=4)
        self.convert_btn = ttk.Button(bot, text="▶ Convert to Word", command=self.start)
        self.convert_btn.pack(side="right")

        # Log
        logf = ttk.LabelFrame(self, text="Log")
        logf.pack(fill="both", **pad)
        self.log = tk.Text(logf, height=6, wrap="word", state="disabled")
        self.log.pack(fill="both", expand=True, padx=4, pady=4)

    def _toggle_out(self):
        state = "normal" if self.out_mode.get() == "custom" else "disabled"
        self.out_entry.configure(state=state)
        self.out_btn.configure(state=state)
        self.keep_chk.configure(state=state)

    def _toggle_engine_opts(self):
        engine = self._resolve_engine()
        cls = ENGINE_CLASSES.get(engine)
        self.pages_entry.configure(
            state="normal" if cls and cls.supports_pages else "disabled")
        self.pw_entry.configure(
            state="normal" if cls and cls.supports_password else "disabled")

    # ---------- file list ----------
    def _add_paths(self, paths, root=None):
        added = 0
        for p in paths:
            p = Path(p).resolve()
            if p.suffix.lower() not in SUPPORTED_EXT:
                continue
            if p in self.item_for:
                continue
            self.files.append(p)
            p_root = root if root else p.parent
            iid = self.tree.insert("", "end", values=(p.name, str(p.parent), "Pending"))
            self.item_for[p] = iid
            self._roots[p] = p_root
            added += 1
        self._update_status_count(added)

    def add_files(self):
        paths = filedialog.askopenfilenames(
            title="Select PDF files",
            filetypes=[("PDF files", "*.pdf *.PDF"), ("All files", "*.*")])
        if paths:
            self._add_paths(paths)

    def add_folder(self):
        folder = filedialog.askdirectory(title="Select a folder with PDF files")
        if not folder:
            return
        root = Path(folder).resolve()
        it = root.rglob("*") if self.recursive.get() else root.glob("*")
        found = sorted(p for p in it if p.is_file())
        self._add_paths(found, root=root)

    def remove_selected(self):
        if self._busy():
            return
        sel = set(self.tree.selection())
        keep = []
        for p in self.files:
            iid = self.item_for[p]
            if iid in sel:
                self.tree.delete(iid)
                del self.item_for[p]
                self._roots.pop(p, None)
            else:
                keep.append(p)
        self.files = keep
        self._update_status_count()

    def clear_all(self):
        if self._busy():
            return
        self.tree.delete(*self.tree.get_children())
        self.files.clear()
        self.item_for.clear()
        self._roots.clear()
        self.progress["value"] = 0
        self._update_status_count()

    def _update_status_count(self, added=None):
        msg = f"{len(self.files)} file(s) in list."
        if added is not None:
            msg = f"Added {added}. " + msg
        self.status_lbl.configure(text=msg)

    def pick_out_dir(self):
        d = filedialog.askdirectory(title="Choose output folder")
        if d:
            self.out_dir.set(d)

    # ---------- conversion ----------
    def _busy(self):
        return self.worker is not None and self.worker.is_alive()

    def _resolve_engine(self):
        choice = self.engine_var.get()
        if choice != "Auto":
            return choice
        return self.engines[0] if self.engines else None

    def _plan_jobs(self):
        """Work out the destination path for every file."""
        jobs, used = [], set()
        self.result_for = {}
        custom = self.out_mode.get() == "custom"
        out_root = Path(self.out_dir.get()).expanduser() if custom else None
        for src in self.files:
            if custom:
                rel_dir = Path()
                if self.keep_tree.get():
                    root = self._roots.get(src, src.parent)
                    try:
                        rel_dir = src.parent.relative_to(root)
                    except ValueError:
                        rel_dir = Path()
                dst_dir = out_root / rel_dir
            else:
                dst_dir = src.parent
            dst = dst_dir / (src.stem + ".docx")
            # avoid two sources writing to the same file in one batch
            n = 1
            while str(dst).lower() in used:
                dst = dst_dir / f"{src.stem} ({n}).docx"
                n += 1
            used.add(str(dst).lower())
            jobs.append((src, dst))
            self.result_for[src] = dst
        return jobs

    def start(self):
        if self._busy():
            return
        if not self.files:
            messagebox.showinfo(APP_TITLE, "Add some PDF files first.")
            return
        engine = self._resolve_engine()
        if not engine:
            messagebox.showerror(APP_TITLE, "No conversion engine is available. "
                                 "Install pdf2docx (or pywin32 with MS Word).")
            return
        cls = ENGINE_CLASSES[engine]
        page_range = self.page_range.get() if cls.supports_pages else ""
        password = self.password.get() if cls.supports_password else ""
        try:
            validate_page_range_syntax(page_range)
        except ValueError as e:
            messagebox.showerror(APP_TITLE, f"Pages: {e}")
            return
        if self.out_mode.get() == "custom":
            if not self.out_dir.get().strip():
                messagebox.showerror(APP_TITLE, "Choose an output folder.")
                return
            self.last_out_dir = Path(self.out_dir.get()).expanduser()
        else:
            self.last_out_dir = self.files[0].parent

        for p in self.files:
            iid = self.item_for[p]
            self.tree.set(iid, "status", "Pending")
            self.tree.item(iid, tags=())
        jobs = self._plan_jobs()
        self.progress.configure(maximum=len(jobs), value=0)
        self.stop_flag.clear()
        self.convert_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self.open_btn.configure(state="disabled")
        extra = f", pages: {page_range}" if page_range.strip() else ""
        self._log(f"Starting {len(jobs)} file(s) with engine: {engine}{extra}")

        self.worker = threading.Thread(
            target=self._run,
            args=(jobs, cls, self.overwrite.get(), page_range, password),
            daemon=True)
        self.worker.start()

    def stop(self):
        self.stop_flag.set()
        self.stop_btn.configure(state="disabled")
        self._log("Stop requested — finishing current file…")

    def _run(self, jobs, cls, overwrite, page_range, password):
        """Background thread. Talks to the GUI only through self.msg_q."""
        ok = err = skip = 0
        t0 = time.time()
        try:
            with cls(page_range=page_range, password=password) as conv:
                for i, (src, dst) in enumerate(jobs, 1):
                    if self.stop_flag.is_set():
                        raise StopRequested
                    self.msg_q.put(("status", src, "Converting…", ""))
                    if dst.exists() and not overwrite:
                        skip += 1
                        self.msg_q.put(("status", src, "Skipped (exists)", "skip"))
                        self.msg_q.put(("log", f"SKIP  {src.name} — Word file already exists"))
                    else:
                        try:
                            dst.parent.mkdir(parents=True, exist_ok=True)
                            f0 = time.time()
                            conv.convert(src, dst)
                            ok += 1
                            self.msg_q.put(("status", src, "✔ Done", "ok"))
                            self.msg_q.put(("log", f"OK    {src.name} → {dst} "
                                                   f"({time.time() - f0:.1f}s)"))
                        except Exception as e:  # keep going on errors
                            err += 1
                            self.msg_q.put(("status", src, "✖ Error", "err"))
                            self.msg_q.put(("log", f"ERROR {src.name}: {e}"))
                    self.msg_q.put(("progress", i))
        except StopRequested:
            self.msg_q.put(("log", "Stopped by user."))
        except Exception as e:
            self.msg_q.put(("log", f"Engine failed to start: {e}"))
            err += 1
        dt = time.time() - t0
        self.msg_q.put(("done", ok, err, skip, dt))

    def _poll_queue(self):
        try:
            while True:
                msg = self.msg_q.get_nowait()
                kind = msg[0]
                if kind == "status":
                    _, src, text, tag = msg
                    iid = self.item_for.get(src)
                    if iid:
                        self.tree.set(iid, "status", text)
                        self.tree.item(iid, tags=(tag,) if tag else ())
                        self.tree.see(iid)
                elif kind == "progress":
                    self.progress["value"] = msg[1]
                    self.status_lbl.configure(
                        text=f"{msg[1]} / {int(self.progress['maximum'])} processed")
                elif kind == "log":
                    self._log(msg[1])
                elif kind == "done":
                    _, ok, err, skip, dt = msg
                    summary = f"Finished in {dt:.1f}s — {ok} converted, {skip} skipped, {err} failed."
                    self.status_lbl.configure(text=summary)
                    self._log(summary)
                    self.convert_btn.configure(state="normal")
                    self.stop_btn.configure(state="disabled")
                    self.open_btn.configure(state="normal")
                    if err:
                        messagebox.showwarning(APP_TITLE, summary + "\n\nSee the log for details.")
                    else:
                        messagebox.showinfo(APP_TITLE, summary +
                                            "\n\nTip: double-click a file in the list to open it.")
        except queue.Empty:
            pass
        self.after(100, self._poll_queue)

    def _log(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", time.strftime("[%H:%M:%S] ") + text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    @staticmethod
    def _open_path(p):
        if SYSTEM == "Windows":
            os.startfile(str(p))  # type: ignore[attr-defined]
        elif SYSTEM == "Darwin":
            subprocess.Popen(["open", str(p)])
        else:
            subprocess.Popen(["xdg-open", str(p)])

    def _open_result(self, _event=None):
        """Double-click a row: open its Word file if it exists."""
        sel = self.tree.selection()
        if not sel:
            return
        for src, iid in self.item_for.items():
            if iid == sel[0]:
                dst = getattr(self, "result_for", {}).get(src)
                if dst and dst.exists():
                    self._open_path(dst)
                return

    def open_output(self):
        d = self.last_out_dir
        if d and Path(d).exists():
            self._open_path(d)


def main():
    if SYSTEM == "Windows":
        try:  # crisp text on high-DPI screens
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    app = App()
    # Files/folders passed on the command line (e.g. from Windows "Send to")
    for arg in sys.argv[1:]:
        p = Path(arg)
        if p.is_dir():
            root = p.resolve()
            app._add_paths(sorted(x for x in root.rglob("*") if x.is_file()), root=root)
        elif p.is_file():
            app._add_paths([p])
    app.mainloop()


if __name__ == "__main__":
    main()
