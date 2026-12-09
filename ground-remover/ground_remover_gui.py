#!/usr/bin/env python3
"""
Ground Remover - desktop window for ground_remover.py

Pick a LAS or LAZ point cloud, choose the scan type, press Run. The result is
saved in the same format as the input (LAS -> LAS, LAZ -> LAZ), keeping the
point format, coordinate system and all attributes, so it opens directly in
Agisoft Metashape and other LAS tools. Needs ground_remover.py in the same folder. Start it with the launcher for your system, or:
    python ground_remover_gui.py
"""

import os
import queue
import subprocess
import sys
import threading
import traceback

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

LAS_EXT = (".las", ".laz")
CLOUD_TYPES = [("LAS / LAZ point clouds", "*.las *.laz"),
               ("LAS", "*.las"), ("LAZ", "*.laz")]


def same_format(path, src):
    """Return path with the input's extension (LAS -> LAS, LAZ -> LAZ)."""
    src_ext = os.path.splitext(src)[1].lower()
    stem, ext = os.path.splitext(path)
    return path if ext.lower() == src_ext else stem + src_ext
SCAN_TYPES = {  # label -> preset name in ground_remover.PRESETS
    "Airborne lidar (plane)": "airborne",
    "Drone / UAV": "drone",
    "Terrestrial / mobile scanner": "terrestrial",
}
PARAMS = [  # (key, label, help)
    ("cell", "Cell size", "Grid cell; about 2-3x the point spacing"),
    ("max_window", "Max window", "Wider than the largest building"),
    ("slope", "Terrain slope", "Rise/run; raise for hilly ground"),
    ("ground_thresh", "Ground threshold", "Height above terrain still counted as ground"),
]
ADVANCED = [
    ("init_dist", "First-step height", 0.15, "Height threshold of the smallest window"),
    ("max_dist", "Max step height", 2.5, "Cap on the height threshold; raise for steep terrain"),
    ("low_noise", "Low-noise depth", 0.5, "Points this far below the terrain are noise"),
]


class QueueWriter:
    """File-like object that sends printed text to the window."""

    def __init__(self, q):
        self.q = q

    def write(self, s):
        if s:
            self.q.put(("log", s))

    def flush(self):
        pass


