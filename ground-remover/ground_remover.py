#!/usr/bin/env python3
"""
ground_remover.py - classify ground points in a point cloud and remove them.

How it works
------------
1. The cloud is rasterised into a grid that keeps the lowest point of each cell.
2. Isolated low outliers (points far below their neighbours) are ignored.
3. A Progressive Morphological Filter (Zhang et al., 2003) opens that surface
   with growing windows; cells that stick up too far above the opened surface
   (buildings, trees, cars...) are marked non-ground.
4. The remaining ground cells are interpolated into a terrain model (DTM).
5. Every point gets a height above ground (HAG). Points within
   --ground-thresh of the DTM are "pure ground" and are removed; points far
   below it are low noise; everything else is kept.

Formats: .las .laz .ply .pcd (ascii / binary) .txt .xyz .csv .pts
Units:   parameters are in the units of the cloud (normally metres).

Examples
--------
  python ground_remover.py scan.laz
  python ground_remover.py scan.las -o objects.las --ground-out ground.las
  python ground_remover.py scan.laz --classify          (keep all, ground = class 2)
  python ground_remover.py scan.laz --classify --denoise   (+ noise = class 7)
  python ground_remover.py drone.ply --preset drone --hag
  python ground_remover.py street.pcd --preset terrestrial --classified-out all.pcd
"""

import argparse
import copy
import io
import os
import sys
import time

import numpy as np
from scipy import ndimage
from scipy.interpolate import LinearNDInterpolator
from scipy.spatial import Delaunay

try:
    import laspy
except ImportError:  # only needed for .las / .laz
    laspy = None
try:
    import plyfile
except ImportError:  # only needed for .ply
    plyfile = None

TXT_EXT = {".txt", ".xyz", ".csv", ".pts", ".asc"}
LAS_EXT = {".las", ".laz"}

NONGROUND, GROUND, LOW_NOISE = 0, 1, 2

PRESETS = {
    # cell, max_window, slope, ground_thresh
    "airborne":    dict(cell=1.0,  max_window=40.0, slope=0.15, ground_thresh=0.20),
    "drone":       dict(cell=0.5,  max_window=30.0, slope=0.20, ground_thresh=0.15),
    "terrestrial": dict(cell=0.25, max_window=15.0, slope=0.30, ground_thresh=0.10),
}


# --------------------------------------------------------------------------
# Point cloud container
# --------------------------------------------------------------------------
class Cloud:
    """Columns of a point cloud (dict name -> 1-D array) plus the original
    LAS record when the source was LAS/LAZ, so no attribute is lost."""

    def __init__(self, cols, fmt, las=None, ascii=False):
        self.cols = cols
        self.fmt = fmt
        self.las = las
        self.ascii = ascii

    def __len__(self):
        return len(self.cols["x"])

    @property
    def xyz(self):
        return np.column_stack(
            [self.cols["x"], self.cols["y"], self.cols["z"]]
        ).astype(np.float64)

    def subset(self, mask):
        cols = {k: v[mask] for k, v in self.cols.items()}
        las = None
        if self.las is not None:
            las = laspy.LasData(copy.deepcopy(self.las.header))
            las.points = self.las.points[mask].copy()
        return Cloud(cols, self.fmt, las, self.ascii)


# --------------------------------------------------------------------------
# Readers
# --------------------------------------------------------------------------
def _need(mod, name, ext):
    if mod is None:
        sys.exit(f"Reading/writing {ext} needs '{name}':  pip install {name}")


