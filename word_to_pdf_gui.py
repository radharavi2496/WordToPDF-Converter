#!/usr/bin/env python3
"""
Bulk Word -> PDF Converter (GUI)
================================

A small desktop tool to convert many Word documents to PDF in one go.

Supported input:  .docx  .doc  .docm  .dotx  .rtf  .odt
Conversion engines (picked automatically, or choose one):
  1. Microsoft Word  - Windows only, best fidelity. Needs:  pip install pywin32
  2. docx2pdf        - Windows / macOS with Word installed. Needs: pip install docx2pdf
  3. LibreOffice     - Windows / macOS / Linux, free. Install from libreoffice.org

Run:
    python word_to_pdf_gui.py

Only the Python standard library (tkinter) is needed for the window itself.
"""

import os
import sys
import queue
import shutil
import platform
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import tkinter as tk
from tkinter import ttk, filedialog, messagebox

APP_TITLE = "Bulk Word → PDF Converter"
SUPPORTED_EXT = {".docx", ".doc", ".docm", ".dotx", ".rtf", ".odt"}
SYSTEM = platform.system()  # 'Windows', 'Darwin', 'Linux'


# --------------------------------------------------------------------------
# Engine detection
# --------------------------------------------------------------------------
def find_soffice():
    """Return the path to LibreOffice's soffice executable, or None."""
    for name in ("soffice", "libreoffice"):
        p = shutil.which(name)
        if p:
            return p
    candidates = []
    if SYSTEM == "Windows":
        for env in ("PROGRAMFILES", "PROGRAMFILES(X86)"):
            base = os.environ.get(env)
            if base:
                candidates.append(Path(base) / "LibreOffice" / "program" / "soffice.exe")
    elif SYSTEM == "Darwin":
        candidates.append(Path("/Applications/LibreOffice.app/Contents/MacOS/soffice"))
    else:
        candidates += [Path("/usr/bin/soffice"), Path("/usr/local/bin/soffice"),
                       Path("/opt/libreoffice/program/soffice"),
                       Path("/snap/bin/libreoffice")]
    for c in candidates:
        if c.exists():
            return str(c)
    return None


def has_word_com():
    if SYSTEM != "Windows":
        return False
    try:
        import win32com.client  # noqa: F401
        return True
    except ImportError:
        return False


def has_docx2pdf():
    if SYSTEM not in ("Windows", "Darwin"):
        return False
    try:
        import docx2pdf  # noqa: F401
        return True
    except ImportError:
        return False


def available_engines():
    engines = []
    if has_word_com():
        engines.append("Microsoft Word")
    if has_docx2pdf():
        engines.append("docx2pdf")
    if find_soffice():
        engines.append("LibreOffice")
    return engines


# --------------------------------------------------------------------------
# Converters (each one handles a whole batch so it can reuse resources)
# --------------------------------------------------------------------------
class StopRequested(Exception):
    pass


class WordComConverter:
    """Uses one hidden Word instance for the whole batch (fast)."""
    WD_EXPORT_FORMAT_PDF = 17

    def __enter__(self):
        import pythoncom
        import win32com.client
        pythoncom.CoInitialize()
        self.word = win32com.client.DispatchEx("Word.Application")
        self.word.Visible = False
        self.word.DisplayAlerts = 0
        return self

    def convert(self, src: Path, dst: Path):
        doc = self.word.Documents.Open(
            str(src), ConfirmConversions=False, ReadOnly=True,
            AddToRecentFiles=False, Visible=False)
        try:
            doc.ExportAsFixedFormat(
                OutputFileName=str(dst),
                ExportFormat=self.WD_EXPORT_FORMAT_PDF,
                OpenAfterExport=False,
                OptimizeFor=0,          # print quality
                CreateBookmarks=1,      # bookmarks from headings
                DocStructureTags=True,
                BitmapMissingFonts=True)
        finally:
            doc.Close(SaveChanges=False)

    def __exit__(self, *exc):
        try:
            self.word.Quit()
        except Exception:
            pass
        import pythoncom
        pythoncom.CoUninitialize()


class Docx2PdfConverter:
    def __enter__(self):
        if SYSTEM == "Windows":
            import pythoncom
            pythoncom.CoInitialize()
        from docx2pdf import convert
        self._convert = convert
        return self

    def convert(self, src: Path, dst: Path):
        self._convert(str(src), str(dst))

    def __exit__(self, *exc):
        if SYSTEM == "Windows":
            import pythoncom
            pythoncom.CoUninitialize()


