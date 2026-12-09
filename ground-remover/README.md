# Ground Remover (point clouds)

Classifies the ground in a LAS / LAZ point cloud (ground = class 2), removes it,
or both, and removes noise (isolated points and points below the ground). The result is saved in the same format
as the input (LAS -> LAS, LAZ -> LAZ) with the same point format, coordinate
system and attributes, so it opens directly in Agisoft Metashape and other
LAS tools.

## Download

**[GroundRemover.exe](../../releases/download/ground-remover/GroundRemover.exe)** -
one file, nothing to install. The first start unpacks for a few seconds.
Windows may say "Windows protected your PC": click **More info -> Run anyway**.

## Use

1. Start `GroundRemover.exe` (or drag a .las / .laz file onto it).
2. Choose the input LAS / LAZ and the scan type (airborne, drone, terrestrial).
3. Choose the result:
   - **Classify + remove** (default): `<name>_classified` with every point
     (ground = class 2, noise = class 7, ready for a DTM in Agisoft) and
     `<name>_noground` with only the non-ground points.
   - **Classify ground**: only the classified file.
   - **Remove ground**: only the file without ground.
4. **Remove noise** (on by default) also takes out isolated points such as birds,
   air points and specks, plus points below the ground.
5. Press the button. Optional extras: ground points only, terrain grid (.asc),
   height above ground.

## Run from source

`RUN_WITHOUT_INSTALLING.bat` (Windows) or `start_ground_remover.command`
(macOS / Linux) installs the Python packages on first start and opens the window.
Command line: `python ground_remover.py scan.laz --help`.

## How it works

Progressive Morphological Filter (Zhang et al., 2003) on a grid of lowest
points, a terrain model refined to the median of its ground points, then every
point within `--ground-thresh` (default 0.2 m) of the terrain is ground.
`python test_synthetic.py` checks it on a synthetic scene: 100 % of ground
removed, 99.2 % of object points kept, 100 % of noise found, no real points
called noise.

| Problem | Change |
|---|---|
| Large roofs removed as ground | raise Max window above the building width |
| Hilltops kept as objects | raise Terrain slope (0.3-0.6) and Max step height |
| Low objects removed | lower Ground threshold (e.g. 0.1) |
| Rough ground left | raise Ground threshold (e.g. 0.3) |

## Build

Pushes that change `ground-remover/` run
`.github/workflows/build-ground-remover.yml`, which tests the code, builds
`GroundRemover.exe` with PyInstaller and publishes it to the fixed
`ground-remover` release (not marked latest, so the Word -> PDF download
link is unaffected).