def read_cloud(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in LAS_EXT:
        return read_las(path)
    if ext == ".ply":
        return read_ply(path)
    if ext == ".pcd":
        return read_pcd(path)
    if ext in TXT_EXT:
        return read_txt(path)
    sys.exit(f"Unsupported input format: {ext}")


def read_las(path):
    _need(laspy, "laspy[lazrs]", ".las/.laz")
    las = laspy.read(path)
    cols = {"x": np.asarray(las.x), "y": np.asarray(las.y), "z": np.asarray(las.z)}
    dims = set(las.point_format.dimension_names)
    for d in ("intensity", "classification", "return_number",
              "number_of_returns", "red", "green", "blue"):
        if d in dims:
            cols[d] = np.asarray(las[d])
    for d in las.point_format.extra_dimension_names:
        a = np.asarray(las[d])
        if a.ndim == 1:
            cols[d] = a
    return Cloud(cols, "las", las=las)


def read_ply(path):
    _need(plyfile, "plyfile", ".ply")
    ply = plyfile.PlyData.read(path)
    v = ply["vertex"].data
    names = v.dtype.names
    for c in "xyz":
        if c not in names:
            sys.exit(f"PLY vertex element has no '{c}' property")
    cols = {n: np.asarray(v[n]) for n in names}
    return Cloud(cols, "ply", ascii=ply.text)


_PCD_TYPES = {("F", 4): "f4", ("F", 8): "f8",
              ("I", 1): "i1", ("I", 2): "i2", ("I", 4): "i4", ("I", 8): "i8",
              ("U", 1): "u1", ("U", 2): "u2", ("U", 4): "u4", ("U", 8): "u8"}


def read_pcd(path):
    header = {}
    with open(path, "rb") as f:
        while True:
            line = f.readline()
            if not line:
                sys.exit("PCD header ended before DATA line")
            s = line.decode("ascii", "ignore").strip()
            if not s or s.startswith("#"):
                continue
            key, *vals = s.split()
            header[key.upper()] = vals
            if key.upper() == "DATA":
                break
        body = f.read()

    fields = header["FIELDS"]
    sizes = [int(s) for s in header["SIZE"]]
    types = [t.upper() for t in header["TYPE"]]
    counts = [int(c) for c in header.get("COUNT", ["1"] * len(fields))]
    npts = int(header["POINTS"][0])
    mode = header["DATA"][0].lower()

    dtype, pad = [], 0
    for name, size, typ, cnt in zip(fields, sizes, types, counts):
        base = "<" + _PCD_TYPES[(typ, size)]
        for j in range(cnt):
            n = name if cnt == 1 else f"{name}_{j}"
            if name == "_":
                n = f"_pad{pad}"
                pad += 1
            dtype.append((n, base))
    dt = np.dtype(dtype)

    if mode == "ascii":
        arr = np.loadtxt(io.StringIO(body.decode("ascii", "ignore")), ndmin=2)
        rec = np.empty(arr.shape[0], dtype=dt)
        for i, n in enumerate(dt.names):
            rec[n] = arr[:, i]
    elif mode == "binary":
        rec = np.frombuffer(body, dtype=dt, count=npts)
    else:
        sys.exit("PCD 'binary_compressed' is not supported - re-save as "
                 "binary or ascii (e.g. pcl_convert_pcd_ascii_binary).")

    for c in "xyz":
        if c not in dt.names:
            sys.exit(f"PCD file has no '{c}' field")
    cols = {n: np.array(rec[n]) for n in dt.names if not n.startswith("_pad")}
    return Cloud(cols, "pcd", ascii=(mode == "ascii"))


def read_txt(path):
    first = None
    with open(path, "r", errors="ignore") as f:
        for line in f:
            s = line.strip()
            if s and not s.startswith("#"):
                first = s
                break
    if first is None:
        sys.exit("Text file is empty")
    delim = "," if "," in first else (";" if ";" in first else None)
    tokens = [t.strip() for t in (first.split(delim) if delim else first.split())]

    def isnum(t):
        try:
            float(t)
            return True
        except ValueError:
            return False

    has_header = not all(isnum(t) for t in tokens)
    try:
        import pandas as pd
        df = pd.read_csv(path, sep=delim if delim else r"\s+", header=None,
                         skiprows=1 if has_header else 0, comment="#",
                         engine="c" if delim else "python")
        arr = df.to_numpy(dtype=np.float64)
    except ImportError:
        arr = np.loadtxt(path, delimiter=delim, skiprows=1 if has_header else 0,
                         comments="#", ndmin=2)

    ncol = arr.shape[1]
    if ncol < 3:
        sys.exit("Text file needs at least 3 columns (x y z)")
    names = [f"col{i}" for i in range(ncol)]
    if has_header and len(tokens) == ncol:
        names = [t.strip("/ \"'").lower() or f"col{i}" for i, t in enumerate(tokens)]
    if not all(c in names for c in "xyz"):
        names[0], names[1], names[2] = "x", "y", "z"
    cols = {n: arr[:, i] for i, n in enumerate(names)}
    return Cloud(cols, "txt")


# --------------------------------------------------------------------------
# Writers
# --------------------------------------------------------------------------
def write_cloud(cloud, path, extra=None, classification=None):
    """extra: dict name -> array added as new attributes (e.g. HAG)."""
    extra = extra or {}
    ext = os.path.splitext(path)[1].lower()
    if ext in LAS_EXT:
        _need(laspy, "laspy[lazrs]", ".las/.laz")
        las = cloud.las if cloud.las is not None else _cols_to_las(cloud.cols)
        if classification is not None:
            las.classification = classification
        existing = set(las.point_format.dimension_names)
        for name, arr in extra.items():
            if name not in existing:
                las.add_extra_dim(laspy.ExtraBytesParams(name=name, type=np.float32))
            las[name] = arr.astype(np.float32)
        las.write(path)
        return

    cols = dict(cloud.cols)
    if classification is not None:
        cols["classification"] = classification.astype(np.uint8)
    cols.update(extra)
    if ext == ".ply":
        _need(plyfile, "plyfile", ".ply")
        rec = _to_struct(cols)
        el = plyfile.PlyElement.describe(rec, "vertex")
        plyfile.PlyData([el], text=cloud.ascii if cloud.fmt == "ply" else False).write(path)
    elif ext == ".pcd":
        write_pcd(path, cols, ascii=cloud.ascii if cloud.fmt == "pcd" else False)
    elif ext in TXT_EXT:
        names = list(cols)
        arr = np.column_stack([cols[n] for n in names])
        fmt = ["%.4f" if np.issubdtype(cols[n].dtype, np.floating) else "%d"
               for n in names]
        if ext == ".csv":
            np.savetxt(path, arr, fmt=fmt, delimiter=",",
                       header=",".join(names), comments="")
        else:
            np.savetxt(path, arr, fmt=fmt, delimiter=" ")
    else:
        sys.exit(f"Unsupported output format: {ext}")


def _to_struct(cols):
    rec = np.empty(len(next(iter(cols.values()))),
                   dtype=[(n, a.dtype) for n, a in cols.items()])
    for n, a in cols.items():
        rec[n] = a
    return rec


def write_pcd(path, cols, ascii=False):
    names = list(cols)
    sizes, types = [], []
    for n in names:
        a = cols[n]
        if a.dtype == np.bool_:
            cols[n] = a = a.astype(np.uint8)
        kind = {"f": "F", "i": "I", "u": "U"}[a.dtype.kind]
        sizes.append(str(a.dtype.itemsize))
        types.append(kind)
    n = len(cols[names[0]])
    head = ("# .PCD v0.7 - Point Cloud Data file format\nVERSION 0.7\n"
            f"FIELDS {' '.join(names)}\nSIZE {' '.join(sizes)}\n"
            f"TYPE {' '.join(types)}\nCOUNT {' '.join(['1'] * len(names))}\n"
            f"WIDTH {n}\nHEIGHT 1\nVIEWPOINT 0 0 0 1 0 0 0\nPOINTS {n}\n"
            f"DATA {'ascii' if ascii else 'binary'}\n")
    with open(path, "wb") as f:
        f.write(head.encode("ascii"))
        if ascii:
            arr = np.column_stack([cols[k] for k in names])
            fmt = ["%.6f" if t == "F" else "%d" for t in types]
            np.savetxt(f, arr, fmt=fmt, delimiter=" ")
        else:
            rec = _to_struct({k: cols[k].astype(cols[k].dtype.newbyteorder("<"))
                              for k in names})
            f.write(rec.tobytes())


def _cols_to_las(cols):
    has_rgb = all(c in cols for c in ("red", "green", "blue"))
    hdr = laspy.LasHeader(point_format=2 if has_rgb else 0, version="1.2")
    xyz = np.column_stack([cols["x"], cols["y"], cols["z"]])
    hdr.offsets = np.floor(xyz.min(axis=0))
    hdr.scales = np.array([0.001, 0.001, 0.001])
    las = laspy.LasData(hdr)
    las.x, las.y, las.z = xyz[:, 0], xyz[:, 1], xyz[:, 2]
    used = {"x", "y", "z"}
    if "intensity" in cols:
        las.intensity = np.clip(cols["intensity"], 0, 65535).astype(np.uint16)
        used.add("intensity")
    if "classification" in cols:
        las.classification = np.clip(cols["classification"], 0, 31).astype(np.uint8)
        used.add("classification")
    if has_rgb:
        rgb = np.column_stack([cols["red"], cols["green"], cols["blue"]]).astype(np.float64)
        if rgb.max() <= 255:
            rgb *= 257
        las.red, las.green, las.blue = (np.clip(rgb[:, i], 0, 65535).astype(np.uint16)
                                        for i in range(3))
        used |= {"red", "green", "blue"}
    for n, a in cols.items():  # keep any other attribute as an extra dimension
        if n in used or a.dtype.kind not in "fiu":
            continue
        name = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in n)[:32]
        las.add_extra_dim(laspy.ExtraBytesParams(name=name, type=np.float32))
        las[name] = a.astype(np.float32)
    return las


