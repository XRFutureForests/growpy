# GrowPy

Procedural tree/forest generation pipeline: CSV species data → The Grove 2.3 growth simulation → USD Nanite assemblies for Unreal Engine 5.7+. Trees grow to height milestones; stem diameter is realised at export from yield-table height-DBH allometry. Competition variants come from Grove's Surround shell. Outputs USD assemblies, PVE JSON, OBJ for Helios++ LiDAR.

## Documentation Map

| Need | Read |
|------|------|
| What growpy is, the dataset, why it is built this way | [README.md](README.md) |
| Install, the four steps, dataset production, Unreal import, troubleshooting | [RUNBOOK.md](RUNBOOK.md) |
| Guides, reference, internals | [docs/](docs/README.md) |
| Why The Grove, why USD, the calibration records, Grove API analysis | XR Future Forests Lab knowledge hub (`04-LOGIC-TIER/growpy*`, `99-RESOURCES/vendor/the-grove/`) — **not** in this repo |
| Tasks | Linear |

Deep-dive documentation is deliberately not duplicated here. If you need to explain *why* an
approach was chosen, write it in the knowledge hub and link to it. The Grove's own product
documentation is not redistributed — point at thegrove3d.com.

## Source Layout

| Path | Contents |
|------|----------|
| `src/growpy/cli/` | argparse entry points for all CLI scripts |
| `src/growpy/core/` | forest.py, tree.py, twig.py, skeleton.py, grove.py |
| `src/growpy/pipelines/` | step_runner.py, forest_stages.py, forest_exports.py, dataset_csv_planner.py |
| `src/growpy/io/usd/` | USD/Nanite exporters |
| `src/growpy/io/unreal/` | PVE JSON, import scripts, wind |
| `src/growpy/io/helios/` | OBJ export, Helios scene XML |
| `src/growpy/config/` | TOML config, species overrides |
| `src/growpy/utils/` | yield tables, allometry, analysis, logging, GBIF |
| `src/growpy/tools/` | console tools: UE exec + import/viewport probes, crown metrics, surround-density sweep + summariser, PVE assets + leaf area + export click, preflight, twig ladder, texture packing, diagnostics |
| `src/growpy/blender/` | grove_extract, twig_converter |
| `tools/ue_plugins/XRFFEditorScripting/` | Unreal Editor C++ plugin (canonical source): blueprint scripting helpers and the PVE skeleton dump to growth JSON; build recipe in its README |

Structure evaluation (QSM readers, descriptors, reference store, gate, point-cloud metrics, synthetic scans) moved to the internal repo **tree-structure**, and the tree look survey to **tree-survey**, on 2026-10-28 (owner decision; history kept). growpy grows and exports trees; tree-structure judges them from growpy's output files.

## CLI Scripts