class App(tk.Tk):
    def __init__(self, gr):
        super().__init__()
        self.gr = gr
        self.title("Ground Remover")
        self.minsize(640, 560)
        self.q = queue.Queue()
        self.running = False
        self.last_output = None

        style = ttk.Style(self)
        if "clam" in style.theme_names() and sys.platform.startswith("linux"):
            style.theme_use("clam")
        style.configure("Run.TButton", font=("TkDefaultFont", 11, "bold"), padding=6)

        outer = ttk.Frame(self, padding=12)
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)

        # ---- files -------------------------------------------------------
        files = ttk.LabelFrame(outer, text="Files", padding=8)
        files.grid(row=0, column=0, sticky="ew")
        files.columnconfigure(1, weight=1)
        self.in_var = tk.StringVar()
        self.out_var = tk.StringVar()
        ttk.Label(files, text="Input LAS / LAZ").grid(row=0, column=0, sticky="w", padx=(0, 8))
        ttk.Entry(files, textvariable=self.in_var).grid(row=0, column=1, sticky="ew")
        ttk.Button(files, text="Browse...", command=self.pick_input).grid(row=0, column=2, padx=(6, 0))
        ttk.Label(files, text="Output (no ground)").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=(6, 0))
        ttk.Entry(files, textvariable=self.out_var).grid(row=1, column=1, sticky="ew", pady=(6, 0))
        ttk.Button(files, text="Save as...", command=self.pick_output).grid(row=1, column=2, padx=(6, 0), pady=(6, 0))

        # ---- settings ----------------------------------------------------
        sets = ttk.LabelFrame(outer, text="Settings", padding=8)
        sets.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        sets.columnconfigure(3, weight=1)
        ttk.Label(sets, text="Scan type").grid(row=0, column=0, sticky="w")
        self.scan_var = tk.StringVar(value=list(SCAN_TYPES)[0])
        cb = ttk.Combobox(sets, textvariable=self.scan_var, values=list(SCAN_TYPES),
                          state="readonly", width=28)
        cb.grid(row=0, column=1, columnspan=3, sticky="w", pady=(0, 6))
        cb.bind("<<ComboboxSelected>>", lambda e: self.apply_preset())

        self.vars = {}
        for i, (key, label, hint) in enumerate(PARAMS, start=1):
            ttk.Label(sets, text=label).grid(row=i, column=0, sticky="w")
            v = tk.StringVar()
            ttk.Spinbox(sets, textvariable=v, from_=0.0, to=1000.0, increment=0.05,
                        width=9).grid(row=i, column=1, sticky="w", padx=(8, 4), pady=2)
            ttk.Label(sets, text="m" if key != "slope" else "").grid(row=i, column=2, sticky="w")
            ttk.Label(sets, text=hint, foreground="#666").grid(row=i, column=3, sticky="w", padx=(10, 0))
            self.vars[key] = v

        self.adv_shown = tk.BooleanVar(value=False)
        ttk.Checkbutton(sets, text="Advanced", variable=self.adv_shown,
                        command=self.toggle_advanced).grid(row=10, column=0, sticky="w", pady=(6, 0))
        self.adv = ttk.Frame(sets)
        self.adv.columnconfigure(3, weight=1)
        for i, (key, label, default, hint) in enumerate(ADVANCED):
            ttk.Label(self.adv, text=label).grid(row=i, column=0, sticky="w")
            v = tk.StringVar(value=str(default))
            ttk.Spinbox(self.adv, textvariable=v, from_=0.0, to=100.0, increment=0.05,
                        width=9).grid(row=i, column=1, sticky="w", padx=(8, 4), pady=2)
            ttk.Label(self.adv, text="m").grid(row=i, column=2, sticky="w")
            ttk.Label(self.adv, text=hint, foreground="#666").grid(row=i, column=3, sticky="w", padx=(10, 0))
            self.vars[key] = v
        self.apply_preset()

        # ---- extra outputs -----------------------------------------------
        ext = ttk.LabelFrame(outer, text="Also save", padding=8)
        ext.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        self.opt = {k: tk.BooleanVar(value=d) for k, d in
                    [("ground", False), ("classified", False), ("dtm", False),
                     ("hag", False), ("keep_low", False)]}
        checks = [("ground", "Removed ground points  (_ground)"),
                  ("classified", "All points, ground = class 2  (_classified)"),
                  ("dtm", "Terrain model grid  (_dtm.asc)"),
                  ("hag", "Height-above-ground value on each point"),
                  ("keep_low", "Keep points below the ground (low noise)")]
        for i, (k, text) in enumerate(checks):
            ttk.Checkbutton(ext, text=text, variable=self.opt[k]).grid(
                row=i // 2, column=i % 2, sticky="w", padx=(0, 20), pady=1)

        # ---- run + log ---------------------------------------------------
        bar = ttk.Frame(outer)
        bar.grid(row=3, column=0, sticky="ew", pady=(12, 6))
        bar.columnconfigure(1, weight=1)
        self.run_btn = ttk.Button(bar, text="Remove ground", style="Run.TButton",
                                  command=self.run)
        self.run_btn.grid(row=0, column=0)
        self.progress = ttk.Progressbar(bar, mode="indeterminate")
        self.progress.grid(row=0, column=1, sticky="ew", padx=10)
        self.open_btn = ttk.Button(bar, text="Open folder", command=self.open_folder,
                                   state="disabled")
        self.open_btn.grid(row=0, column=2)

        logf = ttk.Frame(outer)
        logf.grid(row=4, column=0, sticky="nsew")
        outer.rowconfigure(4, weight=1)
        self.log = tk.Text(logf, height=12, wrap="word", font="TkFixedFont",
                           state="disabled", background="#fafafa")
        sb = ttk.Scrollbar(logf, command=self.log.yview)
        self.log.configure(yscrollcommand=sb.set)
        self.log.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.status = tk.StringVar(value="Choose an input LAS / LAZ file to start.")
        ttk.Label(outer, textvariable=self.status).grid(row=5, column=0, sticky="w", pady=(6, 0))

        self.after(100, self.poll)

    # ---- helpers ---------------------------------------------------------
    def apply_preset(self):
        p = self.gr.PRESETS[SCAN_TYPES[self.scan_var.get()]]
        for key, _, _ in PARAMS:
            self.vars[key].set(f"{p[key]:g}")

    def toggle_advanced(self):
        if self.adv_shown.get():
            self.adv.grid(row=11, column=0, columnspan=4, sticky="ew", pady=(4, 0))
        else:
            self.adv.grid_remove()

    def pick_input(self):
        f = filedialog.askopenfilename(title="Choose a LAS or LAZ point cloud",
                                       filetypes=CLOUD_TYPES)
        if f:
            self.in_var.set(f)
            stem, ext = os.path.splitext(f)
            self.out_var.set(f"{stem}_noground{ext}")
            self.status.set("Ready - press Remove ground.")

    def pick_output(self):
        src = self.in_var.get().strip()
        if not src:
            messagebox.showinfo("Ground Remover", "Choose the input LAS / LAZ first.",
                                parent=self)
            return
        ext = os.path.splitext(src)[1].lower()
        cur = self.out_var.get() or src
        f = filedialog.asksaveasfilename(
            title=f"Save the cloud without ground as {ext[1:].upper()}",
            defaultextension=ext, initialdir=os.path.dirname(cur) or None,
            initialfile=os.path.basename(cur),
            filetypes=[(f"{ext[1:].upper()} point cloud", f"*{ext}")])
        if f:
            self.out_var.set(same_format(f, src))

    def write_log(self, text, clear=False):
        self.log.configure(state="normal")
        if clear:
            self.log.delete("1.0", "end")
        self.log.insert("end", text)
        self.log.see("end")
        self.log.configure(state="disabled")

    def build_args(self):
        src = self.in_var.get().strip()
        if not src or not os.path.isfile(src):
            raise ValueError("Choose an input LAS / LAZ file that exists.")
        if os.path.splitext(src)[1].lower() not in LAS_EXT:
            raise ValueError("The input must be a .las or .laz file.")
        out = self.out_var.get().strip()
        if not out:
            stem, e = os.path.splitext(src)
            out = f"{stem}_noground{e}"
        out = same_format(out, src)           # LAS -> LAS, LAZ -> LAZ
        self.out_var.set(out)
        if os.path.abspath(out) == os.path.abspath(src):
            raise ValueError("The output must be a different file from the input.")
        args = [src, "-o", out]
        for key, flag in [("cell", "--cell"), ("max_window", "--max-window"),
                          ("slope", "--slope"), ("ground_thresh", "--ground-thresh"),
                          ("init_dist", "--init-dist"), ("max_dist", "--max-dist"),
                          ("low_noise", "--low-noise")]:
            txt = self.vars[key].get().strip().replace(",", ".")
            try:
                val = float(txt)
            except ValueError:
                raise ValueError(f"'{txt}' is not a number.")
            if val < 0 or (key == "cell" and val == 0):
                raise ValueError(f"{flag[2:]} must be positive.")
            args += [flag, repr(val)]
        stem, e = os.path.splitext(out)
        base = stem[:-9] if stem.endswith("_noground") else stem
        if self.opt["ground"].get():
            args += ["--ground-out", f"{base}_ground{e}"]
        if self.opt["classified"].get():
            args += ["--classified-out", f"{base}_classified{e}"]
        if self.opt["dtm"].get():
            args += ["--dtm-out", f"{base}_dtm.asc"]
        if self.opt["hag"].get():
            args.append("--hag")
        if self.opt["keep_low"].get():
            args.append("--keep-low-noise")
        return args, out

    # ---- running ---------------------------------------------------------
    def run(self):
        if self.running:
            return
        try:
            args, out = self.build_args()
        except ValueError as e:
            messagebox.showwarning("Ground Remover", str(e), parent=self)
            return
        self.running = True
        self.last_output = out
        self.run_btn.configure(state="disabled")
        self.open_btn.configure(state="disabled")
        self.progress.start(12)
        self.status.set("Working...")
        self.write_log("", clear=True)
        threading.Thread(target=self.worker, args=(args,), daemon=True).start()

    def worker(self, args):
        old_out, old_err = sys.stdout, sys.stderr
        sys.stdout = sys.stderr = QueueWriter(self.q)
        ok, msg = False, ""
        try:
            self.gr.main(args)
            ok = True
        except SystemExit as e:  # the tool exits with a message on bad input
            code = e.code
            ok = code in (None, 0)
            msg = "" if ok else str(code)
        except MemoryError:
            msg = "Not enough memory for this cloud - split it into tiles or use a larger cell size."
        except Exception as e:
            msg = f"{type(e).__name__}: {e}"
            self.q.put(("log", "\n" + traceback.format_exc()))
        finally:
            sys.stdout, sys.stderr = old_out, old_err
        self.q.put(("done", (ok, msg)))

    def poll(self):
        try:
            while True:
                kind, val = self.q.get_nowait()
                if kind == "log":
                    self.write_log(val)
                else:
                    self.finish(*val)
        except queue.Empty:
            pass
        self.after(100, self.poll)

    def finish(self, ok, msg):
        self.running = False
        self.progress.stop()
        self.run_btn.configure(state="normal")
        if ok:
            self.status.set(f"Done - saved {os.path.basename(self.last_output)}")
            self.open_btn.configure(state="normal")
        else:
            self.write_log(f"\nERROR: {msg}\n")
            self.status.set("Failed - see the message above.")
            messagebox.showerror("Ground Remover", msg or "Failed.", parent=self)

    def open_folder(self):
        folder = os.path.dirname(os.path.abspath(self.last_output or self.in_var.get()))
        try:
            if sys.platform.startswith("win"):
                os.startfile(folder)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", folder])
            else:
                subprocess.Popen(["xdg-open", folder])
        except Exception as e:
            messagebox.showinfo("Ground Remover", f"Output folder:\n{folder}\n\n({e})", parent=self)


def main():
    if sys.platform.startswith("win"):
        try:  # sharp text on high-DPI screens
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    missing = []
    for mod, pkg in [("numpy", "numpy"), ("scipy", "scipy"),
                     ("laspy", "laspy[lazrs]"), ("plyfile", "plyfile")]:
        try:
            __import__(mod)
        except ImportError:
            missing.append(pkg)
    if missing:
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror(
            "Ground Remover - missing packages",
            "Install these Python packages first:\n\n"
            f"    python -m pip install {' '.join(missing)}\n\n"
            "(or start it with the .bat / .command launcher in its folder, which installs them)")
        sys.exit(1)
    try:
        import ground_remover as gr
    except ImportError:
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("Ground Remover",
                             "ground_remover.py must be in the same folder as this file.")
        sys.exit(1)
    app = App(gr)
    # a cloud dropped on the program (or given on the command line) is pre-filled
    if (len(sys.argv) > 1 and os.path.isfile(sys.argv[1])
            and os.path.splitext(sys.argv[1])[1].lower() in LAS_EXT):
        src = os.path.abspath(sys.argv[1])
        stem, ext = os.path.splitext(src)
        app.in_var.set(src)
        app.out_var.set(f"{stem}_noground{ext}")
        app.status.set("Ready - press Remove ground.")
    icon = os.path.join(HERE, "ground_remover.ico")
    if sys.platform.startswith("win") and os.path.isfile(icon):
        try:
            app.iconbitmap(icon)
        except Exception:
            pass
    app.mainloop()


if __name__ == "__main__":
    main()
