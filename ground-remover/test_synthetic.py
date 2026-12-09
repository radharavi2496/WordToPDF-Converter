"""Build a synthetic scene with known truth, run ground_remover on it in every
format, and report how well ground was separated."""
import os, sys, subprocess
import numpy as np
import laspy

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "test_out")
os.makedirs(OUT, exist_ok=True)
rng = np.random.default_rng(0)

def terrain(x, y):  # hilly, ~10 % average slope
    return 0.10 * x + 0.04 * y + 3 * np.sin(x / 35) * np.cos(y / 50) + 100

pts, truth = [], []                       # truth: 1 ground, 0 object, 2 noise
# ground, 4 pts/m2 over 200 x 200 m
BLDG = [(30, 30, 25, 18, 9), (120, 50, 15, 30, 6), (80, 140, 30, 25, 14), (150, 150, 40, 35, 7)]
n = 160_000
x, y = rng.uniform(0, 200, n), rng.uniform(0, 200, n)
under = np.zeros(n, bool)                 # no ground is visible under a roof
for bx, by, w, d, h in BLDG:
    under |= (x > bx) & (x < bx + w) & (y > by) & (y < by + d)
x, y = x[~under], y[~under]; n = len(x)
pts.append(np.c_[x, y, terrain(x, y) + rng.normal(0, 0.03, n)]); truth.append(np.ones(n))
# buildings: flat roofs + walls (largest 40 x 35 m, wider than the 20 m default window)
for bx, by, w, d, h in BLDG:
    m = int(w * d * 4)
    x, y = bx + rng.uniform(0, w, m), by + rng.uniform(0, d, m)
    pts.append(np.c_[x, y, terrain(bx, by) + h + rng.normal(0, 0.03, m)]); truth.append(np.zeros(m))
    m = int(2 * (w + d) * h * 2)
    t = rng.uniform(0, 2 * (w + d), m)
    wx = np.where(t < w, bx + t, np.where(t < w + d, bx + w, np.where(t < 2 * w + d, bx + (2 * w + d - t), bx)))
    wy = np.where(t < w, by, np.where(t < w + d, by + (t - w), np.where(t < 2 * w + d, by + d, by + (2 * (w + d) - t))))
    zb = terrain(wx, wy)
    hz = rng.uniform(0.5, 1, m) * (terrain(bx, by) + h - zb)
    pts.append(np.c_[wx, wy, zb + hz]); truth.append(np.zeros(m))
# trees: canopy spheres + trunks
for _ in range(40):
    cx, cy = rng.uniform(0, 200, 2)
    r, ht = rng.uniform(2, 4), rng.uniform(5, 12)
    m = 600
    v = rng.normal(size=(m, 3)); v /= np.linalg.norm(v, axis=1)[:, None]
    p = np.c_[cx, cy, terrain(cx, cy) + ht] + v * r * rng.uniform(0.6, 1, (m, 1))
    pts.append(p); truth.append(np.zeros(m))
    m = 60
    pts.append(np.c_[cx + rng.normal(0, .1, m), cy + rng.normal(0, .1, m),
                     terrain(cx, cy) + rng.uniform(0.4, ht - r, m)]); truth.append(np.zeros(m))
# cars (1.5 m) and a 30 cm curb-like strip
for _ in range(25):
    cx, cy = rng.uniform(0, 195, 2); m = 150
    x, y = cx + rng.uniform(0, 4.5, m), cy + rng.uniform(0, 1.8, m)
    pts.append(np.c_[x, y, terrain(x, y) + rng.uniform(0.4, 1.5, m)]); truth.append(np.zeros(m))
m = 2000
x, y = rng.uniform(0, 200, m), 100 + rng.uniform(0, 0.3, m)
pts.append(np.c_[x, y, terrain(x, y) + 0.3]); truth.append(np.zeros(m))
# air noise: birds / stray returns 20-80 m up, and isolated specks
m = 200
x, y = rng.uniform(0, 200, m), rng.uniform(0, 200, m)
pts.append(np.c_[x, y, terrain(x, y) + rng.uniform(20, 80, m)]); truth.append(np.full(m, 2))
# low noise (multipath) points
m = 300
x, y = rng.uniform(0, 200, m), rng.uniform(0, 200, m)
pts.append(np.c_[x, y, terrain(x, y) - rng.uniform(2, 15, m)]); truth.append(np.full(m, 2))

