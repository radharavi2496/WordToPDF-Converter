# Ground Remover (point clouds)

Removes the ground from a LAS / LAZ point cloud and keeps everything else
(buildings, trees, vehicles, poles...). The result is saved in the same format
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
3. Optionally tick: removed ground points, all points with ground = class 2
   (for building a DTM in Agisoft), terrain grid (.asc), height above ground.
4. Press **Remove ground**. The output is `<name>_noground.las` / `.laz`.

## Run from source

`RUN_WITHOUT_INSTALLING.bat` (Windows) or `start_ground_remover.command`
(macOS / Linux) installs the Python packages on first start and opens the window.
Command line: `python ground_remover.py scan.laz --help`.

## How it works

Progressive Morphological Filter (Zhang et al., 2003) on a grid of lowest
points, a terrain model refined to the median of its ground points, then every
point within `--ground-thresh` (default 0.2 m) of the terrain is ground.
`python test_synthetic.py` checks it on a synthetic scene: 100 % of ground
removed, 99.2 % of object points kept.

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
