# Changelog

All notable user-facing changes to this project are documented here.
The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### 2026-12-24 — pylometree 0.5.0

#### Changed

- **Dependency:** `pylometree` is pinned to `v0.5.0`. The crown-density calibration reads the fitted
  diameter range from the equation itself (`ModelEntry.in_range`).

### 2026-12-23 — Stem widths as a tape reads them, one row per export

#### Changed

- **`data/input/stem_width_1p3m.csv`**: the width is the stem's girth / pi at 1.3 m, as the inventory
  tape reads it, no longer the mean of the x and y calipers (up to 4 % more on the ridged bark
  profile). New columns: narrowest and widest view, UV2.y, triangles, bones. All 146 meshes measured
  again; 54 rows were older than their mesh.
- **`growpy-pve-catalog`** and **`growpy-tree-catalog graphs` / `check`** stop on a width measured before
  the mesh's last export. The foot materials' `TrunkFootR` is 1 / UV2.y at 1.3 m, so a stem in normal
  offset mode is drawn at the database width.

#### Added

- **`growpy-tree-catalog widths <dump.json>`** writes the rows from the new editor script
  `ue_scripts/measure_stem_sections.py`.

### 2026-12-23 — Export sessions save only their own packages

#### Fixed

- **`foot_library` / `pve_limb_pose` export sessions**: the closing save step writes the job's own
  graphs and meshes only and stops, before writing anything, when another package is dirty; the job
  names such a package in `save` or `leave_dirty`. The blanket save rewrote shared twig parts of the
  tree library during an experiment export.

### 2026-12-22 — Compare boards: exposure acts again

#### Fixed

- **`growpy-ue-compare`**: the capture keeps its view state, so the fixed exposure (+1) acts again.
  Boards made 2026-11-29 to 2026-12-22 are about one stop too dark; `--old-exposure` repeats one.

### 2026-12-15 — DT_TreeLibrary.DBH from measured stem widths

#### Changed

- **`growpy-pve-catalog`**: the `DBH` column (the trunk-DBH shader's A) is the mesh's measured
  stem width at 1.3 m from `data/input/stem_width_1p3m.csv` (typed reader
  `growpy.io.unreal.stem_width.StemWidths`), no longer the manifest's `dbh_cm` label; a mesh
  without a row stops the build. New `--library [tree_catalog.toml] --out DIR` builds the table
  from every accepted summer tree of the library manifest; `--stem-widths` names the file. The
  editor step reads the DBH column back, fails on a refused save, and rescales the per-tree foot
  MIs (`TrunkFootR` x A_old / A_new) so their base radius in cm stays.

### 2026-11-30 — Library manifest from the graphs, vendor section check

#### Added

- **`growpy-tree-catalog graphs <dump.json>`**: rewrites each library tree from the
  graph that exports it, read by the new editor script `ue_scripts/dump_library_graphs.py`
  (registry only, no mesh load). Per tree: `graph`, `generator` grove (the growth JSON
  its importer reads; height and DBH from that skeleton) or pve (PVE's own grower:
  `grower` seed and cycles, height from the static twin), `twig_parts`, the saved slot
  `materials` and `bones`. Where the graph holds another tree than the plan did, the
  planned twig count, leaf area, twig set and target result are dropped; a growth file
  of the same name elsewhere (a flared copy) is the same tree, so those fields and its
  `grown` date stand. A graph that
  exports several trees keeps the plan's structure fields (one importer chain per tree;
  the dump keeps one importer file per graph). `check` no longer asks a PVE-grown tree for a growth JSON.
- **`ue_scripts/vendor_section_check.py`**: per LOD section of every vendor intake mesh,
  our material and triangle count against the pack's (pack materials mapped to our
  copies); prints `VENDOR_SECTIONS PASS|FAIL`. Catches the FBX re-import binding a
  section to the wrong slot, which the geometry, UV and vertex colour checks miss
  (2026-11-29: three spruce parts rendered their needles with bark). Run after every intake.

#### Changed

- **Stem-base flare on for all species at twice the TapeS swell** (owner 2026-11-30):
  `base_flare_species` lists every library species, new `base_flare_strength = 2.0`
  (ratio = 1 + k (TapeS - 1)). `base_flare_targets.R` covers all 11 species: TapeS codes for oak,
  ash, sycamore (Bergahorn 23; replaces the hand-added Wytham rows, within 0.02), birch, linden,
  cherry, at their library trees' height/DBH. PVE-grown trees are not reached.
- Sycamore maple accepted with origin E190 (own MegaPlants parts; owner 2026-11-30).
- **Stem-base flare follows the TapeS curve** (E147): `_apply_base_flare` first inserts trunk
  points at the table's knot heights below 1.3 m (0.1 to 1.0 m), interpolating every per-point
  attribute and shifting the branch indices. The trunk kept only 0 m and ~1 m there, so the
  flare meshed as a straight cone (board 2026-11-30). About 5 more bones per flared tree; DBH
  unchanged. Still off by default (`base_flare_species = []`).
- `data/input/tree_catalog.toml` rebuilt from the TreeLibrary graphs: the 32 spruce and
  fir trees are PVE-grown (MegaPlants presets), 14 birch and cherry trees name the
  growth JSON of their release 2 swaps; their 11-19 leaf area and target results are gone.
- `data/input/vendor_intake.toml`: 11 MegaPlants Norway maple rows (foliage textures and
  MIs, 7 branch parts), candidates for the sycamore maple's own leaf parts.

### 2026-11-28 — Vendor intake and tree masters under TreeLibrary

#### Changed