def write_ascii_grid(path, dtm, x0, y0, cell):
    """ESRI ASCII grid (.asc) - opens in QGIS / ArcGIS / CloudCompare."""
    ny, nx = dtm.shape
    with open(path, "w") as f:
        f.write(f"ncols {nx}\nnrows {ny}\nxllcorner {x0:.4f}\nyllcorner {y0:.4f}\n"
                f"cellsize {cell}\nNODATA_value -9999\n")
        np.savetxt(f, np.nan_to_num(dtm[::-1], nan=-9999), fmt="%.3f")


# --------------------------------------------------------------------------
# Ground classification (raster Progressive Morphological Filter)
# --------------------------------------------------------------------------
def find_noise(xyz, k=8, std_ratio=2.5, verbose=True):
    """Statistical outlier removal: a point whose mean distance to its k nearest
    neighbours is far above the cloud's average (mean + std_ratio * std) is
    isolated noise - birds, air points, stray returns, specks."""
    from scipy.spatial import cKDTree
    if len(xyz) <= k:
        return np.zeros(len(xyz), bool)
    tree = cKDTree(xyz)
    try:
        d, _ = tree.query(xyz, k=k + 1, workers=-1)
    except TypeError:  # older scipy
        d, _ = tree.query(xyz, k=k + 1, n_jobs=-1)
    md = d[:, 1:].mean(axis=1)
    noise = md > md.mean() + std_ratio * md.std()
    if verbose:
        print(f"  noise filter (k={k}, std={std_ratio}): {int(noise.sum()):,} isolated points")
    return noise


