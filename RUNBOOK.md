# Runbook — growpy

Install it, run the four pipeline steps, produce the dataset, get the result into Unreal, and
fix it when it breaks. For what growpy is and why it is built this way, see
[README.md](README.md).

---

## 1. Install

```bash
conda env create -f environment.yml
conda activate growpy
pip install -e .
```

No separate Blender installation — `bpy` comes through conda, with USD (`pxr`) included.

> **Always work through the conda environment.** R and Java live *inside* it. Calling
> `python.exe` directly hides them, and tools then report "not installed" for things that are
> installed. Use `conda activate growpy`, or `conda run -n growpy …` from a script.

### Starter configuration (optional)

```bash
growpy-init-config                       # copies templates to ./config
growpy-init-config --target ./my_config
```

These override the built-in defaults. All `config/*.toml` are deep-merged in sorted order,
then CLI arguments override them.

### Add The Grove 2.3

Commercial software ([thegrove3d.com](https://www.thegrove3d.com)), not in the repository.

```bash
cp -r /path/to/the_grove_23 src/the_grove_23        # Linux/Mac
mklink /D src\the_grove_23 C:\path\to\the_grove_23  # Windows
```

Expected inside `src/the_grove_23/`: `addons/`, `documentation/`, `modules/`, `presets/`,
`textures/`, `twigs/`.

### Verify

```bash
python -c "import the_grove_23_core as gc; print('Grove API ready')"
```

---

## 2. The four steps

Each reads its defaults from `config/*.toml` and runs without arguments.

```
growpy-prepare-assets → growpy-convert-twigs → growpy-create-models → growpy-generate-forest
```

`pip install -e .` puts these on your PATH. The equivalent
`python src/growpy/cli/<step>.py` also works and is what older scripts use.

### Step 1 — prepare assets

Copies and standardises presets, textures and twigs out of Grove into `data/assets/`.
CSV-driven: only the species listed are processed.

```bash
growpy-prepare-assets                # species from the default CSV
growpy-prepare-assets --csv my.csv
growpy-prepare-assets --all          # all 60 Grove species
```

Produces `data/assets/{presets,textures,twigs}/`.

### Step 2 — convert twigs

`.blend` → USD, with optional densification for Nanite silhouettes (alpha-based trimming,
boundary smoothing, interior decimation). Per-twig parameters live under `[twigs]`.

```bash
growpy-convert-twigs
growpy-convert-twigs --no-densify
growpy-convert-twigs --alpha-trim 0.5
```

Produces two USD variants per twig: `*_skeletal.usda` (skeleton, no materials) and
`*_static.usda` (materials, no skeleton).

> Compound foliage prototypes bake **here**, in step 2 — not in step 4 — and output to
> `data/assets/compound_parts/`, never inside `twigs/` (an `rglob` basename collision).

### Step 3 — create growth models

Simulates growth curves and fits height-to-age models. With `[calibration] enabled = true`,
aligns to yield tables and re-simulates with the calibration applied.

```bash
growpy-create-models
growpy-create-models --species "European beech"
growpy-create-models --seeds 3 --cycles 35
growpy-create-models --ingest-yield-tables
growpy-create-models --ingest-yield-tables --clean-store
```

Produces `data/assets/growth_models/` (JSON), calibration data written into `.seed.json`,
and comparison plots in `data/output/growth_comparison/`.

### Step 4 — generate forest

Multi-species simulation from a CSV, exporting USD Nanite assemblies.

```bash
growpy-generate-forest
growpy-generate-forest --quality high
growpy-generate-forest --height-interval 5
growpy-generate-forest --export-obj --helios-scene
growpy-generate-forest --skeleton-reduce 0.5
growpy-generate-forest --export-trees 1,2
growpy-generate-forest --preset-override drop_decay=0.1
```

**Input CSV:** `x`, `y`, `species`, `height` (optional `z`, `fid`, `dbh`, `twig_density`,
`individual_type`).

Produces `data/output/forest/` — per-species directories with USD assemblies, skeletal
meshes, twig USD, wind data, preview images, PVE growth JSON and graph scripts, and optional Unreal import scripts
or Helios OBJ/scene files.

### Quality presets

Eight are defined in `quality.toml`. `resolution` is the radial vertex count around a
branch; `skeleton_reduce` is the effective lever on bone count.

| Preset | `resolution` | Skeleton | Use |
|--------|-------------|----------|-----|
| `ultra` | — | — | Maximum fidelity |
| `high` | 16 | length 0.5, reduce 0.333 | USD Nanite export (the dataset default) |
| `medium` | 12 | — | |
| `low` | — | — | |
| `performance` | — | — | Lowest cost |
| `helios` | 9 | length 2.0, reduce 0.8 | OBJ export for LiDAR simulation |
| `debug` | 8 | length 2.0, reduce 0.5 | Quick iteration |
| `dataset_tall` | — | — | Tall-stage dataset runs |

Read `config/quality.toml` for the full parameter set of each — the table above lists only
the ones that differ in ways worth choosing between.

`--skeleton-length`, `--skeleton-reduce`, `--skeleton-bias`, `--skeleton-connected` override
the preset independently.

---

## 3. Produce the dataset

Species selection is config-driven, read from `tree_asset_lookup.csv`'s `Dataset` column. No
preparation step is needed.

```bash
growpy-dataset-pipeline --list                    # what's available
growpy-dataset-pipeline --all --dry-run           # preview commands
growpy-dataset-pipeline --pilot                   # beech + spruce
growpy-dataset-pipeline --all                     # all 11 species
growpy-dataset-pipeline --all --workers 4         # parallel by species
growpy-dataset-pipeline --all --steps all --ingest-yield-tables
growpy-dataset-pipeline --all --steps all --ingest-yield-tables --clean
```

`--generate-csvs` dumps the selected rows to `data/input/dataset/` for manual review only;
nothing reads them back.

### Dataset configuration as it is run today

The tracked `config/` is the production configuration; the values that define the
catalog are:

```toml
[forest]
quality = "high"
height_interval = 5
max_height = 45            # export cap; each species also stops at its Max Height

[surround]
radii = [7.0, 10.0]        # neighbour distance (m); no r00 open-grown trees
neighbours = 6             # real neighbour trees per stand

[export]
density_variants = []      # off: crown density is calibrated in PVE, not baked in
skeletal = true
usd_format = "usda"
```

### Full run from scratch

```bash
conda activate growpy
growpy-dataset-pipeline --all --steps all --ingest-yield-tables
```

`data/assets/` and `data/output/` are regenerable — clearing them and re-running is the
normal recovery. `data/input/` is tracked and is not.

---

## 4. Helios++ export

```bash
growpy-generate-forest --export-obj
growpy-generate-forest --export-obj --helios-scene
growpy-generate-forest --export-obj --individual-obj
growpy-generate-forest --export-obj --obj-up-axis z
```

Converts USD assemblies to Wavefront OBJ with baked twig instances and material
classification (`bark`, `twig_wood`, `twig_leaf`). Material-aware simplification preserves
leaf area for LAI accuracy:

```toml
[helios]
export_obj = true
helios_scene = true
obj_up_axis = "z"

[helios.simplification]
enabled = true
bark = 0.2
leaf = 0.5
```

Details: [docs/guides/helios-export.md](docs/guides/helios-export.md).

---

## 5. Import into Unreal

1. Copy the output folder into the Content Browser.
2. USD auto-imports as Nanite Assemblies (UE 5.7+).
3. Trees and twigs are separate assets, assembled via PointInstancer.

**Required plugins:** USD Importer · Nanite (experimental) · Nanite Foliage (experimental) ·
Dynamic Wind (experimental) · Python Editor Script Plugin (for the auto-import scripts).

**Project settings:** enable "Use Nanite" in the USD Importer; enable Remote Execution to run
Python from an editor.

**Wind** is embedded in the USD skeleton. Each tree also exports `*_DynamicWind.json` for
older workflows — import it via the right-click scripted asset action on the SkeletalMesh.

PVE integration (growth JSON to PVE graphs): [docs/reference/pve-python-api.md](docs/reference/pve-python-api.md).
The [preset guide](docs/guides/pve-preset-workflow.md) describes the superseded Preset-Loader route.
Import settings: [docs/reference/nanite-import-settings.md](docs/reference/nanite-import-settings.md).

**PVE export without a hand on the mouse.** A PVE graph's Export button is a toolkit action
that no Python route reaches; `growpy-pve-export` drives the editor's own UI instead
(remote Python opens the graph, a posted Ctrl+E fires the command, the dialogs are confirmed
through Windows UI Automation) and saves the result. It needs no focus and works with the
workstation locked:

```bash
growpy-pve-export /Game/00_XRFF/30_Forest/TreeLibrary/Structures/PVG_SilverFir_1 /Game/00_XRFF/30_Forest/TreeLibrary/Structures/PVG_SilverFir_2
```

One `Mesh exported successfully` line per export node marks success; targets that already
exist under `ReplacePolicy = Replace` are overwritten (the prompt is confirmed). If the
driver reports `NODIALOG`, the toolbar button is not at the default window offset
(`--toolbar X,Y`); the tool then retries with a UI Automation search.

**Judge foliage placement without the editor.** `growpy-twig-audit <plan dir>` reads the plan's
`growpy_pve_graphs.py` (the chain specs the graph builder will build), simulates every layer with
the offline distributor model, and checks each cell against `config/twig_audit.toml` per growth
habit: conifer shoots that left their branch sideways and ended up pointing up (`upturned`), sprays
per metre on the leader (`leader_sprays_per_m`), and the top tenth's foliage density against the
mid-crown. It exits 1 when a cell fails and writes `twig_audit.json` beside the plan. It also
reports, per species and never as a failure, where the leaf area peaks by relative crown depth
and tree height against the literature values (source L, paper key and page) in
`[twig_audit.literature]`, and the L leaf angles; a species without a value reads "no reference".
It cannot see spray *orientation* (so no leaf angle of ours); that still needs a look in the editor. The leader layer it checks is
`[ladder] leader_spacing_m` / `leader_tier` in `config/pve_calibration.toml` (conifers only):
the plan puts one part at the tip (apex) and starts the main layer above the trunk, so without
the leader layer the leader above the top whorl is a bare pole with one spray.

**Look at the catalog in gallery levels.** After the export and `growpy-pve-catalog`, lay
the exported trees out in `/Game/Developers/Max/TreeGallery/TreeGallery_<Species>`: one level per
species, one row per stand radius, one column per stage, labelled, lit like ECOSENSE.
Rerunning rebuilds them in place, so after a re-export the levels are current again. Walk
them in the editor or in VR:

```bash
growpy-pve-gallery data/output/forest/unreal_scripts/pve_export_manifest.json
growpy-pve-gallery <manifest> --shots data/tmp/gallery_shots   # plus one PNG per row half
```

The PVE plan (dataset step 4, or `growpy-pve-plan`) already writes one
`growpy_pve_gallery_<level>.py` per gallery level beside the graph scripts, so a new
production run brings its galleries with it; the full order is the asset script, the graph
script, `growpy-pve-export`, `growpy-pve-catalog`, then the gallery scripts (via
`growpy-ue-exec`, or `growpy-pve-gallery`, which rewrites and runs them). A re-plan
replaces a species' old gallery scripts, and each script deletes that species' levels the
plan no longer has (from an earlier split, or before a merge).

The open level must have no unsaved changes (switching levels would open a save dialog and
block the script). Meshes over the 32,767-bone cap are not placed; their cell carries a
marker with the bone count. Trees are placed the way `PCG_Trees` spawns them (an instanced
skinned mesh component with the PVE wind transform provider), so they move in the wind and
take season and health from the global foliage actor.

One level per species because the whole catalog does not fit one editor session on a
64 GB machine: loading all 216 meshes reached 43 GB, and the first spawn then overflowed
the GPUScene upload pool (2026-09-25). `--level <path>` puts a few chosen species into
one level for a side-by-side. Memory still builds up across levels in one session (51 GB
after ten species), so on a 64 GB machine run the species in two halves (`--species`)
with an editor restart in between.

A level also carries at most 250,000 bones of wind trees (`--wind-bone-budget`): Nanite
skinning packs every instanced skinned mesh's bone-transform offset into 22 bits, and a
Douglas fir level of ~350k bones killed the editor on its first frame
(`TransformBufferOffset <= (1 << 22) - 1`, `SkinningSceneExtension.h:171`) while the
ECOSENSE `PCG_Trees` spawn of ~220k renders. A species over the budget is split by stand
rows (`TreeGallery_DouglasFir_r00`, `..._r07_r10`), and stale levels from an earlier split
are deleted. A level that was ever saved over the limit kills the editor on every load,
even the load the editor does to delete it: remove its `.umap` on disk with the editor
closed.

---

## 6. Testing

```bash
conda activate growpy
python -m pytest src/growpy/tests/ -v
python -m pytest src/growpy/tests/test_skeleton.py -v
```

Coverage details: [docs/reference/testing.md](docs/reference/testing.md).

---

## 7. Troubleshooting

**`ModuleNotFoundError: the_grove_23_core`**
`PYTHONPATH` must include `./src` and `./src/the_grove_23/modules`. `pip install -e .` handles
this; otherwise set it manually:

```bash
export PYTHONPATH="./src:./src/the_grove_23/modules"     # Linux/Mac
$env:PYTHONPATH=".\src;.\src\the_grove_23\modules"       # PowerShell
```

**`bpy` not found**
`pip install bpy`, inside the activated environment.

**A radius dropped from `[surround] radii` still shows up in the catalog**
The PVE plan (`growpy-pve-plan`) builds its manifest by scanning `data/output/forest` for
`*_growth_data.json`, not from the config, and `growpy-pve-catalog` turns that manifest into
`DT_TreeLibrary` rows. A radius directory left on disk (`<species>/r00/`) therefore keeps
entering the catalog. Move it out of the tree (r00 was parked in
`data/tmp/r00_parked_2026-10-05/`) before regenerating the plan.

**`growpy-pve-catalog` stops with "no measured stem width" or "re-exported"**
The `DBH` column of `DT_TreeLibrary` is the trunk-DBH shader's A: the mesh's own stem width at
1.3 m as a tape reads it (girth / pi), from `data/input/stem_width_1p3m.csv`, never the growth's
DBH label (E206). A row belongs to one export of its mesh (triangle and bone count). After every
export into the library:

1. editor: run `ue_scripts/measure_stem_sections.py` (all tree meshes, or some with
   `GROWPY_STEM_ONLY`); it writes `<project>/Saved/growpy_stem_sections.json`;
2. `growpy-tree-catalog graphs <dump.json>` (it lists every row that is now out of date), then
   `growpy-tree-catalog widths <sections.json> --source "<run>"`;
3. `growpy-pve-catalog --library --out <dir> --no-pcg --no-load --script-only` and run the script
   in the editor; it also sets the per-tree foot materials (`TrunkFootR` = 1 / UV2.y at 1.3 m).

**`growpy-…` is not on PATH**
`pip install -e .` was not run in the active environment, or you are in the wrong one. The
`python src/growpy/cli/<step>.py` form works either way.

**A tool reports R or Java "not installed"**
You called `python.exe` directly instead of going through the environment. R and Java live
inside the conda env. Use `conda activate growpy` or `conda run -n growpy …`.

**Bone count exceeds Unreal's limit**
Unreal caps at 32,767 bones. `--skeleton-reduce` is the effective lever:

```bash
growpy-generate-forest --skeleton-reduce 0.5 --skeleton-length 2.5
```

The PVE route does not check the cap: PVE exports and saves a mesh with more bones, and the
editor then crashes the moment it is spawned (`Array index out of bounds: -32748 into an
array of size 51120`, `Array.h:1339`). PVE makes about 1.05–1.13 bones per growth-JSON
point, so keep a tree's growth JSON under ~29,000 points. As of 2026-09-25, 18
open-grown (`r00`) catalog meshes are over the cap and wait for a re-export.

**Generation is far slower than expected**
Grove's `.faces` and `.points` properties rebuild the entire list on every access. Hoisting
two in-loop reads once took dataset production from 44 min / 17 assemblies to 10 min / 99.
If you have added a loop over Grove geometry, hoist the property read out of it.

**An assembly imports as empty, with no error**
Look for a dangling `bindJoint` token — a single one silently kills the whole assembly.

**PVE materials render as shifting magenta/violet/neon**
Either a clone got re-parented to the `/Game/XRFF/Forest/Data` copy of `MA_Foliage_Trees`, or the
textures are non-virtual. Grep the log for `expects texture`.

**Season and health do not change the leaves**
The leaves are still on the USD importer's `UsdPreviewSurface`, which cannot see
`MPC_GlobalFoliageActor`. Run `growpy-pack-pve-textures`, then `growpy-pve-assets` and the
script it writes (the PVE plan writes the same script as `growpy_pve_assets.py`): it builds
`MI_<species>_foliage` from the plugin's conifer or broadleaf foliage sample and re-parents
every `*_leaf*` instance of the palette to it in place, so exported trees follow without a
re-export. The script refuses to start while the open level shows trees of this content:
a material update refreshes every tree using it in the open level, and a gallery's worth
of trees overflowed the GPUScene upload pool (2026-09-25). Open an empty level first.

**The editor start hangs on frame 0 after a catalog move or re-save**
The log shows `Building Skeletal Mesh …` / `NaniteBuild` / `Waiting for skinned assets to
be ready` for one tree after another. Re-saved catalog meshes no longer match their cached
render data, and the startup map (ECOSENSE, through `PCG_Trees`) loads them while the
editor opens: minutes per large tree, hours for the catalog. It is not stuck, and every
finished mesh stays cached. Start the editor on an empty level instead
(`UnrealEditor.exe <project> /Game/Levels/ShotStage`), and fill the cache headless with no
editor open on the project — the command is in
`src/growpy/tools/ue_scripts/warm_catalog_cache.py`. Never run two editors on the project
while this happens: both rebuild the same meshes.

**The editor dies when `PCG_Trees` regenerates the imported catalog**
`Assertion failed: ScatterBufferSize >= ScatterBytes` (`UnifiedBuffer.cpp:845`): the GPUScene
upload pool is too small for ~1,460 PVE trees at once. Add to the project's
`Config/DefaultEngine.ini` and restart the editor:

```ini
[SystemSettings]
r.GPUScene.MaxPooledUploadBufferSize=16000000
```

The startup log then shows `LogConfig: Set CVar [[r.GPUScene.MaxPooledUploadBufferSize:16000000]]`.
Why, and which projects need it: knowledge hub, `05-PRESENTATION-TIER/tree-spawning-pipeline`.

**`Ensure condition failed: EditableBoneVisibilityStates.Num() >= OutRequiredBones.Num()`**
Names one PVE-exported `SK_*` mesh whose LOD requires 1–50 more bones than it has. It comes
from PVE's skinned-mesh build, not from the growth JSON (checked 2026-09-25: skeleton and
mesh bone counts agree, no zero-length segments to blame), and the tree renders. An ensure
fires once per call site per session, so the mesh it names is the first one hit, not the
only one; it cannot be used to count affected meshes.

**Crown looks too sparse or too dense**
That correction no longer lives here — it moved to the PVE side of the pipeline
(2026-09-10). Fix the asset; LAI is the acceptance metric, and `crown_ratio` alone cannot see
a hollow crown.

**The editor crashes during the PVE palette import**
`Assertion failed: ComponentsThatNeedEndOfFrameUpdate_OnGameThread[ArrayIndex] == Component`
(`LevelTick.cpp:958`), about 60 s into a whole-plan import, after a long run of re-frames.
`growpy-pve-assets` writes one script for every species; run it one species per remote
call instead, with a garbage collection (`unreal.SystemLibrary.collect_garbage()`) between
calls. The whole plan crashed twice; per species, all 11 went through (2026-09-15).

**A grow stopped through a pipe leaves a half-written species**
Killing `python … | grep` kills the `grep`, and the grow's next write raises
`BrokenPipeError`. A second grow of the same species into the same output root then wipes
`rNN/` mid-run, because stage generation clears the radius folder before writing. Never
filter a long run through a pipe you may kill, and never run two grows of one species into
one output root.

**A check says no run is left, but one is**
Git Bash `ps -W` truncates command lines. Match on `Get-CimInstance Win32_Process` and its
`CommandLine`, and leave out the checking shell itself, which matches its own pattern.

**Shots show some trees as voxel cubes**
In distant framings Nanite sometimes never streams the full mesh, even for meshes that were
not touched, so it is editor state, not the export; close framings are fine. Judge in the
viewport. The editor also renders nothing while it is not the foreground window (the GPU
drops to P8), so keep it in front for shots; RDP is fine. `r.Nanite.Streaming.StreamingPoolSize`
must stay below 2048, or the editor asserts.

**A watchdog kills a working Voxelize export**
A Voxelize export can log nothing for more than five minutes (ash h20). Only treat an editor
as hung after 20 minutes of log silence.

**`growpy-ue-exec` warns "not launched by ue_exec; refusing to kill it"**
Since 2026-11-19, `growpy-ue-exec` kills only an editor it launched itself (and that editor's
CrashReportClient). Attached to an editor someone else started, its RAM/VRAM watchdog warns at the
limit and lets the run go on, and a restart is refused while that editor still runs. To get the
watchdog's kill and the automatic restart, let `growpy-ue-exec` (or `growpy-ue-session`) start the editor.

**`growpy-pve-export` waits forever at 0 % CPU**
A graph asset exists, but its build script raised before finishing it. The export only fails
fast ("PVEXPORT_ERROR asset not found") when no asset exists at all. Generated graph scripts
now delete a graph whose build raised; for scripts generated before 2026-11-16, read the build
log for the `RuntimeError`, delete the `PVG_*` asset by hand, fix the cause and rebuild. A
force-killed editor leaves `Saved/Autosaves/PackageRestoreData.json`, and the next headless
start then sits on the "Restore Packages" dialog: set that file aside before an unattended start.