- **Vendor intake** (XRFF-705): `data/input/vendor_intake.toml` lists the 105 vendor
  textures, meshes and material instances the library trees use, each with its pack path,
  licence and our target under `TreeLibrary/<Twigs|Materials>/<species|_shared>/`. All are
  imported: files exported from the pack and re-imported under our names (static meshes from
  their source model, geometry identical to the pack's), pack MIs converted onto the same
  plugin master. The Greenleaf packs ("AI usage: No") have no rows.
- `bark_master_material`, the bark zone master and the intake bark MIs
  (`material_intake` catalog) now live under `TreeLibrary/Materials`; the copied
  TrunkDBH masters and functions point only at library content.
- The Scots pine MegaPlants twig entries name our copies (`source_ref`), the pack path
  moves to `vendor_source`, which the component index reports as origin.
- The USD route's reference instances are our converted spruce MIs.

### 2026-11-28 — Library status and origin, DT_TreeLibrary

#### Added

- **Library manifest status and origin** (XRFF-704): every tree in
  `data/input/tree_catalog.toml` carries `status` (candidate / accepted / retired) and
  `origin` (E###, `pack:<path>`, `legacy-r46`) from the new tracked
  `data/input/tree_status.toml`; a held tree is a candidate. `growpy-tree-catalog status`
  re-applies the file without a rebuild; `check` reports a tree without origin as missing.
  `catalog_index.toml` rows get both fields: a part is accepted while an accepted tree
  uses it. `accepted_meshes()` is the port filter. Backfill: the 147 r46 trees are
  accepted with origin `legacy-r46`, except the held Scots pine r07 h30.

#### Changed

- `growpy-pve-catalog` and the USD route build `DT_TreeLibrary` (was `DT_TreeCatalog`,
  decision 2026-11-27); the legacy table keeps its name until XRFF-707 retires it. The
  schema assets `ST_TreeCatalogEntry` and `DT_TreeCatalogTemplate` keep theirs.

### 2026-11-28 — Tree library boundary check

#### Added

- **`growpy-library-check`** (XRFF-703): byte scan of every package under the tree library
  roots (`TreeLibrary` and, during the migration, `Generated/Trees`). A library package may
  reference only its own root, `/Engine`, engine-plugin content and
  `/Game/00_XRFF/20_DigitalTwinDatabase`; every other reference (experiment folders, vendor
  packs, `30_Forest/Materials`) is listed per referencing package, FName-numbered names
  resolved, and the command exits 1.

### 2026-11-26 — Leaf materials follow the season, conifers on an evergreen curve

#### Changed

- `SpeciesAssetSpec.seasons` is True for every species (conifers were Seasons OFF). The foliage
  material script still sets the `Seasons` switch explicitly and checks it back.
- Conifer foliage materials get `Season Color 1` (spring flush: the needle map's mean colour
  lifted 12 % towards white) and `Season Color 2` (winter: x 0.85) from the needle map, so
  needles darken a little in winter and never turn brown. A twig's own fall map still wins.
- `compare_capture.py` sets the foliage MPC's Season Strength to mid-summer (job key
  `season_strength`, default 0) beside Health, so boards show Seasons-ON leaves green instead of
  needing Seasons-off material copies.

### 2026-11-21 — Growth JSON: engine-derived bud attributes (opt-in)

#### Added

- `derive_engine_attributes()` and `build_growth_data_json(derive_bud_attributes=True)` fill `budHormoneLevels`, `budDevelopment`, `budStatus`, `budLightDetected` (proxy) and `plantGradient` with PVE's own formulas instead of constants. The hormone-based distributors of Epic's graphs keep only points with `Ethylene <= threshold` and placed nothing on an imported Grove skeleton (E136 step 2). Off by default: the catalog's parametric route is unchanged.

### 2026-11-20 — Ruff is the only formatter and linter

#### Changed

- `environment.yml` resolves from conda-forge only (`nodefaults` replaces `defaults`).

#### Removed

- `black` and `mypy` leave the `dev` extra, and `[tool.mypy]` leaves `pyproject.toml`:
  Ruff formats and lints, and no script, test or hook ran mypy. The `ruff` floor rises
  from 0.0.250 to 0.2.0 so the `[tool.ruff.lint]` section is read. The devcontainer and
  the Copilot instructions name Ruff instead of Black and flake8.

### 2026-11-18 — Tree catalog moves to TreeLibrary

#### Changed

- The tree catalog root (`ue_layout.TREES_ROOT`, `[unreal] project_path` /
  `pve_content_root`) moves from `/Game/Generated/Trees` to
  `/Game/00_XRFF/30_Forest/TreeLibrary` (owner 2026-11-18). growpy writes there from the
  next full regeneration; nothing is moved in the editor, and the old root stays
  (`LEGACY_TREES_ROOT`) until the new one is verified.
- Subfolders are renamed: `Graphs` -> `Structures`, `GraphsStatic` ->
  `StructuresStatic`, `Foliage` -> `Twigs`, `Catalog` -> `Trees`, `CatalogStatic`
  -> `TreesStatic`; `Materials`, `Wind` and `DT_TreeCatalog` keep their names.
  Bark intake instances go to `Materials/Bark`, vendor part copies to
  `Twigs/ThirdParty/<pack>`. Every path derives from `ue_layout`.

#### Added

- `growpy-tree-catalog build` also writes `data/input/catalog_index.toml`: one
  generated row per catalog component (structure, twig, spray, compound,
  material, tree) with source, licence, path, cost fields where known and status.
- `growpy-twig-catalog`: sources `greenleaf` and `fab`; a vendor `source_ref` may
  be a pack path `pack:<Pack>/<path>` (`resolve_pack_ref` maps it to `/Game/` or
  `/Game/10_ThirdPartyAssets/`); optional `nanite_triangles`, `textures` and
  `status` (`candidate`, `shipped <release>`, `held <release>`, `retired`) are
  checked when present. The eight MegaPlants pine entries use pack paths.

### 2026-11-13 — Bark tile pair: one material per branch generation (XRFF-679)

#### Added

- `bark_source_per_species.<species>` takes `trunk` and `branch` sources. Each is an
  intake id from `data/input/materials/catalog.toml`; the trunk can instead be an
  atlas strip `{ material, u_range, y_scale }` (spruce).
- Generation 0 reads `MI_<species>_bark`, generations 1+ read
  `MI_<species>_bark_branch`. Both are trunk-master instances; the asset script
  copies each source into its instance.
- The plan writes one setup per generation: material, U range and YScale
  (`bark_tile_pair_setups`). A tile wraps `round(2π r / width)` times around the
  generation's base circumference, with YScale `width / height`, so the bark keeps
  its real scale instead of Grove's `texture_repeat` ratio. A `grove-wraps` intake
  falls back to that ratio.
- The graph builder writes and reads back each setup's material and range.
- Off unless a species names `trunk` and `branch`; it can't be combined with atlas
  `u_ranges`.
- `growpy-pve-assets` builds `MI_<species>_bark_branch` beside the trunk bark when a
  species has a pair (intake ids resolve to their instances through the material
  catalog), and takes `--calibration` so a test can run from a calibration copy while
  the shipped catalog keeps its barks.

### 2026-11-13 — Catalog print, kept live by the export

#### Added

- **`growpy-catalog-print`**: an A4 landscape PDF of the tree catalog in three parts
  (owner request, 2026-11-13). Structure: a true-scale side view of every catalog
  skeleton. Twigs: a render of every twig prototype with its size and triangle count.
  Materials: a bark render per species with its material source. `--publish` writes
  `XRFF_TreeCatalog.pdf` beside the UE catalog (`Content/Generated/Trees/`), copies it
  to the knowledge hub (`Pics/`) and regenerates the hub note
  `04-LOGIC-TIER/tree-catalog-overview.md`.
- `ue_scripts/capture_catalog_previews.py` renders the twig and bark previews in a
  sandbox level (run it three times; Nanite and textures stream in between calls).
- `growpy-pve-export` rebuilds and publishes the print after every export that wrote
  at least one graph. `--no-catalog-print` skips it; a failed print only logs a warning.
- **`growpy-catalog-backup`**: the catalog lives in the UE project (no version control)
  and its skeletons in gitignored output, both on one disk. The tool mirrors the UE
  catalog folder, the `r??` skeleton ladders (no USD exports, no plan copies), the plan
  folders and the bark intake to the lab share (`40_SideProjects\tree_catalog\`), copies
  only what changed and writes a sha256 manifest (owner, 2026-11-13). About 13 GB.

### 2026-11-13 — Beech: no crown floor on the new skeleton

#### Removed

- **The beech crown floor** (`[pve_calibration.species.european_beech.crown_floor]`,
  r07 0.40 / r10 0.30). It cut away low side branches and gated foliage below a share of
  the tree height on the old umbrella skeleton. The release 1 beech skeleton (owner,
  2026-11-13: E69 `t3p20_ds25` seed 512) grows a clean stem in Grove. On it, the floor
  would cut real crown at 20 m (crown from 5.5 m against a floor at 8 m).

### 2026-11-12 — Branch trim: PVE Carve before the mesh builder

#### Added

- **`carve_trim`** in a species block (owner request, 2026-11-12): the share of lateral
  branch length that PVE's Carve node (radius basis) cuts off the thin, bendy branch
  ends. The node sits between the growth-data importer and the mesh builder, so mesh,
  bones and foliage all see the trimmed skeleton.
- The plan finds each tree's Carve value for that share and solves the twig density on
  a trimmed model copy (`<growth json>.carve.json`, new module `pve_carve_model`, which
  mirrors `FPVCarve::CarveFromTop`). The leaf area stays on target. DBH, height and the
  leaf-area target come from the full skeleton.
- On the r07 h20 conifers, a 15 % trim takes Carve 0.002–0.007 and a 30 % trim
  0.005–0.012. The density rises to compensate (spruce 81 → 93 → 110 per branch).
- Off by default. Spruce, silver fir, Douglas fir and Scots pine set `carve_trim = 0.15`
  (owner, trim review sheet: the 15 % arm looked best on every species). The trim takes
  effect at the next export.

### 2026-11-12 — Tree catalog manifest (XRFF-678)

#### Added

- **`growpy-tree-catalog`**: `build` writes `data/input/tree_catalog.toml`, one generated
  entry per catalog tree asset. Each entry records:
  - structure (growth JSON, stand radius, height, DBH);
  - twig set and bark material (the material-catalog id where the instance is an intake
    entry);
  - variant, the exported skinned and static meshes;
  - twig count and leaf area against target;
  - bones;
  - the pass/fail traits of the target sheet.

  It reads the PVE plan manifests (a later plan of a tree replaces an earlier one), a bones
  dump and `tree-structure-target-sheet score` CSVs. `check` lists assets with missing
  entries (exit 1) and out-of-target traits (reported, not failing).
- **`ue_scripts/dump_catalog_bones.py`**: writes the asset registry Bones count of every
  catalog skeletal mesh to `<project>/Saved/growpy_catalog_bones.json` without loading a
  mesh.
- The manifest lives in `data/input/`, not `config/`, because growpy merges every
  `config/*.toml`. It is a record only: the export reads it once bark stages by DBH exist
  (owner, 2026-11-12).

### 2026-11-12 — Silver fir, Douglas fir and pine take the spruce placement

#### Changed

- **Silver fir, Douglas fir and Scots pine use the spruce twig placement** (owner
  decision 2026-11-12): random roll, twig size graded along the branch, base scale 3,
  no tip cap or leader layer, and spruce's bare-stem start on small trees. Douglas fir
  and pine get their own `pve_calibration` blocks. A species block does not fall back
  to the conifer defaults, so they repeat fullness 4 and distichous phyllotaxy as the
  spruce block does.
- Leaf area is now on target (±3 %) for all 46 trees, where the old catalog was capped
  below it: Douglas fir from 30 m up carried only 10–27 % of its target. Twig instances
  over the ladders:
  - fir 200,403 → 32,449;
  - Douglas fir 248,594 → 77,821;
  - pine 49,174 → 6,536.
- **Bone reduction 1.0** for the three species (fir and Douglas fir were 0.7; pine had
  none). Bones on the r07 h20 trees:
  - fir 5,969 → 2,401;
  - Douglas fir 2,850 → 904;
  - pine 2,312 → 343.
- Takes effect at the next export of each species. The big Douglas firs (up to 10,832
  twigs, ~250 M foliage triangles at h45) need one export click each.

### 2026-11-12 — Twig size steps down where a tree would sit on the density floor

#### Added

- **`min_density`** in a `pose`: when the offline solve lands below this many twigs per
  branch at the pose's base scale, the plan re-solves at 0.85x the scale, down to 1.0.
  Large twigs otherwise put small trees (and many-branched firs) on the one-per-branch
  floor, overshooting their leaf area. Spruce uses 10: its h05 saplings land on target;
  h10 and up are unchanged. With the same pose, all 62 spruce, silver fir, Douglas fir
  and pine trees plan within ±3 % of target.

### 2026-11-12 — Spruce: clumped twig placement, fewer bones

#### Changed

- **Norway spruce has its own `pve_calibration` block** with the clumped pose (random roll,
  twig size graded 1.89 → 0.56 along the branch, base scale 3, no tip cap or leader layer).
  On the r07 h20 tree the solve places 1,592 instances on the leaf-area target instead of
  16,285 capped below it. Takes effect at the next spruce export.
- **Spruce bone reduction 1.0** (was 0.7): 2,307 bones instead of 5,838 on the same tree.
  The sway is judged in the twin after the next export; 0.7 is the fallback.

### 2026-11-12 — Bark material intake (XRFF-679)

#### Added

- **`growpy-material-intake`**: every bark material comes in as one folder,
  `data/input/materials/<id>/` (only its `material.toml` is tracked: catalog key,
  tile size, normal convention, origin, required licence and `redistributable`).
  `fab` writes the folder from a Megascans set in the Fab launcher cache, `grove`
  from a Grove bark; `build` checks it (including the normal convention by a curl
  test), packs the `_NAH` map, writes the UE script for `MI_<id>` and regenerates
  `data/input/materials/catalog.toml`.
- **`pack_bark_normal`** takes measured AO and height maps when a source has them.
- **`growpy-material-intake set`** takes any folder of texture maps (custom sets, scans):
  maps are recognised by name (BaseColor/Albedo/Diffuse, Normal, Roughness or inverted
  Gloss, AO, Height/Displacement), 16-bit maps rescaled; tile size, licence and source
  reference are arguments, the normal convention is measured.
- **`part = "trunk" | "branch"`** (`--part`) marks bark for generation 0 or for
  generations 1+, for the trunk-tile plus branch-tile test against the MegaPlants atlases
  (owner rule 2026-11-13: tiles by default). Taken in: Megascans oak (trunk) and chestnut
  (oak branch), Grove `maple_a60` (maple trunk), Megascans beech (maple branch); the Nordic
  spruce tile is now a branch tile.

#### Changed

- **Douglas fir takes its own Megascans bark** (`fab_douglas_fir_bark`, a 1 x 2 m
  tile) instead of the Norway spruce atlas: live without a re-export.
- **Silver fir takes the Megascans "Beech Bark"** (`fab_beech_bark_silver_fir`, smooth
  pale grey, a tile) instead of the spruce atlas; the library has no fir bark. Norway
  spruce keeps the atlas for release 1; a Megascans spruce tile
  (`fab_nordic_spruce_bark`) is in the catalog for the owner's comparison.

### 2026-11-12 — Conifer bark without the moss texture

#### Changed

- **The four conifers leave the Grove `fir_70` bark** (a yellow-green moss bark).
  Scots pine takes the MegaPlants Baltic pine lower bark (project instance
  `MI_XRFF_ScotsPine_Bark`). Norway spruce, Douglas fir and silver fir take the Norway
  spruce atlas (four strips, `y_scale` 0.8), which reaches their meshes at their next
  export; silver fir's own grey bark is not in the library.

#### Added

- **`tiled = true`** in `bark_source_per_species` takes a source bark that is a seamless
  tile rather than an atlas: it wraps like a Grove bark and needs no `u_ranges`.

### 2026-11-12 — Clumped twig placement as a pose option

#### Added

- **`orient = "RANDOM_ROLL"`** in a species' `pose` (`config/pve_calibration.toml`) drops the
  aim and face vectors and lets a ROLL jitter entry orient each twig, which clumps sprays
  around the branch instead of laying them flat in its plane. Default stays `AIM_FACE`.
- **`scale_ramp_basis` / `scale_ramp`** in a `pose` grade twig size along each branch (a
  graded ramp needs `BRANCH`). The offline leaf-area solve divides the ramp's mean square
  back out, and is unchanged for flat ramps. No shipped species uses either yet.
- **`base_scale`** in a `pose` is a fixed instance-size multiplier; the solve divides its
  square back out, so larger twigs come with proportionally fewer instances. Measured
  density rows keep 1.0.

### 2026-11-12 — Round stems and bark with depth

#### Changed

- **PVE graphs set the stem ring divisions** (MeshDetails node, 12/64 by default, Epic's
  MegaPlants oak values). The PVE default 6/12 left trunks visibly faceted.
- **Bark normal maps import with the green channel flipped.** Grove and MegaPlants bark
  normals are OpenGL; Unreal expects DirectX.

#### Added

- **`growpy-pack-pve-textures --bark`** packs each Grove bark normal into the `_NAH` layout
  the trunk material reads (normal R/G, derived AO in B, height in A), so Grove barks get
  AO and height instead of rendering flat.
- **`bark_source_per_species`** in `config/pve_calibration.toml` takes bark from a
  MegaPlants material instance (oak, maple) or uses one as a template (beech). Atlas barks
  carry per-generation U ranges (`u_ranges`), without which the atlas's cut-end strip shows
  as a yellow stripe.

### 2026-11-12 — Exported DBH follows measured stand trees

#### Changed

- **Beech, Norway spruce and silver fir export at the measured median DBH** of
  stand-grown trees of their height (`config/dbh_targets.csv`, beech from canopy trees),
  at full weight (`[export] dbh_measured_weight = 1.0`) and with no sapling fade-out.
  At 20 m a beech now exports at 17 cm instead of 29 cm. Other species keep the
  yield-table nudge (`dbh_nudge_weight = 0.5`); a DBH from the input CSV still wins.
  `dbh_target_table = ""` restores the old behaviour.

## [0.6.0] - 2026-10-30

### 2026-10-30 — pylometree pinned to its release

#### Changed

- **pylometree is pinned to the `v0.4.0` release tag** instead of commit `d67e8bf` on its `dev`
  branch. v0.4.0 is the first release carrying the Forrester leaf-area equations.

### 2026-10-28 — Structure evaluation and the survey move to their own repos

#### Removed

- **`growpy.structure` and the 16 structure tools moved to the internal repo tree-structure**
  (owner decision, history kept). They are QSM standardisation, descriptors, the reference
  store `data/input/structure_reference/`, score, gate, adequacy, point-cloud metrics,
  synthetic scans, prototypes, the branching model and the gallery. Their commands are now
  `tree-structure-*` (for example `growpy-qsm-gate` → `tree-structure-gate`) and run in the
  `tree-structure` conda env. No released version contained them (v0.5.0 predates them).
- **`web/expert-survey/` moved to the internal repo tree-survey.**

#### Changed

- **`growpy-structure-regrow` grows only.** Arms go to `data/output/regrow/<species>/<arm>/`.
  Score them with `tree-structure-score-arm <arm dir>` in the tree-structure env. `--score-only`
  and `--reference` are gone.

### 2026-10-28 — Tree look survey

#### Added

- **`web/expert-survey/`: a one-tree rating app with a growing item set (XRFF-593).** One
  card at a time shows a leaf-off skeleton, its species and height, and a 1.75 m person drawn to scale.
  The rater answers one question on a 1–5 scale: does it look right for that species grown
  in a stand? The tree's source (scanned or generated, and which) is shown right after the
  vote, with optional "what looked off" flags. There are no accounts: a device id stays in the
  browser, and invitation keys are set with `SURVEY_KEYS`.
  - `add_items.py` draws trees into an item store that is not in git. Real and generated
    trees are balanced per species and height class. Real trees whose stem would look broken
    on the card are skipped. Rerunning adds only what is missing, and the server picks up new
    trees without a restart.
  - `analyse.py` centres ratings per rater. It reports the real-vs-generated AUC per species
    and per source group, and gives each tree a verdict: reference, implausible or open.
- **`tree_icon(..., figure_m=...)`** adds a person of that height at the tree's scale and
  draws line widths true to the frame. Catalog icons and galleries are unchanged.

### 2026-10-26 — PVE Bone Reduction per species

#### Added

- **PVE Bone Reduction in the catalog graphs.** `[pve_calibration]
  bone_reduction_strength_per_species` (0-1) sets it per species, for species with a block and
  for those built from the defaults alike; a block or the defaults can also carry
  `bone_reduction_strength`. Above 0 the graph builder wires a Bone Reduction node between
  MeshBuilder and the foliage distributor, Epic's order on the MegaPlants pines (strength
  0.55-0.70 there). The node rebuilds only the bone data of the finished mesh, so geometry and
  twig placement stay as they are; the wind deformation gets coarser. Shipped (owner decision):
  0.7 for European oak, silver fir, Norway spruce and Douglas fir, 0.6 for European beech;
  estimated from the catalog growth JSONs that keeps about 56 % of an oak's bones, 51 % of a
  fir's or spruce's, 40 % of a Douglas fir's and 78 % of a beech's. Why: a scene's distinct
  wind-skinned meshes share one transform buffer (16 entries per bone, 2^22 in all), and the
  ECOSENSE plot used 85-101 % of it; meshes past it render in their rest pose. A re-export
  applies it. `SpeciesCalibration.bone_reduction_strength`,
  `TreeChainSpec.bone_reduction_strength`.

### 2026-10-26 — bark instances can follow a separate master

#### Added

- **`growpy-pve-assets --bark-master-material`.** The bark instances are parented to (and read
  back against) this material when it is given; the leaf materials and the clone-source check
  stay on `--master-material`. XRFF_Twin parents the bark to its copy of `MA_Foliage_Trees` that
  thins or thickens the trunk to the database DBH, and a re-run without the flag would put the
  bark back on the plugin master. `PVEAssetPlan.bark_master_material`; empty = the master.

### 2026-10-25 — evergreen conifers keep out of the season

#### Changed

- **`growpy-pve-assets`: the leaf material's `Seasons` switch follows the habit.** Broadleaves
  and larch keep it on, evergreen conifers (spruce, fir, pine, Douglas fir) get it off, so the
  foliage actor's autumn colouring no longer turns their needles yellow and brown. The
  generated script sets the switch instead of keeping the cloned sample's, and its read-back
  check expects the habit's value. `SpeciesAssetSpec.seasons` gives it per species.

### 2026-10-23 — Unreal layout per project (XRFF_Twin)

#### Added

- **`[unreal] pcg_trees_graph`**: the PCG graph `growpy-pve-catalog` points at `DT_TreeCatalog`.
  Its path differs per project, so it is config like `db_path`; the default stays the old
  XRFFL_Dev path. `growpy-pve-catalog` now takes the schema folder, the catalog and the graph
  from config (`db_path`, `pve_content_root`, `pcg_trees_graph`); `--catalog` and `--pcg-graph`
  still win. The repository's `config/unreal.toml` points at the reference project XRFF_Twin
  (`/Game/00_XRFF/20_DigitalTwinDatabase`, `/Game/00_XRFF/30_Forest/PCG/Trees/PCG_Trees`).

#### Fixed

- **USD-route material batch without `MA_Foliage_Trees`.** When the project keeps no copy at
  `db_path` (XRFF_Twin has none), the batch parents to the PVE plugin's master instead of
  aborting; it reports "Parent material not found" only when neither exists.

### 2026-10-21 — static twins for the surround forest

#### Added

- **`[unreal] pve_static_twins`** (on in `config/unreal.toml`). Every PVE chain gets a second
  Export node on the same distributor, `export_mesh_type = STATIC_MESH`, writing `SM_<name>`
  (`static_twin_name`: `SK_` → `SM_`) to `<pve_content_root>/CatalogStatic/<species>`. One
  click exports both meshes, and the two cannot drift apart. The plot trees stay skinned for
  wind. The UE surround forest spawns the static twins, because skinned instances cost CPU per
  component and per instance: in XRFF_Twin a 180 k-tree skinned ring added 15–35 ms game
  thread and its static twin about 1 ms. The coverage manifest records each twin as
  `static_asset`; `expected_mesh_count` still counts the skinned meshes. Oak static builds run
  16–18 min each, so allow for the doubled export work.

#### Fixed

- **Bark normal maps import as `TC_MASKS`, not `TC_NORMALMAP`.** `MA_Foliage_Trees`' trunk
  function reads ambient occlusion from the Normal map's B channel (MegaPlants ships its bark as
  `_NAH`: normal, AO, height). BC5 normal-map compression keeps only R/G, so B read 0, the bark
  received no indirect light and every shaded trunk rendered black. Both import paths
  (`unreal_texture_script`, `pve_asset_script.import_bark_texture`) now use Masks; the Grove
  normal's B (the normal's Z, mean 0.96–0.99) acts as near-neutral AO. Existing projects: re-run
  the PVE asset step, which re-applies the setting and then recompiles each bark instance. A
  compression change alone is not enough: until the instance is recompiled
  (`update_material_instance`), its trunks render the grey placeholder checker.
- **Leaf colour maps keep their coverage in every mip.** The packed twig Base Color now imports
  with `do_scale_mips_for_alpha_coverage` at the master's 0.333 opacity clip. Without it the
  averaged alpha of a large leaf stayed above the clip in the lower mips, and from about 8 m
  every leaf card rendered as an opaque square, so the canopy read as blocks. Re-running the PVE
  asset step re-imports the maps and recompiles the foliage instances.

### 2026-09-17 → 2026-10-20, condensed (`dev` commits not itemised above)

#### Added

- **Competition from real neighbours** for the stand ladder, with DBH nudged toward an envelope
  allometry. The ladder reaches the tall trees (h05..h45) with a database-derived maximum
  height and stops early on exported trees only.
- **`growpy-pve-gallery`**: the PVE catalog in gallery levels, one per species, trees in the
  wind. The PVE plan writes the gallery scripts.
- **`growpy-twig-audit`** judges where the PVE plan places foliage, offline, per catalog cell
  (XRFF-525). Its config lives under `[twig_audit]`.
- **Leader layer** in the PVE plan: sprays along the conifer leader, not just one at the tip
  (XRFF-524).
- **`growpy-pve-catalog --no-load`** checks that meshes exist without loading them (XRFF-522).

#### Changed

- **PVE crowns:** height-keyed twig start, need-based `base_scale`, conifer crown-base cut, a
  crown floor per stand radius, beech fullness 1.5.
- **Stand radii:** `pve_catalog` joins on radius (0/7/10) instead of a boolean competition flag;
  r00 is dropped from the ladder, so the radii are r07/r10 (XRFF-522).
- **Conifer presets:** no upturned shade tips, `turn_to_horizon` 0.1 for Douglas fir, spruce and
  silver fir (XRFF-523); Norway spruce (C14), silver fir (F1) and Douglas fir (T) tuned toward
  real structure. Ash picks its seed per radius.
- **PVE leaves** use `MA_Foliage_Trees`, carry translucency in the Normal map's blue channel and
  take their relief from the colour.
- **Unreal paths** follow the agreed project layout and the merged XRFF content layout
  (XRFF-505, XRFF-553); the content is sorted by asset type under `/Game/Assets/Trees`. The
  asset script refuses a level that already holds trees.

#### Fixed

- **PVE bark** wraps around the trunk as often as Grove does.

## [0.5.0] - 2026-09-17

### 2026-09-16 — every exported asset carries a TAMF record

#### Added

- **TAMF (Tree Asset Metadata Format) 0.2** — `io/tamf.py` writes `<prefix>.tamf.json` next to
  every exported stage on all three routes (USD assembly, PVE growth JSON, Helios OBJ) and, on
  the USD route, the same record as `customData["tamf"]` on the default prim. The record
  states species (GBIF key), the captured height and the exported DBH, the height–DBH
  calibration exactly as the allometry artifact fitted it (yield-table file, region, site
  index, power-law parameters, R², fitted height range), the competition context and surround
  radius, crown base/tip height and plan-view crown area from the skeleton, and the geometric
  contract (metres, Z-up, stem-base origin, CityGML LoD3). `age_years`, `leaf_area_m2` and
  `stem_volume_m3` are `null` — pacing is disabled, foliage is placed in PVE, no volume
  integration exists — so the record never claims more than the pipeline did. Schema:
  `schemas/tamf.schema.json`; reference: `docs/reference/tamf.md`. `TreeExportContext` gains
  `surround_radius_m` and `cycle`. Asset-side exchange component of the Digital Forest Twin
  profile (publications `digital-forest-twin-standard`).

### 2026-09-15 (evening) — the PVE Export click runs unattended

#### Added

- **`growpy-pve-export`** triggers the Export of PVE graphs in the running editor without a
  hand on the mouse. The Export button is a toolkit action (`FPVEditor::OnExport`) with no
  Python or reflection route, so the tool drives the editor's own UI: remote Python enables
  `Accessibility.Enable` and opens the graph, the PCG profiling log tells it when the graph
  has executed, a posted mouse press + Ctrl+E fires the command, and the export-settings
  dialog (Batch + Export) and the overwrite prompt (Continue) are confirmed through Windows
  UI Automation. It then waits for one `Mesh exported successfully` line per export node and
  saves the export folders. Needs neither focus nor an unlocked desktop (verified through a
  locked workstation). A full-tree UI Automation walk of the editor costs 45–250 s, so the
  toolbar button is addressed by its window offset and the dialogs by a shallow search that
  skips the details view; `--toolbar X,Y` overrides the offset and a UIA search is the
  fallback. Ships `pve_export_drive.ps1` + `pve_export_uia.ps1` as package data.

### 2026-09-15 (afternoon) — one density, a growing shell for every species, Grove's conifer presets

#### Changed

- **`[surround] density = 0.75` for every species and radius**; the per-species and
  per-radius density tables are empty (last fitted values kept in comments). Owner
  decision: the fitted thresholds moved crown shape only marginally against seed noise; a
  tree that collapses under 0.75 gets a different seed, not a different density.
- **`[surround] grow = true` for every species** — the shell rises with the conifers too,
  as it did for the 2026-08-13 catalog. The static conifer shell (2026-08-25 / 2026-09-14)
  gave a bole but a crown 0.27–0.43 wide for its height; the growing one gives the
  in-stand form (0.13–0.20). `[surround.grow_per_species]` is empty.
- **Conifer presets are Grove's own again.** `preset_patches.json` no longer patches
  norway_spruce or silver_fir (drop_decay/drop_weak ramps, fir `drop_shaded`); douglas_fir
  and scots_pine were never patched. All four baked presets are key-for-key equal to
  `src/the_grove_23/presets/`.
- `growpy-sweep-surround-density --radii` and `growpy-summarise-surround-density --radii`
  run and read a sweep at a shell-distance set other than the production one;
  `--max-stage` on the summariser ignores stages above the production cap in the gate.

### 2026-09-15 — shell densities decided; the summariser gates on crown base, per seed

#### Changed

- **All 11 `[surround.density_per_species]` values re-fitted from the r08/r16 sweeps**
  (conifers under the static shell): spruce / fir / pine 0.95, douglas 0.85, birch 0.70
  (three seeds), beech 0.75, ash / oak / maple 0.55, linden / cherry 0.75. The previous
  values were the 2026-08-28 growing-shell fits and had never been replaced by the sweep,
  so the 2026-09-14 catalog ran at them; regenerated at the new values the same day.
- `growpy-summarise-surround-density` groups arms by **seed** (a density passes only when
  every seed passes; `n` and the ratio range are printed; `--min-seeds`), refuses to rank
  a single-seed broadleaf on the crown-ø axis, and its default `--gate-axis` is now
  **`base`**: r08's crown base must sit above r16's. The crown base was the sign-stable
  radius axis in every sweep (31/31 static-conifer cells, 6/6 seeded birch cells), where
  crown width flips with the seed. `habit` keeps the old broadleaf-DBH / conifer-crown-ø
  split for re-reading earlier verdicts.

#### Fixed

- The stale-export clean at the start of step 4 derived the species directory with its
  own normalisation that kept hyphens, so "Small-leaved linden" cleaned
  `small-leaved_linden/` (absent) and the export's `small_leaved_linden/` was never
  emptied: every re-run at a new density left the old DBH-named assemblies behind and
  the run summary counted them (10 for 6 produced). Now uses the export's own slug.

### 2026-08-04 → 2026-09-14, condensed (186 commits on `dev`)

No entries were written during this period; this block summarises it by theme. Commit
subjects on `dev` carry the detail; the measurements are in the XR Future Forests Lab
knowledge hub (`90-DEEP-DIVES/04-LOGIC-TIER/growpy-surround-density-calibration`,
`growpy-crown-density-ratchet`) and on Linear XRFF-320 / XRFF-356 / XRFF-390.

#### Changed — the dataset matrix

- The catalog is **11 species × h05/h10/h15 × r08/r16 = 66 assemblies**. `[forest]
  max_height` 25 → 15 and `usd_format` → `usda` (`5eacb91`); `[surround] radii` moved
  [0, 8, 16] → [5, 10, 20] → **[8, 16]** (`fee285e`, owner decision 2026-09-11) — there is
  deliberately no r00 open-grown variant. Density variants stay off.
- **Crown density is no longer corrected in growpy** (`091b0ac`, 2026-09-10): it is
  calibrated in the PVE distributor against Forrester (2017) leaf area. growpy owns crown
  *structure*; the shell density varies per species and radius
  (`[surround.density_per_species_radius]`, `3cc67e8`), with shell height as a second lever
  (`bac10b5`) and a per-species grow/static split (broadleaves grow the shell, conifers
  keep it static — `85fe679`, `ada7940`).
- Crown geometry calibrated per species against published forest allometry (`9047c4f`);
  the Grove knob → crown property map is documented per species (`8fa3068`). Conifer drop
  ramps are declared, not flat-scaled, and get a floor so the tree still builds a stem
  (`c477dff`, `c058f07`); wild cherry gets a drop-rate patch (it stalled at 15 m under
  the shell, `339ce8d`). Shade-induced structural collapse traced to the shell and the
  yield-table pacing curve, not branch shedding (`3bdec66`, `4fe9d5c`, `e615729`).

#### Added — tools

- `growpy-sweep-surround-density` / `growpy-summarise-surround-density`: the surround-density
  sweep harness, in the repo with resume, pruning and per-arm measurement (`34f5a53`,
  `b932418`); `growpy-crown-metrics` (forestry crown dimensions from exported assemblies,
  `429fc3d`); `growpy-calibrate-crown-density`, `growpy-icon-metrics`.
- `growpy-preflight-assembly`, `growpy-ue-import-probe`, `growpy-ue-viewport-probe`
  (SceneCapture2D + post-tick collection, `b311386`); `ue_exec` watchdog gains a VRAM arm
  (`7d15975`) and a resumable relaunched editor (`06f9fc3`).
- `growpy-derive-twig-ladder` and the fir foliage size ladder (seven sprays overlaid on
  the Grove twig, derived at conversion, not stored — `7f181da`, `69fc16d`, `8cbbe70`).

#### Added — PVE route (in-engine growth)

- **Growth-data JSON route** replaces the deprecated Preset-Loader path: real branch
  generations, calibrated radius, decimation as a fraction of trunk radius (`2952f7d`,
  `dd6dbea`, `9231d0e`); `lengthFromRoot` is path length (`9d36300`); a branch's last
  point gets a real apical direction (`46f9a03`).
- PVE graphs are **authored from growpy** per species from a forest export
  (`1b6907a`, `1b07c44`; `generate_pve_graphs` in `unreal.toml`, still `false`), carrying
  the measured twig pose (`26fcbe0`), jitter (`6c55842`), vector ramps (`d01180b`),
  Voxelize by default (`fed4f0d`). The twig palette is authored in PVE's part frame at
  import (`1e02276`, XRFF-445); palette + bark material have an owner,
  `growpy-pve-assets` (`475f0eb`, `e47ceb3`); `growpy-pve-leaf-area` measures leaf area
  at the scale the distributor actually places at (`6fe19f7`).
- `config/pve_calibration.toml` tracks the measured densities and poses (`20e21c7`,
  `11a7198`); it is read as its own file, not through the config merge.
- Materials: per-species PVE material instances the MegaPlants way, virtual textures,
  packed twig atlases (`daf1af5`, `8fa3263`, `0434b9e`, `b08af7b`).

#### Added — compound foliage parts (XRFF-356, experimental)

- A Grove subtree and its leaves bake into one welded USD part (`0db2e10`); parts are
  shared by package path (`3d43e67`); a leafy subtree never gets a twigless prototype
  (`b447752`); the compound path assembles correctly on a conifer (`4fb5c25`).

#### Fixed

- Step 4 no longer reports OK after an export failure or leaves a 0-byte artifact, and a
  MemoryError is reported as memory (`0eebe4a`, XRFF-331/333); an import is recorded as
  done only once its package is on disk (`d8436c5`, XRFF-332); a lost stage is named as a
  build shortfall and counted per radius (`e753f16`, XRFF-334).
- Twig orientation quaternion read as a quaternion, not a 3-vector (`646e8f5`); twigs
  deleted by `build_cutoff_thickness` are recovered instead of guessed (`c491431`); dead
  twigs no longer render as one upright cluster (`a279092`); DBH scaling axis and
  branch-connection artefacts (`fc91ca7`, `ea0bac8`).
- Assembly instance cap 100k → 40k applied before the bone remap (`34c9d9e`, `68dcd68`,
  `a91bce4`); Grove `model.faces`/`model.points` hoisted out of the twig hot loops —
  dataset production 44 min/17 assemblies → 10 min/99 (`d861957`).

#### Removed

- GitHub Actions CI workflow and pre-commit config (`3f06ce1`); the empty `.gitlab-ci.yml`
  (`7faf244`); superseded tools (`45a1baa`).

## [0.4.0] - 2026-08-03

### Fixed

- Combined Helios OBJ export regenerated a fixed bark/twig_wood/twig_leaf
  MTL instead of merging the per-tree MTLs it actually referenced. Harmless
  while all per-tree OBJs used exactly those three unprefixed names, but a
  per-tree material prefix (XRFF-309's classification codes) would have
  made the combined OBJ reference materials the combined MTL never defines,
  silently losing every classification code. `_write_combined_mtl` now
  merges the source MTLs (dedup by name, first definition wins) instead of
  regenerating a fixed material set. Ported from main_tom. (XRFF-310)

- `simulate_forest_growth_with_snapshots()` crashed with `ValueError: too many
  values to unpack (expected 2)` for every species in the dataset job-matrix
  path -- a leftover `for (sp, sp_radius), ov in species_overrides.items():`
  from before `species_overrides` was re-keyed to `dict[str, PresetOverrides]`
  (radius dropped as a key when surround became a pure runtime parameter). The
  sibling loop in `simulate_forest_growth()` had already been fixed; this
  second copy, in the snapshot-based path step 4 actually uses, was missed.
  Found by running a full dataset production end-to-end: all 11 species failed
  identically at `PHASE 1: GROWTH SIMULATION WITH HEIGHT MILESTONES`, since
  Grove's own presets define native `_curve` fields (e.g. `drop_decay_curve`)
  independent of yield-table calibration, so `species_overrides` is non-empty
  and this loop always runs.

### Added

- 21 curated `stand_*.csv` fixtures under `data/input/` (`stand_1tree_*` through
  `stand_9trees_*`), covering single-species and mixed stands of all six
  `selected_*` species that Helios classification supports. Converted from
  main_tom's schema (`fid,species,x,y,dbh,height,z`) to dev's
  (`fid,species,x,y,z,dbh,height,twig_density`). The natural test inputs for
  classification (`stand_9trees_*` uses the full fid 1-9 code range) and for
  `export_mode = "helios"` runs. (XRFF-312)
- `Dockerfile`, `run_docker.sh`, and `.gitlab-ci.yml` for running
  resource-limited (CPU/RAM-capped) growpy jobs in a container, e.g. large
  `export_mode = "helios"` stands. `run_docker.sh` takes core/memory limits
  as arguments and an optional `GROWPY_MESH_DIR` env var for mounting
  external mesh data read-only. `.gitlab-ci.yml` only disables GitLab Auto
  DevOps; there is no CI on this project by policy. Added `.dockerignore`
  (excludes `data/output`, `data/tmp`, `.git`, caches) so the build context
  doesn't include multi-GB generated output. Ported from main_tom, adapted
  for dev's `the_grove_23` module path and curated `environment.yml`
  (main_tom's is an uncurated `conda env export` dump; not ported).
  (XRFF-312)

- `[export] mode = "helios"` (default `"unreal"`): writes each tree's OBJ/MTL
  directly from the Grove model, bypassing USD, skeleton binding, and Nanite
  Assembly entirely for the trunk. Twig prototype meshes still come from the
  small, pre-existing per-species twig USD assets (shared static assets, not
  per-tree data); twig placement uses the same USD-independent
  `extract_twig_placements_from_model` the assembly path uses internally, so
  placement is identical between modes. Composes with per-tree Helios
  classification codes and simplification ratios. Only implemented for the
  multi-stage pipeline (`[forest] height_interval > 0`, the default); the
  standard growth-cycle pipeline logs an error and refuses the combination
  rather than silently running the USD path. Ported from main_tom, adapted:
  main_tom's version also skipped twig-placement USD writes for the whole
  assembly; here twig prototypes (not placement) still resolve via the
  existing static-USD reader, since duplicating that skeletal-attachment
  math without a way to verify it against real Grove growth was judged too
  risky for a port. (XRFF-311)

- Per-tree Helios++ classification codes for labeled point clouds:
  `[helios] classification = true` (or `--classification`) encodes a
  two-digit `[material][fid]` code (11-29) per material, fitting the
  0-31 LAS classification range. Requires `selected_*` species variants
  and at least leaf + wood materials per species; fid 0 is reserved for
  the ground plane. Trees with fid > 9 fall back to the default class
  (4, high vegetation) since the code space only covers fid 1-9 -- the
  run logs an explicit warning naming the exact coded/uncoded split.
  New `growpy.io.helios.classification` module. Ported from main_tom. (XRFF-309)

- Trunk meshes above 10M faces (`CHUNK_FACE_LIMIT`) are decimated in
  spatial Z-axis chunks instead of in one Blender pass, keeping peak RAM
  proportional to chunk size instead of total mesh size. Ported from
  main_tom. (XRFF-308)

- Height-DBH allometry (`DBH = a * H^b`) is now a first-class, standalone
  artifact at `data/assets/allometry/<species>.json`, built by the new
  `growpy-build-allometry` CLI. The fit needs only a yield table's height and
  DBH columns, so it runs in seconds with no Grove simulation, no cycle axis,
  and no surround-radius axis. Previously it was produced only as a by-product
  of the two-pass calibration run and stored inside each seed.json's
  `_yield_table_calibration` block, which `_strip_previous_calibration`
  deletes between runs.
- Export-time DBH correction now fades out below the yield table's own height
  range, leaving Grove's physically derived pipe-model diameter in place for
  saplings the table never described. Each artifact records `height_range_m`
  so the blend knows where the fit stops being supported by data.
- `[forest] growth_cycle_limit` raised 140 -> 160. Measured uncalibrated
  cycles-to-max-height: Douglas fir 147 (45 m), Norway spruce and silver fir 131
  (35 m), common ash 124 (30 m); everything else is under 105. At 140 Douglas
  fir could never reach its top stage -- with calibration either (151 cycles), so
  this was a pre-existing gap rather than a consequence of turning calibration
  off.
- `generate_forest_stages` now warns when a species fails to capture every
  milestone up to its ceiling. A shortfall used to be silent -- the run simply
  exported fewer stages -- which is why the Douglas fir gap went unnoticed.

### Changed

- `[helios.simplification.leaf_per_species]` is renamed to
  `[helios.simplification.per_species.<species_clean>]` and now covers
  bark/wood/leaf/fruit (previously leaf only). A `leaf_per_species` key still
  present in config is ignored with a warning naming the new key; it was only
  ever shipped commented-out in the template, so no user config depended on
  the old key. (XRFF-307)

- Bark and twig wood now take independent Helios simplification ratios
  (`bark` / `wood`), instead of sharing a single `wood` ratio. (XRFF-308)

- **Dataset production no longer reads or writes CSVs.** `generate-forest`
  gained `--species NAME`, which builds that species' job rows in memory from
  config alone (`Max Height` in tree_asset_lookup.csv, `[surround] radii`), and
  step 4's subprocess now passes `--species` instead of a merged CSV path. The
  CSVs never carried any information config did not already have -- every
  column was derived, and `x`/`y`/`z` were cosmetic separation -- so they were
  a cache of config that could silently drift from it. `--generate-csvs` still
  dumps them for inspection; nothing reads them back.
- **Steps 1-3 (prepare-assets, convert-twigs, create-models) also no longer
  need a CSV.** Each gained `--dataset`, which resolves species directly from
  `tree_asset_lookup.csv`'s `Dataset` column via
  `dataset_csv_planner._get_dataset_species()` -- the same source step 4's
  `--species` job matrix already used. `dataset_pipeline.py` passes
  `--dataset` to steps 1-3 by default and drops the
  `generate_dataset_csvs()`-before-every-run regeneration this replaces; an
  explicit `--csv PATH` still runs a step from a hand-authored species-lookup
  CSV. `step_runner.run_step123()` gained a `dataset_mode` parameter mirroring
  `run_species_step4`'s `--species` path.
- Species membership now comes from the `Dataset` column of
  tree_asset_lookup.csv rather than from globbing `*_merged.csv`. A file's
  presence was a second, hidden species switch: deleting a merged CSV silently
  dropped that species from the run, and `synchronize_dataset_csvs` would then
  prune it from `all_species.csv` to match. Both are gone.
- `generate_forest_stages`, `generate_forest_exports` and `export_forest_obj`
  take a `forest_data` DataFrame instead of a CSV path; loading moved up to
  `generate_forest.main`, which resolves it from either `--species` (dataset job
  matrix) or the CSV positional (real spatial layout).
- `--export-trees` is no longer synthesised for step 4. The child builds every
  job row for its species, so there is nothing to filter down to.
- **Surround is now a pure runtime parameter.** `create_grove()`,
  `get_species_overrides()`, `get_preset_path()` and `get_growth_model_path()`
  no longer take a radius, and the `.rNN.seed.json` preset family is gone along
  with `_radius_suffix`. A species has one preset and one growth model; the
  radius is applied only through `enable_surround()` at simulation time. This is
  what removes the per-surround-scenario model fan-out: the competition matrix
  now multiplies growth *runs*, which were always required, instead of *models*.
  `radius_label()` is unchanged -- output paths still separate variants.
- **Growth-pacing calibration is off by default** (`[calibration] enabled`).
  It costs two Grove passes per species and only matters when several real trees
  are co-simulated in one grove; dataset production grows to height milestones,
  where pacing does not change the result. `growpy-create-models` and
  `calibrate_species` remain available for the CSV -> plot path.
- DBH realisation at export moved out of `[calibration] align_dbh` to
  `[export] dbh_from_allometry`, since its input is the allometry artifact and
  needs no simulation. `calibration.align_dbh` and `export.radial_scale` are
  still read as deprecated aliases.
- **The milestone ceiling now comes from `tree_asset_lookup.csv`'s `Max Height`**
  rather than from a simulated growth model. The models are bounded by
  `[growth_models] max_height` (20 m), so their Chapman-Richards asymptotes
  either pinned at the 5x guard and fell back to ~20 m or ran away from the
  authored value -- giving the wrong stage count for 10 of 11 dataset species:
  Douglas fir 4 stages instead of 9, silver fir 3 instead of 7, European oak 3
  instead of 6, and Scots pine 11 instead of 6 (a 55 m ceiling for a 30 m
  species). Only silver birch was correct. Dataset totals are now 71 stages.
- `fit_height_dbh_model` now fits in log-log space instead of optimising raw
  residuals. The previous fit seeded from a log-log guess and then minimised
  absolute residuals, letting large-diameter rows dominate and systematically
  underestimating small trees -- by up to 58% *inside* a table's own height
  range (Douglas fir: table 12.1 cm at 12.9 m, fit 5.0 cm). Worst relative
  error across the 11 dataset species drops from 6-58% to 5-18%, and fitted
  exponents tighten from 1.10-2.26 into the allometrically plausible
  1.34-1.80. Rows below 1 cm DBH (a stand only just reaching breast height)
  are excluded, since in log space such a near-zero point dominates the fit.
- Yield table selection for allometry no longer uses the simulation-derived
  `preferred_h50` hint. That hint made table choice depend on how fast a tree
  grew, so a shaded (surround) tree selected a *different* table than the same
  species grown open -- giving one species several contradictory height-DBH
  relationships (Norway spruce predicted 3.9 cm at 5 m open vs 1.3 cm under
  surround). Shading changes how fast a tree reaches a height, not the
  diameter it carries there. Affected species: Norway spruce, Scots pine,
  silver fir, small-leaved linden.
- As a consequence of the two changes above, the selected yield table changes
  for Douglas fir, Norway spruce, small-leaved linden, silver birch, common
  ash and Scots pine. Assets exported before this change used the old values
  and should be regenerated.

## [0.3.1] - 2026-07-29

### Removed

- `.claude/`, `CLAUDE.md`, `AGENTS.md`, and `.github/copilot-instructions.md`
  from `main` — dev-workflow tooling, not project documentation; they now
  live on a `dev` branch instead.
- A stale tracked `.coverage` report and personal `.vscode/` editor config
  (which included an Unreal remote-python port and a Claude Code permission
  flag) — both untracked, kept locally via `.gitignore`.
- An orphaned `claude-code-skills` submodule gitlink with no matching
  `.gitmodules` entry.

## [0.3.0] - 2026-07-27

### Added

- Per-radius calibration: species overrides, calibration curve resets, and
  comparison plots are now keyed by `(species, radius)` instead of the base
  (r0) preset, so a species with multiple surround-radius groves (r0/r7/r15)
  no longer has all but the last-processed radius silently overwritten by
  the same calibration curve.
- Conifer/broadleaf twig density defaults, resolved from
  `tree_asset_lookup.csv`'s Competition Group column; an explicit
  `[export] twig_density` in TOML still overrides both uniformly.
- `growth_models.toml`'s `max_height` decoupled from `forest.toml`'s export
  `max_height`, so a quick-testing export height cap can no longer silently
  truncate step 3's calibration passes.
- Dataset overview now shows the actual surround radius (r00/r07/r15)
  instead of collapsing every non-zero radius into a single "Surround"
  bucket, which had been discarding r15 data.
- `config.paths.radius_label()`: single source of truth for the zero-padded
  `r{N}` label, replacing four separate inline implementations.

### Changed

- CI now builds its environment from `environment.yml` via setup-micromamba
  instead of a hand-written pip list, which had drifted and pulled in an
  untested numpy version; `environment.yml` gains `pytest` and `ruff`.
- PVE preset generation disabled by default at dataset export to reduce
  step-4 load (per-tree wind JSON export is unaffected).
- README's Zenodo DOI badge switched to a static shields.io badge — the
  dynamic badge endpoint was intermittently failing GitHub's image proxy.

### Fixed

- Chapman-Richards asymptote fits pinned at their own upper bound (5x
  observed max height) are now rejected and fall back to observed max
  height, instead of driving 7 of 11 species toward a fictitious ~100m
  export target.
- Calibration time is now bounded by a real height target (`max_height=20`)
  rather than defaulting to an unbounded ~1800s timeout per species.
- Removed a leftover quick-testing height cap (15m) that was silently
  truncating both calibration passes.
- Dataset export now derives the exported radius list from
  `config.surround_radii` instead of a hardcoded `--export-trees 1,2`, which
  had dropped the last configured radius from every dataset export.
- Dataset overview icon matching now uses the current `r{radius}` filename
  convention instead of a stale `surr`/`open` tag, restoring
  `dataset_overview.md`/`.csv` generation.
- `requires-python` corrected to `>=3.12` to match pylometree's actual
  dependency floor.
- Test suite and `growpy.utils.analysis` no longer require a Grove licence
  to import/run: Grove-dependent test modules are skipped, and the
  module-scope import was moved to only the two methods that need it.

## [0.2.0] - 2026-07-23

### Added

- `.editorconfig` for cross-editor consistency.
- `CONTRIBUTING.md` with contribution workflow.
- `CHANGELOG.md` (this file).
- `docs/reference/package-api.md`: Package API reference with Python examples.
- `docs/reference/testing.md`: Test suite documentation.

### Changed

- **Code quality refactor** (thermo-nuclear audit): decomposed 6 files that
  exceeded 1000 lines and extracted shared utilities to eliminate duplication.
  All 864 tests pass, behavior preserved exactly.
  - `unreal_scripts.py`: 1751 → 1000 lines. Extracted
    `unreal_vram_preamble.py`, `unreal_material_script.py`,
    `unreal_nanite_script.py`.
  - `pve_growth_defaults.py`: 827 → 84 lines. Hazel defaults now loaded from
    `hazel_growth_defaults.json` resource instead of a hardcoded dict.
  - `pve_grove_mapper.py`: 1457 → 1102 lines. Pure skeleton calculators
    extracted to `pve_skeleton_calculators.py`.
  - `tree_export.py`: 1631 → 1462 lines. Deleted 2 dead material functions.
  - `ue_exec.py`: VRAM/RAM monitoring delegated to shared `utils/vram.py`.
  - `unreal_scripts.py`: color helpers delegated to shared `utils/color.py`.
  - `analysis.py`: `find_max_height_in_branch` moved from nested closure to
    module level.
  - `forest_stages.py`: inline species slugification replaced with
    `filename_safe_species_slug` from `utils/naming.py`.
  - Introduced `GroveEntry` and `TreeSnapshot` NamedTuples to replace
    positional 4-tuples and 5-tuples throughout `core/forest.py`.
- `pyproject.toml`: `requires-python` from `>=3.9` to `>=3.12`.
- `environment.yml`: Python version from `3.11` to `3.12`.
- `README.md`: Configuration section updated to reference the user-editable
  `config/` directory and the packaged template layout.
- `src/growpy/README.md` → `docs/reference/package-api.md`: Package API reference.
- `src/growpy/tests/README.md` → `docs/reference/testing.md`: Test suite docs.
- `src/growpy/config/templates/README.md`: Rewritten as brief pointer to
  user-editable `config/` directory.

### Removed

- Dead code (118 lines): `_read_twig_mesh`, `_read_twig_material`,
  `_read_face_material_names` in `obj_export.py`; `_build_vertex_alpha_map`
  in `twig_geometry.py`. All defined but never called.
- `.coverage` test coverage artifact removed from version control and added
  to `.gitignore`.
- Stale redirect file `docs/growpy/cli-reference.md` removed; live docs are
  in `docs/cli-reference.md`.
- Empty `src/the_grove_23/groves/` directory removed.

## [0.1.0]

Initial release of the Grove API integration pipeline: procedural forest
generation for Unreal Engine 5.7 Nanite skeletal-mesh assemblies, multi-stage
dataset production, and yield-table calibrated growth models.