def height_above(dtm, x0, y0, cell, xyz):
    """Height of points above a terrain grid (bilinear on cell centres)."""
    r = (xyz[:, 1] - y0) / cell - 0.5
    c = (xyz[:, 0] - x0) / cell - 0.5
    return xyz[:, 2] - ndimage.map_coordinates(dtm, [r, c], order=1, mode="nearest")


def _fill_nearest(a, valid):
    if valid.all():
        return a.copy()
    idx = ndimage.distance_transform_edt(~valid, return_distances=False,
                                         return_indices=True)
    return a[tuple(idx)]


def classify_ground(xyz, cell=1.0, max_window=20.0, slope=0.15, init_dist=0.15,
                    max_dist=2.5, ground_thresh=0.2, low_noise=0.5,
                    low_outlier=1.0, verbose=True):
    """Return (labels, hag, dtm, (x0, y0)).
    labels: 0 non-ground, 1 ground, 2 low noise (far below the terrain)."""
    x0, y0 = xyz[:, 0].min(), xyz[:, 1].min()
    ix = ((xyz[:, 0] - x0) / cell).astype(np.int64)
    iy = ((xyz[:, 1] - y0) / cell).astype(np.int64)
    nx, ny = int(ix.max()) + 1, int(iy.max()) + 1
    if nx * ny > 300_000_000:
        sys.exit(f"Grid would be {nx}x{ny} cells - use a larger --cell.")
    if verbose:
        print(f"  grid {nx} x {ny} cells of {cell}")

    # 1. lowest point per cell
    flat = iy * nx + ix
    order = np.argsort(xyz[:, 2], kind="stable")
    cells, first = np.unique(flat[order], return_index=True)
    zmin = np.full(nx * ny, np.nan)
    zmin[cells] = xyz[order[first], 2]
    zmin = zmin.reshape(ny, nx)
    valid = np.isfinite(zmin)

    # 2. drop isolated low outliers (pits, multipath) from the raster
    if low_outlier > 0:
        filled = _fill_nearest(zmin, valid)
        med = ndimage.median_filter(filled, size=5)
        pits = valid & (zmin < med - low_outlier)
        valid &= ~pits
        if verbose and pits.any():
            print(f"  ignored {int(pits.sum())} low-outlier cells")

    # 3. progressive morphological filter
    # Each step is compared with the previous step (not with the raw surface):
    # smooth terrain is lowered a little at every step and survives, while an
    # object drops by its full height in the step whose window outgrows it.
    surface = _fill_nearest(zmin, valid)
    nonground = np.zeros_like(valid)
    max_cells = max(3, int(round(max_window / cell)) | 1)   # odd, >= 3
    k, prev_w, dh = 0, 1, init_dist
    while True:
        w = min(2 * (2 ** k) + 1, max_cells)  # 3, 5, 9, 17, 33, ... up to max
        if k > 0:  # Zhang et al. threshold, never decreasing, capped
            dh = min(max(dh, init_dist + slope * (w - prev_w) * cell), max_dist)
        opened = ndimage.grey_opening(surface, size=(w, w))
        nonground |= (surface - opened) > dh
        surface = opened
        if verbose:
            print(f"  window {w * cell:7.2f}  height thresh {dh:.2f}  "
                  f"non-ground cells {int((nonground & valid).sum())}")
        if w >= max_cells:
            break
        prev_w = w
        k += 1
    gcell = valid & ~nonground
    if gcell.sum() < 3:
        sys.exit("Too few ground cells found - try a larger --cell or --slope.")

    # 4. terrain model from ground cells (linear inside, nearest outside)
    gy, gx = np.nonzero(gcell)
    hy, hx = np.nonzero(~gcell)
    try:
        tri = Delaunay(np.column_stack([gx, gy])) if len(hy) else None
    except Exception:  # degenerate (e.g. all ground cells on one line)
        tri = None

    def build_dtm(values):
        g = np.full((ny, nx), np.nan)
        g[gcell] = values
        if len(hy):
            if tri is not None:
                g[hy, hx] = LinearNDInterpolator(tri, values)(hx, hy)
            g = _fill_nearest(np.nan_to_num(g), np.isfinite(g))
        return g

    r = (xyz[:, 1] - y0) / cell - 0.5      # point position in cell-centre grid
    c = (xyz[:, 0] - x0) / cell - 0.5

    def sample(grid):
        return ndimage.map_coordinates(grid, [r, c], order=1, mode="nearest")

    gval = zmin[gcell]
    dtm = build_dtm(gval)

    # 5. refine: a cell's lowest point sits below the cell centre (on slopes,
    #    and by the noise spread), so shift every ground cell to the median of
    #    its ground points.
    for _ in range(2):
        res = xyz[:, 2] - sample(dtm)
        gyy, gxx = np.gradient(ndimage.median_filter(dtm, size=5), cell)
        # only spread the slope itself can explain (+ noise), so dense low
        # objects such as curbs cannot pull the terrain up
        allow = min(init_dist, ground_thresh) + sample(np.hypot(gxx, gyy)) * cell
        cand = (res > -low_noise) & (res < allow) & gcell.ravel()[flat]
        if not cand.any():
            break
        f, rr = flat[cand], res[cand]
        o = np.lexsort((rr, f))
        u, start, cnt = np.unique(f[o], return_index=True, return_counts=True)
        shift = np.zeros(nx * ny)
        shift[u] = rr[o][start + (cnt - 1) // 2]
        gval = dtm[gcell] + shift.reshape(ny, nx)[gcell]
        dtm = build_dtm(gval)

    # 6. height above ground for every point (bilinear on cell centres)
    hag = xyz[:, 2] - sample(dtm)

    labels = np.full(len(xyz), NONGROUND, dtype=np.uint8)
    labels[(hag >= -low_noise) & (hag <= ground_thresh)] = GROUND
    labels[hag < -low_noise] = LOW_NOISE
    return labels, hag, dtm, (x0, y0)


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def main(argv=None):
    p = argparse.ArgumentParser(
        description="Classify ground in a point cloud and remove it.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Examples" + __doc__.split("Examples", 1)[1])
    p.add_argument("input", help="input cloud (.las .laz .ply .pcd .txt .xyz .csv .pts)")
    p.add_argument("-o", "--output",
                   help="main output (default: <input>_noground.<ext>, or "
                        "<input>_classified.<ext> with --classify)")
    p.add_argument("--classify", action="store_true",
                   help="keep ALL points and write the classification into the main "
                        "output (2 = ground, 7 = low noise, others kept / 1) instead "
                        "of removing the ground")
    p.add_argument("--noground-out",
                   help="with --classify: also save only the non-ground points here")
    p.add_argument("--ground-out", help="also save the removed ground points here")
    p.add_argument("--classified-out",
                   help="save ALL points with a classification field "
                        "(2 = ground, 7 = low noise, others kept / 1)")
    p.add_argument("--dtm-out", help="save the terrain model as an ESRI ASCII grid (.asc)")
    p.add_argument("--preset", choices=sorted(PRESETS),
                   help="parameter set for the kind of scan (explicit options override it)")
    p.add_argument("--cell", type=float, help="grid cell size (default 1.0)")
    p.add_argument("--max-window", type=float,
                   help="largest filter window; make it wider than the biggest "
                        "building (default 40)")
    p.add_argument("--slope", type=float,
                   help="terrain slope as rise/run, raise for hilly ground (default 0.15)")
    p.add_argument("--ground-thresh", type=float,
                   help="points up to this height above the terrain count as ground "
                        "(default 0.2)")
    p.add_argument("--init-dist", type=float, default=0.15,
                   help="height threshold of the first (smallest) window")
    p.add_argument("--max-dist", type=float, default=2.5,
                   help="cap on the height threshold for large windows")
    p.add_argument("--low-noise", type=float, default=0.5,
                   help="points further than this BELOW the terrain are low noise")
    p.add_argument("--denoise", action="store_true",
                   help="also find isolated noise points (birds, air points, specks) "
                        "before classifying; they are removed / marked class 7")
    p.add_argument("--noise-k", type=int, default=8,
                   help="neighbours used by the noise filter")
    p.add_argument("--noise-std", type=float, default=2.5,
                   help="noise filter strictness: lower removes more")
    p.add_argument("--keep-low-noise", "--keep-noise", dest="keep_low_noise",
                   action="store_true",
                   help="keep noise points in the non-ground output (removed by default)")
    p.add_argument("--hag", action="store_true",
                   help="add a HeightAboveGround attribute to the outputs")
    p.add_argument("-q", "--quiet", action="store_true")
    a = p.parse_args(argv)

    params = dict(PRESETS["airborne"])
    if a.preset:
        params.update(PRESETS[a.preset])
    for k in ("cell", "max_window", "slope", "ground_thresh"):
        if getattr(a, k) is not None:
            params[k] = getattr(a, k)
    verbose = not a.quiet

    out = a.output
    if not out:
        stem, ext = os.path.splitext(a.input)
        out = f"{stem}_{'classified' if a.classify else 'noground'}{ext}"

    t0 = time.time()
    if verbose:
        print(f"Reading {a.input}")
    cloud = read_cloud(a.input)
    xyz = cloud.xyz
    finite = np.isfinite(xyz).all(axis=1)
    if not finite.all():
        if verbose:
            print(f"  skipping {int((~finite).sum())} points with NaN coordinates")
        cloud = cloud.subset(finite)
        xyz = xyz[finite]
    if verbose:
        print(f"  {len(cloud):,} points")
        print("Classifying ground  (" + ", ".join(f"{k}={v}" for k, v in params.items()) + ")")

    noise = np.zeros(len(xyz), bool)
    if a.denoise:
        noise = find_noise(xyz, a.noise_k, a.noise_std, verbose)
    clean = ~noise
    labels_c, hag_c, dtm, (x0, y0) = classify_ground(
        xyz[clean], init_dist=a.init_dist, max_dist=a.max_dist, low_noise=a.low_noise,
        verbose=verbose, **params)
    labels = np.full(len(xyz), LOW_NOISE, dtype=np.uint8)   # noise -> class 7
    labels[clean] = labels_c
    hag = np.empty(len(xyz))
    hag[clean] = hag_c
    if noise.any():
        hag[noise] = height_above(dtm, x0, y0, params["cell"], xyz[noise])

    n = len(labels)
    n_g = int((labels == GROUND).sum())
    n_low = int((labels == LOW_NOISE).sum())
    n_ng = n - n_g - n_low

    keep = labels == NONGROUND
    if a.keep_low_noise:
        keep |= labels == LOW_NOISE

    def extra(mask):
        return {"HeightAboveGround": hag[mask]} if a.hag else None

    def classes():
        cls = cloud.cols.get("classification")
        cls = np.ones(n, np.uint8) if cls is None else np.asarray(cls).astype(np.uint8).copy()
        cls[(labels == NONGROUND) & ((cls == 2) | (cls == 0) | (cls == 7))] = 1
        cls[labels == GROUND] = 2
        cls[labels == LOW_NOISE] = 7
        return cls

    all_mask = np.ones(n, bool)
    if a.classify:   # every point kept, ground marked as class 2
        write_cloud(cloud.subset(all_mask), out, extra(all_mask), classes())
        if a.noground_out:  # ... and a second file without the ground
            write_cloud(cloud.subset(keep), a.noground_out, extra(keep))
    else:            # only the non-ground points are saved
        write_cloud(cloud.subset(keep), out, extra(keep))
    if a.ground_out:
        g = labels == GROUND
        write_cloud(cloud.subset(g), a.ground_out, extra(g))
    if a.classified_out and not a.classify:
        write_cloud(cloud.subset(all_mask), a.classified_out, extra(all_mask), classes())
    if a.dtm_out:
        write_ascii_grid(a.dtm_out, dtm, x0, y0, params["cell"])

    if verbose:
        pct = lambda k: 100.0 * k / max(n, 1)
        print("\nResult")
        if a.classify:
            print(f"  ground      class 2  {n_g:>12,}  ({pct(n_g):5.1f} %)")
            print(f"  noise       class 7  {n_low:>12,}  ({pct(n_low):5.1f} %)")
            print(f"  other points         {n_ng:>12,}  ({pct(n_ng):5.1f} %)")
            print("  (all points kept)")
        else:
            print(f"  ground (removed)   {n_g:>12,}  ({pct(n_g):5.1f} %)")
            print(f"  noise              {n_low:>12,}  ({pct(n_low):5.1f} %)"
                  + ("  kept" if a.keep_low_noise else "  removed"))
            print(f"  non-ground (kept)  {n_ng:>12,}  ({pct(n_ng):5.1f} %)")
        print(f"\nSaved {out}")
        for f in (a.noground_out if a.classify else None, a.ground_out,
                  None if a.classify else a.classified_out, a.dtm_out):
            if f:
                print(f"Saved {f}")
        print(f"Done in {time.time() - t0:.1f} s")


if __name__ == "__main__":
    main()