class LibreOfficeConverter:
    """Runs soffice headless with a private profile so it never clashes
    with a LibreOffice window the user already has open."""

    def __init__(self, timeout=180):
        self.timeout = timeout

    def __enter__(self):
        self.soffice = find_soffice()
        if not self.soffice:
            raise RuntimeError("LibreOffice (soffice) not found.")
        self.profile = tempfile.mkdtemp(prefix="w2p_lo_profile_")
        self.tmp_out = tempfile.mkdtemp(prefix="w2p_lo_out_")
        return self

    def convert(self, src: Path, dst: Path):
        cmd = [self.soffice,
               f"-env:UserInstallation={Path(self.profile).as_uri()}",
               "--headless", "--norestore", "--nolockcheck",
               "--convert-to", "pdf", "--outdir", self.tmp_out, str(src)]
        kwargs = {}
        if SYSTEM == "Windows":
            kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             timeout=self.timeout, **kwargs)
        produced = Path(self.tmp_out) / (src.stem + ".pdf")
        if not produced.exists():
            msg = (res.stderr or res.stdout).decode(errors="ignore").strip()
            raise RuntimeError(msg or "LibreOffice produced no output.")
        shutil.move(str(produced), str(dst))

    def __exit__(self, *exc):
        shutil.rmtree(self.profile, ignore_errors=True)
        shutil.rmtree(self.tmp_out, ignore_errors=True)


