# Tree Asset Dataset Specification

Defines the target tree-asset dataset for a VR forest simulation in Unreal Engine 5.
Assets are produced with GrowPy + The Grove 2.3 and exported as Nanite-ready USD with
skeletal animation support.

For how to produce it (config, species selection, intervals, run commands) see
[../guides/dataset-workflow.md](../guides/dataset-workflow.md). For production status
and previews see [dataset-overview.md](dataset-overview.md). The authoritative
species catalogue is `config/tree_asset_lookup.csv`.

**Purpose.** Systematically cover the most common tree species of southern Germany
(Bavaria, Baden-Württemberg) at multiple growth stages, under two competition levels
(Grove surround shells). Foliage density is *not* a dataset axis: since 2026-09-10 it is
calibrated on the Unreal side (PVE distributor), and the density variants in `[export]`
stay off.

**Target engine.** Unreal Engine 5.7+ (5.8 for the PVE route) with Nanite and the Procedural Vegetation
Editor (PVE).

## Species selection

Species are chosen from German National Forest Inventory (Bundeswaldinventur)
frequency data for southern Germany, prioritising area share, ecological importance,
and Grove preset availability. The dataset is **11 species (4 conifer + 7 broadleaf)**.
Membership is controlled by the `Dataset` column in `config/tree_asset_lookup.csv`.

### Conifers (4)

| Common name | Scientific name | Competition group | Max height (m) |
|---|---|---|---|
| Norway spruce | *Picea abies* | slow_conifer | 40 |
| Silver fir | *Abies alba* | slow_conifer | 40 |
| Scots pine | *Pinus sylvestris* | slow_conifer | 30 |
| Douglas fir | *Pseudotsuga menziesii* | fast_conifer | 45 |

### Broadleaf (7)

| Common name | Scientific name | Competition group | Max height (m) |
|---|---|---|---|
| European beech | *Fagus sylvatica* | slow_broadleaf | 40 |
| European oak | *Quercus robur* | slow_broadleaf | 40 |
| Common ash | *Fraxinus excelsior* | fast_broadleaf_wide | 30 |
| Sycamore maple | *Acer pseudoplatanus* | slow_broadleaf | 30 |
| Small-leaved linden | *Tilia cordata* | fast_broadleaf_wide | 30 |
| Silver birch | *Betula pendula* | fast_broadleaf | 25 |
| Wild cherry | *Prunus avium* | slow_broadleaf | 25 |

To add or remove a species, edit the `Dataset` / `Max Height` / `Competition Group`
columns in the lookup CSV — see [../reference/configuration.md](../reference/configuration.md).

## Asset hierarchy

Each asset is defined by three dimensions (a fourth, density, exists in the config and is off):

```
Species (11)
  └─ Stand radius (2)      r07, r10 (via [surround] radii — no open-grown r00, 2026-10-05)
       └─ Growth stage      every `height_interval` metres up to the species' `Max Height`
            └─ Density (1)     full only; `[export] density_variants` is empty
```

### Stand radius

Each species is simulated once per entry in `[surround] radii`
(`config/surround.toml`), all built from config by
`dataset_csv_planner.build_job_matrix()`. With `[surround] neighbours = 6`, the planner
plants six trees of the same species on a ring at that radius around the dataset tree. They
grow together under Grove's light competition and only the centre tree is exported.

| Radius | Layout |
|---|---|
| `r07` | neighbours at 7 m, the dense stand |
| `r10` | neighbours at 10 m, the middle stand |

With `neighbours = 0` the planner uses Grove's single-tree **Surround** shell instead, where
`density`, `height` and `grow` in `[surround]` apply. A `surround_radius` of 0 (open-grown)
is still accepted for ad-hoc CSVs.

### Growth stage and density

Stages are produced by `[forest] height_interval` (metres between stages) up to
`[forest] max_height` (or the species' `Max Height`). Density variants *can* be produced
in one simulation via `[export] density_variants` (`full`/`reduced`/`bare`, defined in
`quality.toml`) but the list is empty in production: crown density is calibrated in the
PVE distributor, not baked into assets.

## Asset count

The configured run is `11 species × 2 radii × the stages up to each species' Max Height × 1
density`. The produced trees are listed in the library manifest
`data/input/tree_catalog.toml` (148 summer trees on 2026-12-23, plus leaf-off variants). See
[dataset-overview.md](dataset-overview.md) for the production record.

## Naming convention

Per-species output lives under `data/output/forest/<species>/<radius>/`, one
subdirectory per surround radius, with filenames embedding radius, height
milestone, DBH and density variant:
`<Species>_r{RR}_h{HH}m_d{DD}cm_{density}_assembly.usda`. Runs without a radius
axis fall back to `<species>/tree_####/` and drop the `r{RR}` token. See
[../reference/naming-conventions.md](../reference/naming-conventions.md).