| Script | Purpose |
|--------|---------|
| `growpy-init-config` | Initialise project TOML config |
| `growpy-prepare-assets` | Prepare input assets |
| `growpy-convert-twigs` | Convert twig meshes via Blender/Grove |
| `growpy-create-models` | Create tree models (growth simulation + yield-table pacing calibration) |
| `growpy-build-allometry` | Fit height-DBH allometry from yield tables (no Grove simulation) |
| `growpy-generate-forest` | Run full forest generation pipeline |
| `growpy-dataset-pipeline` | Dataset CSV planning and execution |
| `growpy-sweep-surround-density` / `growpy-summarise-surround-density` | Run and read the per-species surround-shell density sweep |
| `growpy-crown-metrics` | Forestry crown dimensions from exported assemblies |
| `growpy-calibrate-crown-density` / `growpy-icon-metrics` | Crown-density and icon-based crown-fill measurement |
| `growpy-derive-twig-ladder` | Derive a twig size ladder from a Grove twig |
| `growpy-pack-pve-textures` | Pack twig textures into the two maps PVE's tree material expects |
| `growpy-pve-assets` | Generate the UE script that imports PVE twig palettes and bark materials |
| `growpy-pve-plan` | Re-plan the PVE graph scripts of a finished forest export without re-running step 4 |
| `growpy-pve-catalog` | Build `DT_TreeLibrary` from the PVE exports, audit coverage and point `PCG_Trees` at it |
| `growpy-bake-compound-parts` | Bake a species' compound foliage parts for the PVE palette |
| `growpy-pve-shots` | Screenshot every exported PVE tree from fixed framings |
| `growpy-material-intake` | Bark material intake (XRFF-679): `fab` / `grove` / `set` (any folder of texture maps) write an intake folder under `data/input/materials/<id>/`; `build` checks it, packs the `_NAH` map, writes the UE script for `MI_<id>` and regenerates `data/input/materials/catalog.toml` |
| `growpy-pve-leaf-area` | Report scale-corrected leaf area for the calibrated PVE trees |
| `growpy-pve-export` | Trigger the Export of PVE graphs in the running editor (posted Ctrl+E + UI Automation; works with the workstation locked) |
| `growpy-pve-gallery` | Lay the exported PVE trees out in gallery levels (one per species: stand radius x stage) to judge the catalog by eye; skips meshes over the 32,767-bone cap; `--shots` photographs each stand row |
| `growpy-twig-audit` | Offline audit of where the PVE plan places foliage, per catalog cell, against `config/twig_audit.toml` (upturned shoots, leader foliage, top-band density); needs no editor |
| `growpy-structure-regrow` | Regrow one species for scoring: N seeds, unthinned `growth_json_only`, optional preset knobs (`--set key=value`) in a sandbox project root, into `data/output/regrow/<species>/<arm>/`; score the arm with `tree-structure-score-arm` (tree-structure repo) |
| `growpy-export-budget` | Export budget report (XRFF-592): bones, branches with bones, planned parts and triangles per catalog mesh; skinned transform buffer share per site x scenario step from the twin's tree caches, gated against the draft PCVR budget |
| `growpy-twig-catalog` | Twig catalog (XRFF-684): `seed <species>` writes one entry per twig part a species wears today under `data/input/twigs/<id>/twig.toml` (part kind, cut-diameter bin, source, licence, leaf area); `build` checks every entry and regenerates `data/input/twigs/catalog.toml`; `check` lists unsized or broken entries |
| `growpy-library-check` | Tree library boundary (XRFF-703): byte scan of every package under the library root (`TreeLibrary`); lists each reference outside the root, `/Engine`, plugins and `20_DigitalTwinDatabase` per referencing package (FName-numbered names resolved), exit 1 if any. Run after every export into the library and before every port |
| `growpy-season-contract` | Season name contract (E282): byte scan of a project's name tables; `MPC_XRFF_Season` has its three slots, the leaf-off graphs name `SeasonDay`, and `BP_XRFF_SeasonDriver` is the only package under `/Game/00_XRFF` that names the collection and a parameter write; exit 1 on any problem |
| `growpy-plugin-drift` | Source files of each project's `Plugins/XRFFEditorScripting` against `tools/ue_plugins/` (line ends ignored); exit 1 on any difference |
| `growpy-plugin-deploy` | The plugin README's build recipe as one command (E282): copies the differing source files of `tools/ue_plugins/XRFFEditorScripting` into a project's copy, runs `RunUAT BuildPlugin` into `--staging`, installs the built editor module and `.modules` file. Stops on a file the project copy has and growpy lacks; `--dry-run` prints the steps and changes nothing; exit 1 on any failure. Editor closed first |
| `growpy-tree-catalog` | Library manifest (XRFF-678, formerly the tree catalog manifest): `build` writes `data/input/tree_catalog.toml` from the PVE plan manifests, an editor bones dump and target-sheet score CSVs (structure, twig set, bark material, variant, meshes, twigs, bones, target result per tree asset), with `status` and `origin` from `data/input/tree_status.toml` (XRFF-704; the port takes accepted trees only); `status` re-applies that file without a rebuild; `graphs <dump>` rewrites each library tree from the graph that exports it (`ue_scripts/dump_library_graphs.py`) and lists stem widths older than their mesh; `widths <dump>` writes `data/input/stem_width_1p3m.csv` from `ue_scripts/measure_stem_sections.py`; `check` lists missing entries (origin included), outdated stem widths and out-of-target traits |
| `growpy-leafoff` | Leaf-off (winter) variants of the broadleaf library trees (XRFF-682): per summer tree an `<SK>_LeafOff` (and `<SM>_LeafOff` static twin) beside it on the same skeleton, physics and materials, with every foliage part swapped for a `<part>_Bare` copy without its leaf triangles; one editor session per species, writes `data/input/leafoff_variants.toml`, which `growpy-tree-catalog` turns into `variant = "winter"` entries |
| `growpy-catalog-print` | Print catalog PDF (structure side views, twig renders, bark renders); `--publish` writes it beside the UE catalog and copies it plus an overview note to the knowledge hub. `growpy-pve-export` runs it after each export |
| `growpy-catalog-backup` | Incremental backup of the tree catalog to the lab share `40_SideProjects\tree_catalog\` (UE `Content/00_XRFF/30_Forest/TreeLibrary`, the `r??` skeleton ladders and plan folders, the bark intake; sha256 manifest); run after each finished species and at each release |
| `growpy-skeleton-budget` | Bone budget of catalog growth JSONs (points, polylines, Douglas-Peucker keep shares) and, with `--spacing`, what `min_point_spacing` would save |
| `growpy-stylized-export` | Stylized low-poly tree for the mobile Lite tier (E218, E219): growth JSON to clump crowns as flat-shaded PLY with vertex colours, LOD0-2 (3,000 / 600 / 50 triangles), `--reference` fits the crown to an envelope from `tools/stylized_reference.py`; palettes in `tools/stylized_shapes.py` |
| `growpy-stylized-score` | Score a stylized tree against its library render (E219): Blender silhouette in the UE compare-board framing, IoU, crown-base and envelope-width error, triangles per LOD; Blender from `--blender` or `GROWPY_BLENDER` |
| `growpy-preflight-assembly` | Validate a USD assembly before import (bindJoints, paths) |
| `growpy-ue-exec` | Execute Unreal Engine import scripts (with watchdog) |
| `growpy-ue-session` | One editor session: optional editor-slot lock, restore guard, launch (`-XRFFBatch`) with a commit-charge guard on the own PID, wait for a ping (one relaunch on the Zen splash hang), `--run` / `--run-until-done` / `--export` steps in order, quit, kill only the own PID; paths from `--project`/`--engine`/`--lock-dir` or `GROWPY_UE_UPROJECT`/`GROWPY_UE_ENGINE`/`GROWPY_LOCK_DIR` |
| `growpy-ue-compare` | Compare board from a named set in `config/compare_sets.toml`: one `growpy-ue-session` builds the level (`ue_scripts/compare_level.py`), per context (light / dark / forest) sets the backdrop and takes the tick-driven shots until `<out>/<context>/DONE`, saves the scratch level; prints `<context> shots -> <dir>` |
| `growpy-ue-import-probe` / `growpy-ue-viewport-probe` | Gate 2 import cost and Gate 4 frame-time measurement |
| `growpy-analyze-usda` | Analyse USD assembly output (triangle budget) |
| `growpy-diagnose-growth` | Diagnose growth simulation results |
| `growpy-visualize-tree` | Visualise individual tree output |
| `growpy-sensitivity-analysis` | Run parameter sensitivity analysis |

## Critical Rules

Workspace rules (decision rights, commits, Linear, tool preferences) are in the workspace `AGENTS.md` one level above the repos and apply here too. The basics: change only what the task needs, verify each step, commit your own work with an explicit pathspec, never commit secrets.

| Category | Rule | When to Apply |
|----------|------|---------------|
| Language | Keep project code and documentation in English | For all written artifacts |
| Research | Prefer official Python and USD documentation sources | Before stack-specific decisions |

## Development Commands

| Task | Command |
|------|---------|
| Create conda env | `conda env create -f environment.yml` |
| Activate env | `conda activate growpy` |
| Install (editable) | `pip install -e .` |
| Run tests | `pytest` |
| Format | `ruff format .` |
| Lint | `ruff check .` |

## Maintenance

**Update Triggers:**
- When root navigation or canonical document links change
- When CLI scripts are added or removed
- When core commands change
- When critical project rules change

**Verification:**
- [ ] Links resolve
- [ ] Commands match current project setup
- [ ] CLI script table matches `pyproject.toml` entry points
- [ ] Canonical docs listed here still exist

**Last Updated:** 2026-12-23