ENGINE_CLASSES = {
    "Microsoft Word": WordComConverter,
    "docx2pdf": Docx2PdfConverter,
    "LibreOffice": LibreOfficeConverter,
}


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
        self.geometry("900x620")
        self.minsize(760, 520)

        self.files = []                # list[Path]
        self.item_for = {}             # Path -> treeview item id
        self._roots = {}               # Path -> folder it was added from
        self.msg_q = queue.Queue()
        self.worker = None
        self.stop_flag = threading.Event()

        self.engines = available_engines()
        self.engine_var = tk.StringVar(value="Auto")
        self.out_mode = tk.StringVar(value="same")   # 'same' | 'custom'
        self.out_dir = tk.StringVar(value="")
        self.recursive = tk.BooleanVar(value=True)
        self.overwrite = tk.BooleanVar(value=False)
        self.keep_tree = tk.BooleanVar(value=True)
        self.last_out_dir = None

        self._build_ui()
        self.after(100, self._poll_queue)

        if not self.engines:
            messagebox.showwarning(
                "No converter found",
                "No conversion engine was detected.\n\n"
                "Install ONE of the following, then restart:\n"
                "  • Windows + MS Word:  pip install pywin32\n"
                "  • Windows/macOS + MS Word:  pip install docx2pdf\n"
                "  • Any OS (free):  LibreOffice from libreoffice.org")

    # ---------- layout ----------
    def _build_ui(self):
        pad = {"padx": 8, "pady": 4}
        style = ttk.Style(self)
        if "clam" in style.theme_names() and SYSTEM == "Linux":
            style.theme_use("clam")

        # Top buttons
        top = ttk.Frame(self)
        top.pack(fill="x", **pad)
        ttk.Button(top, text="➕ Add Files…", command=self.add_files).pack(side="left")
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

        # Options
        opt = ttk.LabelFrame(self, text="Options")
        opt.pack(fill="x", **pad)

        ttk.Label(opt, text="Engine:").grid(row=0, column=0, sticky="w", padx=6, pady=4)
        engine_choices = ["Auto"] + self.engines
        ttk.Combobox(opt, textvariable=self.engine_var, values=engine_choices,
                     state="readonly", width=18).grid(row=0, column=1, sticky="w")
        detected = ", ".join(self.engines) if self.engines else "none"
        ttk.Label(opt, text=f"Detected: {detected}", foreground="#666").grid(
            row=0, column=2, columnspan=3, sticky="w", padx=8)

        ttk.Radiobutton(opt, text="Save PDF next to each Word file", value="same",
                        variable=self.out_mode, command=self._toggle_out).grid(
            row=1, column=0, columnspan=2, sticky="w", padx=6)
        ttk.Radiobutton(opt, text="Save all PDFs to:", value="custom",
                        variable=self.out_mode, command=self._toggle_out).grid(
            row=2, column=0, sticky="w", padx=6)
        self.out_entry = ttk.Entry(opt, textvariable=self.out_dir, width=60)
        self.out_entry.grid(row=2, column=1, columnspan=3, sticky="we", pady=2)
        self.out_btn = ttk.Button(opt, text="Browse…", command=self.pick_out_dir)
        self.out_btn.grid(row=2, column=4, padx=6)
        self.keep_chk = ttk.Checkbutton(opt, text="Keep subfolder structure (for added folders)",
                                        variable=self.keep_tree)
        self.keep_chk.grid(row=3, column=1, columnspan=3, sticky="w")
        ttk.Checkbutton(opt, text="Overwrite existing PDFs", variable=self.overwrite).grid(
            row=4, column=0, columnspan=2, sticky="w", padx=6, pady=(0, 6))
        opt.columnconfigure(3, weight=1)
        self._toggle_out()

        # Progress + action buttons
        bot = ttk.Frame(self)
        bot.pack(fill="x", **pad)
        self.progress = ttk.Progressbar(bot, mode="determinate")
        self.progress.pack(fill="x", side="top", pady=(0, 4))
        self.status_lbl = ttk.Label(bot, text="Add Word files or a folder to begin.")
        self.status_lbl.pack(side="left")
        self.open_btn = ttk.Button(bot, text="Open Output Folder", command=self.open_output,
                                   state="disabled")
        self.open_btn.pack(side="right")
        self.stop_btn = ttk.Button(bot, text="■ Stop", command=self.stop, state="disabled")
        self.stop_btn.pack(side="right", padx=4)
        self.convert_btn = ttk.Button(bot, text="▶ Convert to PDF", command=self.start)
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

    # ---------- file list ----------
    def _add_paths(self, paths, root=None):
        added = 0
        for p in paths:
            p = Path(p).resolve()
            if p.suffix.lower() not in SUPPORTED_EXT or p.name.startswith("~$"):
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
            title="Select Word documents",
            filetypes=[("Word documents", "*.docx *.doc *.docm *.dotx *.rtf *.odt"),
                       ("All files", "*.*")])
        if paths:
            self._add_paths(paths)

    def add_folder(self):
        folder = filedialog.askdirectory(title="Select a folder with Word documents")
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
            dst = dst_dir / (src.stem + ".pdf")
            # avoid two sources writing to the same PDF in one batch
            n = 1
            while str(dst).lower() in used:
                dst = dst_dir / f"{src.stem} ({n}).pdf"
                n += 1
            used.add(str(dst).lower())
            jobs.append((src, dst))
        return jobs

    def start(self):
        if self._busy():
            return
        if not self.files:
            messagebox.showinfo(APP_TITLE, "Add some Word files first.")
            return
        engine = self._resolve_engine()
        if not engine:
            messagebox.showerror(APP_TITLE, "No conversion engine is available. "
                                 "Install pywin32, docx2pdf, or LibreOffice.")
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
        self._log(f"Starting {len(jobs)} file(s) with engine: {engine}")

        self.worker = threading.Thread(
            target=self._run, args=(jobs, engine, self.overwrite.get()), daemon=True)
        self.worker.start()

    def stop(self):
        self.stop_flag.set()
        self.stop_btn.configure(state="disabled")
        self._log("Stop requested — finishing current file…")

    def _run(self, jobs, engine, overwrite):
        """Background thread. Talks to the GUI only through self.msg_q."""
        ok = err = skip = 0
        t0 = time.time()
        try:
            with ENGINE_CLASSES[engine]() as conv:
                for i, (src, dst) in enumerate(jobs, 1):
                    if self.stop_flag.is_set():
                        raise StopRequested
                    self.msg_q.put(("status", src, "Converting…", ""))
                    if dst.exists() and not overwrite:
                        skip += 1
                        self.msg_q.put(("status", src, "Skipped (exists)", "skip"))
                        self.msg_q.put(("log", f"SKIP  {src.name} — PDF already exists"))
                    else:
                        try:
                            dst.parent.mkdir(parents=True, exist_ok=True)
                            conv.convert(src, dst)
                            ok += 1
                            self.msg_q.put(("status", src, "✔ Done", "ok"))
                            self.msg_q.put(("log", f"OK    {src.name} → {dst}"))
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
                        messagebox.showinfo(APP_TITLE, summary)
        except queue.Empty:
            pass
        self.after(100, self._poll_queue)

    def _log(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", time.strftime("[%H:%M:%S] ") + text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def open_output(self):
        d = self.last_out_dir
        if not d or not Path(d).exists():
            return
        if SYSTEM == "Windows":
            os.startfile(str(d))  # type: ignore[attr-defined]
        elif SYSTEM == "Darwin":
            subprocess.Popen(["open", str(d)])
        else:
            subprocess.Popen(["xdg-open", str(d)])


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