xyz = np.vstack(pts); truth = np.concatenate(truth).astype(np.uint8)
xyz[:, :2] += [500_000, 4_000_000]            # realistic UTM-sized coordinates
print(f"scene: {len(xyz):,} points  ground {int((truth==1).sum()):,}  "
      f"objects {int((truth==0).sum()):,}  noise {int((truth==2).sum()):,}")

# write the scene in every format, with the truth stored as an attribute
hdr = laspy.LasHeader(point_format=3, version="1.4")
hdr.offsets = np.floor(xyz.min(0)); hdr.scales = [0.001] * 3
las = laspy.LasData(hdr); las.x, las.y, las.z = xyz.T
las.intensity = rng.integers(0, 4000, len(xyz)).astype(np.uint16)
las.point_source_id = truth.astype(np.uint16)           # truth label
las.write(os.path.join(OUT, "scene.laz"))
np.savetxt(os.path.join(OUT, "scene.xyz"), np.c_[xyz, truth], fmt="%.3f %.3f %.3f %d")
import plyfile
rec = np.empty(len(xyz), [("x", "f8"), ("y", "f8"), ("z", "f8"), ("truth", "u1")])
rec["x"], rec["y"], rec["z"], rec["truth"] = *xyz.T, truth
plyfile.PlyData([plyfile.PlyElement.describe(rec, "vertex")]).write(os.path.join(OUT, "scene.ply"))
sys.path.insert(0, HERE); import ground_remover as gr
gr.write_pcd(os.path.join(OUT, "scene.pcd"),
             {"x": xyz[:, 0], "y": xyz[:, 1], "z": xyz[:, 2], "truth": truth.copy()})

def run(*args):
    r = subprocess.run([sys.executable, os.path.join(HERE, "ground_remover.py"), *args],
                       capture_output=True, text=True)
    if r.returncode:
        print(r.stdout, r.stderr); sys.exit("FAILED: " + " ".join(args))
    return r.stdout

# main run on LAZ, with every optional output
print(run(os.path.join(OUT, "scene.laz"), "-o", os.path.join(OUT, "objects.laz"),
          "--ground-out", os.path.join(OUT, "ground.laz"),
          "--classified-out", os.path.join(OUT, "classified.laz"),
          "--dtm-out", os.path.join(OUT, "dtm.asc"), "--hag", "--denoise"))

c = laspy.read(os.path.join(OUT, "classified.laz"))
t, cls = np.asarray(c.point_source_id), np.asarray(c.classification)
pred_ground = cls == 2
print("Accuracy against truth")
print(f"  true ground removed        {100*np.mean(pred_ground[t==1]):6.2f} %")
print(f"  objects kept (not removed) {100*np.mean(~pred_ground[t==0]):6.2f} %")
print(f"  noise flagged (class 7)    {100*np.mean(cls[t==2]==7):6.2f} %   (below ground + in the air)")
print(f"  real points called noise   {100*np.mean(cls[t!=2]==7):6.2f} %")
obj = laspy.read(os.path.join(OUT, "objects.laz"))
print(f"  objects.laz: {len(obj.points):,} pts, dims kept: intensity={('intensity' in obj.point_format.dimension_names)}, "
      f"HAG range {float(np.min(obj.HeightAboveGround)):.2f}..{float(np.max(obj.HeightAboveGround)):.2f}")

# other formats + a cross-format conversion
for src, dst in [("scene.ply", "objects.ply"), ("scene.pcd", "objects.pcd"),
                 ("scene.xyz", "objects.xyz"), ("scene.xyz", "objects_from_xyz.las")]:
    run(os.path.join(OUT, src), "-o", os.path.join(OUT, dst), "-q")
    cl = gr.read_cloud(os.path.join(OUT, dst))
    tr = cl.cols.get("truth", cl.cols.get("col3"))
    if tr is None and cl.las is not None:
        tr = cl.las.point_source_id
    tr = np.asarray(tr).round().astype(int)
    print(f"  {src:>10} -> {dst:<22} {len(cl):>7,} pts kept, "
          f"of which true ground {100*np.mean(tr==1):.2f} %")
