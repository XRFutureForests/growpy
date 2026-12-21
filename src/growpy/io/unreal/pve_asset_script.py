"""Import the Content Browser assets a PVE graph needs, from growpy.

A PVE graph cannot build a tree until three things exist in the project: the
**growth JSON** (emitted by the pipeline -- see
:func:`growpy.pipelines.forest_stages.export_growth_json_only`), the **twig
prototypes as UE static meshes** for the foliage palette, and a **bark material
instance** for the trunk. This module owns the second and third, which were
done by hand until XRFF-440, and the **foliage material** the palette's leaves
render with (2026-09-25).

WHY THIS HAS AN OWNER NOW
-------------------------

An unowned step rots quietly. ``MI_european_beech_bark`` was never a material at
all -- it was a USD import stub parented to ``/USDCore/Materials/
UsdPreviewSurface`` with both texture parameters ``None``. Every beech trunk
exported on the PVE route rendered untextured for weeks, with its textures
sitting in the adjacent folder the whole time, and nobody noticed until a tree
was looked at closely. The fir equivalent had been repaired by hand in an
earlier session; beech never was.

THREE TRAPS, ALL PAID FOR ALREADY
---------------------------------

* **Virtual-texture streaming must be ON before the material points at the
  texture.** ``MA_Foliage_Trees`` samples virtual textures. A non-VT texture on
  it renders as a shifting magenta/violet and logs ``expects texture``, so
  reparenting alone would have replaced an untextured beech trunk with a
  magenta one. The generated script sets VT and saves the texture in a pass
  that completes before any material is touched.

* **Clone a known-good instance; never factory-create, and never parent to the**
  project's schema-folder **copy of** ``MA_Foliage_Trees``. Both have produced
  broken materials before. :class:`PVEAssetPlan` rejects a master under
  ``SCHEMA_ROOT`` (``/Game/XRFF/Forest/Data``) outright, and the generated script duplicates a working
  sample instance rather than running the factory.

* **Verify by read-back.** The script re-loads every asset it wrote and asserts
  parent, both texture parameters and both VT flags, then fails loudly. A write
  that silently did not take is the failure mode this whole module exists to
  prevent.

* **PVE places a part with mesh +Z as the growth axis and +Y as the leaf
  face** (``FFoliageFacade::GetFoliageTransform`` is ``MakeFromYZ(Normal, Up)``),
  and growpy authors every twig with the shoot on **+X** and the face on Z --
  the frame its own PointInstancer route rotates. Handing the imported mesh to
  PVE unchanged put the twig's length on the sideways axis and its face on the
  growth axis, so no distributor setting could ever pose it (XRFF-438, measured
  2026-09-14). The generated script therefore re-authors each imported prototype
  into a ``SM_<name>_ZUP`` part (X->Z, Z->Y, Y->X, a proper rotation) and the
  palette a graph receives names the parts, never the imports. The shared
  ``*_twigs_combined_skeletal`` assets are untouched (XRFF-445). The guard
  refuses a source whose origin is not at the -X end, so a prototype authored in
  some other frame fails the import instead of being rotated into nonsense.

The script is idempotent: an existing correct material is left alone, an
existing wrong one is repaired **in place** (exported meshes reference it by
path, so a repair reaches every tree already exported without a re-export), and
a missing one is cloned.

THE LEAVES WERE NOBODY'S
------------------------

The twig prototypes import with the USD importer's ``UsdPreviewSurface``
materials, and those cannot see ``MPC_GlobalFoliageActor``: season, health and
the foliage actor's colour never reached a leaf, on the old ``/Game/PVE``
catalog as much as on the new one (found 2026-09-25). Each species now gets
``MI_<species>_foliage`` -- cloned from the plugin's own conifer or broadleaf
foliage sample, fed the two maps ``growpy-pack-pve-textures`` packs (Base Color
with opacity in alpha; Normal with the normal's X/Y in R/G and translucency in B,
imported as Masks, as the samples do) -- and every ``*_leaf*`` instance in its
palette is re-parented to it in place, so the trees already exported follow
without a re-export.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path

from growpy.config.ue_layout import (
    MATERIALS_DIR,
    SCHEMA_ROOT,
    TREES_ROOT,
    TWIGS_DIR,
)

logger = logging.getLogger(__name__)

__all__ = [
    "BARK_ZONE_BLEND",
    "DEFAULT_BARK_ZONE_MASTER",
    "DEFAULT_CLONE_SOURCES",
    "DEFAULT_MASTER_MATERIAL",
    "PalettePrototype",
    "PVEAssetPlan",
    "SpeciesAssetSpec",
    "build_species_asset_spec",
    "generate_pve_asset_script",
    "FOLIAGE_SAMPLES",
]

# Shipped by the Procedural Vegetation Editor plugin. The SCHEMA_ROOT copy
# of the same material is NOT interchangeable -- parenting to it has produced
# broken materials -- so PVEAssetPlan refuses it.
DEFAULT_MASTER_MATERIAL = (
    "/ProceduralVegetationEditor/SampleAssets/Materials/MasterMaterials"
    "/MA_Foliage_Trees"
)

# Known-good bark instances to duplicate when a species has none. Tried in
# order; the script asserts the one it picks is parented to the master before
# cloning it, so a wrong entry is skipped rather than propagated.
#
# These are the plugin's own StarterContent trees, verified present in a live
# UE 5.8 project on 2026-09-14. Earlier guesses at Tree_European_Beech_01 /
# Tree_Norway_Spruce_01 paths do not exist -- the samples live under
# StarterContent/, and the run failed loudly rather than silently
# factory-creating a broken material.
DEFAULT_CLONE_SOURCES = (
    "/ProceduralVegetationEditor/SampleAssets/StarterContent/DeciduousTree_01"
    "/Materials/MI_LeafTree_01_Bark",
    "/ProceduralVegetationEditor/SampleAssets/StarterContent/ConiferTree_01"
    "/Materials/MI_Conifer_Bark_01",
    "/ProceduralVegetationEditor/SampleAssets/StarterContent/DeciduousTree_01"
    "/Materials/MI_PVE_Tree_01_Bark",
    "/ProceduralVegetationEditor/SampleAssets/StarterContent/ConiferTree_01"
    "/Materials/MI_PVE_ConiferTree_01_Bark",
)

_FORBIDDEN_MASTER_PREFIX = SCHEMA_ROOT

# The two-bark trunk master the bark zone instances sit on (owner 2026-11-19):
# the plugin's MA_Foliage_Trees_TwoBarkBlend plus our trunk-DBH offset, built in
# the editor. The generated script refuses to run a zone without it.
DEFAULT_BARK_ZONE_MASTER = (  # under TreeLibrary since XRFF-705 (decision 2026-11-28)
    f"{TREES_ROOT}/{MATERIALS_DIR}/MA_Foliage_Trees_TwoBarkBlend_TrunkDBH"
)
# The tested two-bark blend values (barkzone round 2, owner verdict 2026-11-19).
BARK_ZONE_BLEND = {
    "Blend Strength": 2.0,
    "Additional Blend Strength": 1.3,
    "Additional Blend Ratio": 1.8,
}

# The plugin's own foliage instances, one per growth habit, cloned as the base of
# a species' foliage material. Read off the live project on 2026-09-25: both are
# parented to MA_Foliage_Trees with Seasons on; the conifer one also takes
# health into roughness, the broadleaf one tints the leaf backside.
FOLIAGE_SAMPLES = {
    "conifer": "/ProceduralVegetationEditor/SampleAssets/StarterContent/"
    "ConiferTree_01/Materials/MI_Conifer_Foliage_01",
    "broadleaf": "/ProceduralVegetationEditor/SampleAssets/StarterContent/"
    "DeciduousTree_01/Materials/MI_LeafTree_01_Foliage",
}

# Which prototype set a species' palette is built from. "twigs" = the per-object
# twig prototypes growpy-convert-twigs writes under data/assets/twigs/ (a spray
# or a leaf cluster each); "compound" = branch parts baked from a Grove tree of
# the species with its twigs welded on (data/assets/compound_parts/
# <species>_pve_palette.json), the MegaPlants unit -- XRFF-463.
PALETTE_SOURCES = ("twigs", "compound")


@dataclass(frozen=True)
class PalettePrototype:
    """One twig prototype: a ``*_static.usda`` in, one static mesh out.

    ``existing`` (E116, 2026-11-18) names a static mesh already in the project and
    already in PVE's part frame (+Z growth, e.g. a MegaPlants part): it is used in
    place -- no import, no re-frame -- and ``source`` then only locates its
    ``<name>_leaf_area_geom.json`` sidecar (a twig catalog entry folder).
    """

    name: str
    source: Path
    existing: str = ""
    # E207: the re-framed part is a uniformly scaled copy (compound parts at
    # natural size under a ladder base scale tuned for single sprays); its leaf
    # area scales as part_scale squared.
    part_scale: float = 1.0
    # A baked compound part (XRFF-463): its woody faces wear the TREE bark, so
    # the import's bark instances go onto the species' limb bark (XRFF-788).
    compound: bool = False

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("prototype name must not be empty")
        if self.compound and self.existing:
            raise ValueError(
                "a compound part is baked and imported, never used in place"
            )
        if not self.part_scale > 0.0 or (self.existing and self.part_scale != 1.0):
            raise ValueError(
                "part_scale must be > 0, and 1.0 for an existing mesh, got "
                f"{self.part_scale}"
            )
        if self.existing and not self.existing.startswith("/Game/"):
            raise ValueError(
                f"existing mesh must be a /Game/ path, got {self.existing!r}"
            )

    def mesh_path(self, foliage_folder: str) -> str:
        """Where the USD import lands this prototype's static mesh.

        A USD import writes ``<destination>/<name>/StaticMeshes/SM_<name>``;
        the nesting comes from the importer, not from us.
        """
        if self.existing:
            return self.existing
        return f"{foliage_folder}/{self.name}/StaticMeshes/SM_{self.name}"

    def part_path(self, foliage_folder: str) -> str:
        """The re-framed copy PVE actually instances (see the module docstring).

        Written by the generated script next to the import, under the same
        ``StaticMeshes`` folder, so a re-import replaces both together.
        """
        if self.existing:
            return self.existing
        if self.part_scale != 1.0:  # per mille: no dot in a package name
            scale = round(self.part_scale * 1000)
            return f"{self.mesh_path(foliage_folder)}_ZUP_s{scale}"
        return f"{self.mesh_path(foliage_folder)}_ZUP"


@dataclass(frozen=True)
class SpeciesAssetSpec:
    """Everything one species needs in the Content Browser."""

    species: str
    content_folder: str
    prototypes: tuple[PalettePrototype, ...]
    bark_color: Path
    bark_normal: Path
    materials_folder: str = ""
    # The packed leaf maps (growpy-pack-pve-textures). None leaves the palette's
    # leaves on their USD import materials, which the generated script reports.
    foliage_color: Path | None = None
    foliage_normal: Path | None = None
    foliage_params: Path | None = None
    habit: str = "broadleaf"
    # A MegaPlants bark instance whose textures and values the bark material
    # copies instead of the Grove pair (``bark_source_per_species``). Empty:
    # the Grove bark, imported from ``bark_color`` / ``bark_normal``.
    bark_source_material: str = ""
    # False: the source is a template only -- its values and switches, minus
    # the colour tint, onto the Grove pair above (``textures = "grove"``).
    bark_source_textures: bool = True
    # Tile pair (XRFF-679): the bark instance whose textures and values the
    # branch bark ``MI_<species>_bark_branch`` (generations 1+) copies. Empty:
    # no branch material; every generation reads the trunk bark.
    bark_branch_source_material: str = ""
    # Young bark (``young`` in the species' bark source): the instance that
    # ``MI_<species>_bark_young`` copies, read on generation 0 of thin trees.
    bark_young_source_material: str = ""
    # Bark zone (``upper`` in the species' bark source, owner 2026-11-19): the
    # instance whose textures the upper bark of MI_<species>_bark_zone_h<NN>
    # takes (the lower bark is ``bark_source_material``), the upper tile's U/V
    # tiling relative to the lower one, and (stage m, Blend Height) per class.
    bark_zone_source_material: str = ""
    bark_zone_upper_tiling: tuple[float, float] = (1.0, 1.0)
    bark_zone_heights: tuple[tuple[int, float], ...] = ()
    # Parent of this species' bark MIs (pve_calibration bark_master_material).
    # Empty: the plan's bark master.
    bark_master_material: str = ""

    def __post_init__(self) -> None:
        if self.bark_zone_heights and not (
            self.bark_zone_source_material and self.bark_source_material
        ):
            raise ValueError(
                f"species {self.species!r} has bark zone heights without an upper "
                "and a lower (trunk) bark source"
            )
        if not self.prototypes:
            raise ValueError(
                f"species {self.species!r} has no twig prototypes -- a foliage "
                f"palette cannot be empty"
            )
        names = [p.name for p in self.prototypes]
        dupes = {n for n in names if names.count(n) > 1}
        if dupes:
            raise ValueError(
                f"species {self.species!r} has duplicate prototypes {sorted(dupes)}"
            )
        # a "." in a package path makes every import and duplicate fail in the
        # editor (E207, a content root /Game/.../q0.9 cost an editor slot)
        if not self.content_folder.startswith("/") or "." in self.content_folder:
            raise ValueError(
                f"content_folder must be a UE package path, got "
                f"{self.content_folder!r}"
            )
        if not self.materials_folder:
            # Keeps a hand-built spec self-consistent: bark beside the palette,
            # as it sat before the type-sorted layout split the two apart.
            object.__setattr__(
                self, "materials_folder", f"{self.content_folder}/Bark"
            )
        if self.habit not in FOLIAGE_SAMPLES:
            raise ValueError(
                f"habit must be one of {sorted(FOLIAGE_SAMPLES)}, got {self.habit!r}"
            )
        if (self.foliage_color is None) != (self.foliage_normal is None):
            raise ValueError(
                f"{self.species!r}: the foliage Base Color and Normal come as a "
                f"pair -- one alone would leave the sample's own map in the other"
            )

    @property
    def foliage_folder(self) -> str:
        """Where the palette prototypes live.

        The species folder under ``Twigs/`` IS the palette -- assets are
        sorted by type, not by the pipeline that produced them, so there is no
        second ``/Twigs`` level inside it.
        """
        return self.content_folder

    @property
    def bark_folder(self) -> str:
        """Where the bark textures and the bark material instance live.

        Under ``Materials/<species>/`` -- a material is a material wherever it
        came from, and the palette folder holds meshes.
        """
        return self.materials_folder

    @property
    def bark_material(self) -> str:
        return f"{self.bark_folder}/MI_{self.species}_bark"

    @property
    def foliage_material(self) -> str:
        """The species' leaf material, the parent of every palette leaf instance."""
        return f"{self.materials_folder}/MI_{self.species}_foliage"

    @property
    def seasons(self) -> bool:
        """Whether the leaves follow the foliage actor's season (the master's
        ``Seasons`` switch): every leaf and needle material does (owner
        2026-11-26). Evergreen conifers react on a mild curve, see
        :func:`evergreen_season_colors`."""
        return True

    @property
    def palette_meshes(self) -> tuple[str, ...]:
        """Palette mesh paths, in prototype order -- the re-framed PARTS.

        This is the list a :class:`~growpy.io.unreal.pve_graph_builder.
        PVEGraphSpec` takes, so the graph and the import cannot disagree about
        where a prototype lives, nor about which of the two meshes per
        prototype is the one in PVE's frame.
        """
        return tuple(p.part_path(self.foliage_folder) for p in self.prototypes)


@dataclass(frozen=True)
class PVEAssetPlan:
    """One asset-import run: every species, plus the material sources."""

    species: tuple[SpeciesAssetSpec, ...]
    master_material: str = DEFAULT_MASTER_MATERIAL
    clone_sources: tuple[str, ...] = DEFAULT_CLONE_SOURCES
    # Parent of the bark instances when it is not master_material, e.g. a
    # project's copy of MA_Foliage_Trees with a trunk-DBH offset. Empty: the
    # bark follows master_material. Clone sources are still checked against
    # master_material, which they are parented to.
    bark_master_material: str = ""
    # Parent of the bark zone instances (MI_<species>_bark_zone_h<NN>): our
    # two-bark copy of the plugin's TwoBarkBlend with the trunk-DBH offset.
    bark_zone_master_material: str = DEFAULT_BARK_ZONE_MASTER
    # False (default): an existing bark MI on another parent is reported, not
    # reparented (2026-11-19: a release silently moved three species off the
    # catalog master). True: reparent it (--allow-bark-reparent).
    allow_bark_reparent: bool = False

    def __post_init__(self) -> None:
        if not self.species:
            raise ValueError("no species to import")
        for master in (
            self.master_material,
            self.bark_master_material,
            self.bark_zone_master_material,
            *(s.bark_master_material for s in self.species),
        ):
            if master.startswith(_FORBIDDEN_MASTER_PREFIX):
                raise ValueError(
                    f"refusing to parent bark materials to {master!r}: "
                    f"the {_FORBIDDEN_MASTER_PREFIX} copy of MA_Foliage_Trees has "
                    f"produced broken materials. Use the plugin's own copy "
                    f"({DEFAULT_MASTER_MATERIAL})"
                )
        if not self.clone_sources:
            raise ValueError(
                "no clone sources -- a species with no existing bark material "
                "needs a known-good instance to duplicate, and factory-creating "
                "one has produced broken materials"
            )
        folders = [s.content_folder for s in self.species]
        dupes = {f for f in folders if folders.count(f) > 1}
        if dupes:
            raise ValueError(
                f"two species share a content folder {sorted(dupes)} -- their "
                f"bark materials and palettes would collide"
            )


def camel_species(species: str) -> str:
    """``common_ash`` -> ``CommonAsh``, for ASSET names only.

    Folders stay in the pipeline's own lowercase spelling, because the material
    and texture batches key a species off the folder-name string and match it
    against the lowercase keys in ``config/tree_asset_lookup.csv``. Asset names
    are never looked up that way, so they keep the UE-idiomatic spelling.
    """
    return "".join(part.capitalize() for part in species.split("_") if part)


def _compound_prototypes(species: str) -> tuple[PalettePrototype, ...]:
    """The baked compound parts of ``species``, in manifest order.

    The manifest is what the bake wrote (name, file, welded twigs, leaf area);
    the part USDs sit beside it, authored in growpy's twig frame (base at the
    origin, axis +X) so the same re-frame applies to them.
    """
    from growpy.config.paths import get_assets_directory

    manifest = get_assets_directory() / "compound_parts" / f"{species}_pve_palette.json"
    if not manifest.is_file():
        raise FileNotFoundError(
            f"no compound palette for {species!r} at {manifest} -- bake one "
            f"(tools/harvest_compound_parts.py) before asking for palette = "
            f"'compound'"
        )
    data = json.loads(manifest.read_text(encoding="utf-8"))
    prototypes = []
    for entry in data.get("prototypes", []):
        if entry.get("existing"):
            # a part already in the project (e.g. a MegaPlants static, E116 / pine 1.2):
            # used in place; "entry" is its twig catalog entry (the leaf-area sidecar)
            from growpy.config.paths import get_project_root

            source = Path(entry["entry"])
            if not source.is_absolute():
                source = get_project_root() / source
            if not source.is_file():
                raise FileNotFoundError(
                    f"{species!r} part {entry.get('name')!r} named by "
                    f"{manifest.name}: twig catalog entry missing at {source}"
                )
            prototypes.append(
                PalettePrototype(
                    name=str(entry["name"]),
                    source=source,
                    existing=str(entry["existing"]),
                )
            )
            continue
        source = Path(entry["file"])
        if not source.is_absolute():
            source = manifest.parent / source.name
        if not source.is_file():
            raise FileNotFoundError(
                f"{species!r} compound part {entry.get('name')!r} named by "
                f"{manifest.name} is missing at {source}"
            )
        prototypes.append(
            PalettePrototype(name=str(entry["name"]), source=source, compound=True)
        )
    return tuple(prototypes)


def build_species_asset_spec(
    species: str,
    content_root: str = TREES_ROOT,
    folder_name: str | None = None,
    palette: str = "twigs",
    bark_source_material: str = "",
    bark_source_textures: bool = True,
    bark_branch_source_material: str = "",
    bark_young_source_material: str = "",
    bark_zone_source_material: str = "",
    bark_zone_upper_tiling: tuple[float, float] = (1.0, 1.0),
    bark_zone_heights: tuple[tuple[int, float], ...] = (),
    bark_master_material: str = "",
) -> SpeciesAssetSpec:
    """Resolve one species' palette and bark sources from disk.

    Prototype count is discovered, never hardcoded -- beech ships 5 and fir 8.
    Twig directory and bark texture both resolve through
    ``config/tree_asset_lookup.csv``, so a species whose twig is another
    species' (Norway spruce uses the fir's) resolves to the right files.
    ``palette`` picks the prototype set (see :data:`PALETTE_SOURCES`).

    Raises:
        FileNotFoundError: If the twig prototypes, either bark texture or the
            packed foliage maps are missing. Silence here would mean an empty
            palette, an untextured trunk or leaves no season reaches,
            discovered only by looking at a tree.
    """
    from growpy.config.paths import (
        get_bark_normal_texture_path,
        get_bark_texture_path,
        get_species_growth_habit,
        get_twig_files_by_type,
    )

    if palette not in PALETTE_SOURCES:
        raise ValueError(f"palette must be one of {PALETTE_SOURCES}, got {palette!r}")
    if palette == "compound":
        prototypes = _compound_prototypes(species)
    else:
        by_type = get_twig_files_by_type(species)
        prototypes = tuple(
            PalettePrototype(name=stem[: -len("_static")], source=paths[0])
            for stem, paths in sorted(by_type.items())
            if stem.endswith("_static") and paths
        )
    if not prototypes:
        raise FileNotFoundError(
            f"no *_static.usda twig prototypes found for {species!r} -- run "
            f"growpy-convert-twigs first"
        )

    color = get_bark_texture_path(species)
    normal = get_bark_normal_texture_path(species)
    missing = [
        label
        for label, path in (("bark", color), ("bark normal", normal))
        if path is None
    ]
    if missing:
        raise FileNotFoundError(
            f"{species!r} is missing its {' and '.join(missing)} texture; "
            f"MA_Foliage_Trees needs both, and a material with either unset "
            f"renders untextured"
        )
    # The packed _NAH map (growpy-pack-pve-textures --bark) when there is one:
    # same normal, plus the AO and height the master reads from B and A.
    from growpy.tools.pack_pve_textures import BARK_NAH_SUFFIX

    stem = normal.stem.removesuffix("_bark_normal")
    packed = normal.with_name(stem + BARK_NAH_SUFFIX)
    if packed.is_file():
        normal = packed

    foliage_color, foliage_normal, foliage_params = _foliage_textures(species)

    return SpeciesAssetSpec(
        species=species,
        content_folder=f"{content_root}/{TWIGS_DIR}/{folder_name or species}",
        prototypes=prototypes,
        bark_color=color,
        bark_normal=normal,
        materials_folder=f"{content_root}/{MATERIALS_DIR}/{folder_name or species}",
        foliage_color=foliage_color,
        foliage_normal=foliage_normal,
        foliage_params=foliage_params,
        habit=get_species_growth_habit(species) or "broadleaf",
        bark_source_material=bark_source_material,
        bark_source_textures=bark_source_textures,
        bark_branch_source_material=bark_branch_source_material,
        bark_young_source_material=bark_young_source_material,
        bark_zone_source_material=bark_zone_source_material,
        bark_zone_upper_tiling=bark_zone_upper_tiling,
        bark_zone_heights=bark_zone_heights,
        bark_master_material=bark_master_material,
    )


def _foliage_textures(species: str) -> tuple[Path, Path, Path | None]:
    """The packed leaf maps of the species' twig, and its colour parameters.

    ``growpy-pack-pve-textures`` writes them into the twig's own ``textures/``
    folder as ``<twig>_pve_basecolor.png``, ``_pve_normal.png`` and, where the
    twig has a leaf underside or an autumn map, ``_pve_params.json``.

    Raises:
        FileNotFoundError: If either map is missing. Without them the palette's
            leaves keep the USD import's material, which season and health
            cannot reach -- a failure nobody sees until the season changes.
    """
    from growpy.config.paths import get_twig_files_by_type

    files = [p for paths in get_twig_files_by_type(species).values() for p in paths]
    if not files:
        raise FileNotFoundError(f"no twig directory resolves for {species!r}")
    twig_dir = files[0].parent
    textures = twig_dir / "textures"
    color = textures / f"{twig_dir.name}_pve_basecolor.png"
    normal = textures / f"{twig_dir.name}_pve_normal.png"
    params = textures / f"{twig_dir.name}_pve_params.json"
    missing = [p.name for p in (color, normal) if not p.is_file()]
    if missing:
        raise FileNotFoundError(
            f"{species!r} has no packed foliage maps ({', '.join(missing)}) -- run "
            f"growpy-pack-pve-textures; without them its leaves keep the USD "
            f"import's material, which season and health cannot reach"
        )
    return color, normal, params if params.is_file() else None


def _plan_payload(plan: PVEAssetPlan) -> dict:
    return {
        "master_material": plan.master_material,
        "bark_master_material": plan.bark_master_material or plan.master_material,
        "bark_zone_master_material": plan.bark_zone_master_material,
        "allow_bark_reparent": plan.allow_bark_reparent,
        "bark_zone_blend": dict(BARK_ZONE_BLEND),
        "clone_sources": list(plan.clone_sources),
        "species": [
            {
                "species": s.species,
                "foliage_folder": s.foliage_folder,
                "bark_folder": s.bark_folder,
                "bark_material": s.bark_material,
                "content_folder": s.content_folder,
                "prototypes": [
                    {
                        "name": p.name,
                        "source": str(Path(p.source).resolve()).replace("\\", "/"),
                        "mesh": p.mesh_path(s.foliage_folder),
                        "part": p.part_path(s.foliage_folder),
                        "existing": bool(p.existing),
                        "compound": p.compound,
                        "scale": p.part_scale,
                    }
                    for p in s.prototypes
                ],
                "bark_color": {
                    "source": str(Path(s.bark_color).resolve()).replace("\\", "/"),
                    "name": Path(s.bark_color).stem,
                    "asset": f"{s.bark_folder}/{Path(s.bark_color).stem}",
                },
                "bark_normal": {
                    "source": str(Path(s.bark_normal).resolve()).replace("\\", "/"),
                    "name": Path(s.bark_normal).stem,
                    "asset": f"{s.bark_folder}/{Path(s.bark_normal).stem}",
                },
                "bark_source_material": s.bark_source_material,
                "bark_source_textures": s.bark_source_textures,
                "bark_branch_source_material": s.bark_branch_source_material,
                "bark_young_source_material": s.bark_young_source_material,
                "bark_zone_source_material": s.bark_zone_source_material,
                "bark_zone_upper_tiling": list(s.bark_zone_upper_tiling),
                "bark_zone_heights": [list(h) for h in s.bark_zone_heights],
                "bark_master_material": s.bark_master_material,
                "foliage": _foliage_payload(s),
            }
            for s in plan.species
        ],
    }


# Evergreen season curve (owner 2026-11-26: Seasons stay ON for conifers, with a
# slight winter darkening, a spring flush and no autumn brown). The master turns
# a leaf from its own colour to Season Color 1 and then Season Color 2 as the
# global Season Strength rises from 4.2 to 8 (winter); spring runs back down
# through Color 1 to the summer colour. Starting values, judged on the board:
# winter = the needle colour x 0.85, flush = the needle colour lifted 12 % of
# the way to white.
EVERGREEN_WINTER_DARKEN = 0.85
EVERGREEN_FLUSH_LIFT = 0.12


def evergreen_season_colors(color_map: Path) -> dict[str, list[float]]:
    """``Season Color 1`` (flush) and ``2`` (winter) from the needle map's mean colour.

    Empty when the map cannot be read; the material then keeps the master's
    default season colours, which turn needles brown.
    """
    from growpy.tools.pack_pve_textures import _mean_colour

    mean = _mean_colour(Path(color_map), habit="conifer")
    if mean is None:
        return {}
    return {
        "Season Color 1": [
            round(c + EVERGREEN_FLUSH_LIFT * (1.0 - c), 4) for c in mean
        ],
        "Season Color 2": [round(c * EVERGREEN_WINTER_DARKEN, 4) for c in mean],
    }


def _foliage_payload(s: SpeciesAssetSpec) -> dict | None:
    """The leaf material, its sample, its two maps and its colour parameters."""
    if s.foliage_color is None or s.foliage_normal is None:
        return None
    params = {}
    if s.foliage_params is not None and Path(s.foliage_params).is_file():
        params = json.loads(Path(s.foliage_params).read_text(encoding="utf-8"))
    evergreen = s.habit == "conifer" and "larch" not in s.species
    if evergreen and "Season Color 1" not in params:
        params.update(evergreen_season_colors(s.foliage_color))

    def texture(path: Path) -> dict:
        return {
            "source": str(Path(path).resolve()).replace("\\", "/"),
            "name": Path(path).stem,
            "asset": f"{s.materials_folder}/{Path(path).stem}",
        }

    return {
        "material": s.foliage_material,
        "sample": FOLIAGE_SAMPLES[s.habit],
        "seasons": s.seasons,
        "color": texture(s.foliage_color),
        "normal": texture(s.foliage_normal),
        "params": params,
    }


_SCRIPT_TEMPLATE = '''\
"""GrowPy PVE asset import -- auto-generated, do not edit.

Imports the twig palette and builds the bark and foliage materials for each
species, then verifies every write by reading it back. Run with:

    growpy-ue-exec <this file> --restart-ram-limit 0
"""

import unreal

PLAN = {plan}

eal = unreal.EditorAssetLibrary
mel = unreal.MaterialEditingLibrary
tools = unreal.AssetToolsHelpers.get_asset_tools()

USD_STUB = "UsdPreviewSurface"
failures = []


def _path_of(asset):
    return asset.get_path_name().split(".")[0] if asset is not None else None


def _import(source, folder, name):
    task = unreal.AssetImportTask()
    task.set_editor_property("filename", source)
    task.set_editor_property("destination_path", folder)
    task.set_editor_property("destination_name", name)
    task.set_editor_property("automated", True)
    task.set_editor_property("replace_existing", True)
    task.set_editor_property("save", True)
    tools.import_asset_tasks([task])
    return list(task.get_editor_property("imported_object_paths") or [])


def _bounds(mesh):
    box = mesh.get_bounds()
    o, e = box.origin, box.box_extent
    return (o.x - e.x, o.y - e.y, o.z - e.z, o.x + e.x, o.y + e.y, o.z + e.z)


# growpy authoring frame -> PVE part frame: X->Z, Z->Y, Y->X. A 120 degree turn
# about (1,1,1); a proper rotation, so no face is mirrored.
_REFRAME = unreal.Quat(-0.5, -0.5, -0.5, 0.5)


def reframe_prototype(mesh_path, part_path, scale=1.0):
    """Author the PVE part from the imported mesh, uniformly scaled by ``scale``.
    Returns a problem or None."""
    src = eal.load_asset(mesh_path)
    if src is None:
        return "cannot re-frame, import missing: %s" % mesh_path
    x0, y0, z0, x1, y1, z1 = _bounds(src)
    # growpy puts the attachment at the origin and the shoot along +X; a
    # broadleaf's spread may exceed its length, so only the origin is checked.
    # An apical rosette (ash: leaves spread around the bud, X extent no longer
    # than Y/Z) keeps its origin INSIDE the mesh in growpy's own frame, so only
    # a shoot-shaped mesh with its origin away from the -X end is refused.
    length = x1 - x0
    end_anchored = x0 > -0.35 * length
    rosette = length < 1.5 * max(y1 - y0, z1 - z0)
    if not end_anchored and not rosette:
        return ("refusing to re-frame %s: origin is not at the -X end "
                "(X %.2f..%.2f) -- not growpy's authoring frame" % (mesh_path, x0, x1))
    if not end_anchored:
        print("   rosette prototype (origin inside the mesh), re-framed as is: %s"
              % mesh_path)
    dyn = unreal.DynamicMesh()
    lod = unreal.GeometryScriptMeshReadLOD()
    lod.set_editor_property("lod_type", unreal.GeometryScriptLODType.SOURCE_MODEL)
    lod.set_editor_property("lod_index", 0)
    unreal.GeometryScript_AssetUtils.copy_mesh_from_static_mesh(
        src, dyn, unreal.GeometryScriptCopyMeshFromAssetOptions(), lod)
    unreal.GeometryScript_MeshTransforms.transform_mesh(
        dyn,
        unreal.Transform(
            unreal.Vector(0, 0, 0), _REFRAME.rotator(),
            unreal.Vector(scale, scale, scale)),
        True,
    )
    opts = unreal.GeometryScriptCreateNewStaticMeshAssetOptions()
    opts.set_editor_property("enable_recompute_normals", False)
    opts.set_editor_property("enable_recompute_tangents", False)
    opts.set_editor_property("enable_nanite", False)
    result = unreal.GeometryScript_NewAssetUtils.create_new_static_mesh_asset_from_mesh(
        dyn, part_path, opts, None)
    part = result[0] if isinstance(result, tuple) else result
    if part is None:
        return "re-frame produced no asset: %s" % part_path
    # The new asset carries no materials; take the import's slots verbatim.
    part.set_editor_property(
        "static_materials", list(src.get_editor_property("static_materials")))
    eal.save_asset(part_path, only_if_is_dirty=False)
    # Read back: the shoot must now run along +Z from the origin (a rosette
    # only has to keep its length).
    px0, py0, pz0, px1, py1, pz1 = _bounds(eal.load_asset(part_path))
    length_kept = abs((pz1 - pz0) - scale * length) < 0.01 * scale * length + 0.01
    anchored = pz0 > -0.35 * (pz1 - pz0) or not end_anchored
    if not (anchored and length_kept):
        return ("re-framed part has the wrong extents: %s Z %.2f..%.2f"
                % (part_path, pz0, pz1))
    return None


def import_palette(spec):
    """Import every *_static.usda prototype not already present, then author
    its PVE part. Returns the problems found."""
    problems = []
    for proto in spec["prototypes"]:
        if proto.get("existing"):  # used in place, already in PVE's frame
            if not eal.does_asset_exist(proto["part"]):
                problems.append("existing palette mesh missing: %s" % proto["part"])
            continue
        if eal.does_asset_exist(proto["mesh"]):
            print("   palette exists: %s" % proto["name"])
        else:
            print("   importing %s" % proto["name"])
            _import(proto["source"], spec["foliage_folder"], proto["name"])
            if not eal.does_asset_exist(proto["mesh"]):
                problems.append("palette mesh missing after import: %s" % proto["mesh"])
                continue
        if eal.does_asset_exist(proto["part"]):
            continue
        print("   re-framing %s -> %s"
              % (proto["name"], proto["part"].rsplit("/", 1)[-1]))
        problem = reframe_prototype(
            proto["mesh"], proto["part"], proto.get("scale", 1.0))
        if problem:
            problems.append(problem)
        elif not eal.does_asset_exist(proto["part"]):
            problems.append("palette part missing after re-frame: %s" % proto["part"])
    return problems


def import_bark_texture(entry, is_normal):
    """Import one bark texture and force virtual-texture streaming ON.

    MA_Foliage_Trees samples VIRTUAL textures. A non-VT texture on it renders
    as a shifting magenta/violet and logs "expects texture", so this must
    complete before any material points at the texture.
    """
    if not eal.does_asset_exist(entry["asset"]):
        print("   importing texture %s" % entry["name"])
        _import(entry["source"], entry["asset"].rsplit("/", 1)[0], entry["name"])

    tex = eal.load_asset(entry["asset"])
    if tex is None:
        return "texture missing after import: %s" % entry["asset"]

    if is_normal:
        # Masks, not normal-map compression: the trunk function reads ambient
        # occlusion from the Normal map's B (MegaPlants ships bark as _NAH),
        # and BC5 keeps only R/G -- B reads 0 and the bark gets no indirect light.
        tex.set_editor_property(
            "compression_settings", unreal.TextureCompressionSettings.TC_MASKS)
        tex.set_editor_property("srgb", False)
        # Grove bark normals are OpenGL (green up), like MegaPlants' sources,
        # which import flipped; unflipped, the relief was lit upside down.
        tex.set_editor_property("flip_green_channel", True)
    if not tex.get_editor_property("virtual_texture_streaming"):
        tex.set_editor_property("virtual_texture_streaming", True)
        print("   VT enabled: %s" % entry["name"])
    eal.save_asset(entry["asset"], only_if_is_dirty=False)

    if not eal.load_asset(entry["asset"]).get_editor_property(
            "virtual_texture_streaming"):
        return "virtual_texture_streaming did not stick: %s" % entry["asset"]
    return None


def resolve_clone_source(master):
    """A known-good instance to duplicate, verified parented to the master.

    Factory-creating a MaterialInstanceConstant has produced broken materials,
    so a species with no bark material clones one that works instead.
    """
    for path in PLAN["clone_sources"]:
        src = eal.load_asset(path)
        if src is None:
            continue
        parent = _path_of(src.get_editor_property("parent"))
        if parent == master:
            return path
        print("   clone candidate %s has parent %s, skipping" % (path, parent))
    return None


def copy_bark_source(mi, source_path, template=False):
    """Give ``mi`` the values and switches of a MegaPlants bark instance.

    Overrides are cleared first: the instance was cloned from a reference whose
    values belong to another bark. Only parameters ``mi``'s own master exposes
    are copied; switches are copied as the source's effective value. As a
    ``template`` (Grove textures stay) the colour tint is left out: vectors and
    the Tint BaseColor switch are tuned to MegaPlants' dark colour maps (mean
    0.13 on hornbeam against ~0.5 for a Grove bark).
    """
    source = eal.load_asset(source_path)
    if source is None:
        return "bark source material missing: %s" % source_path
    mel.clear_all_material_instance_parameters(mi)
    scalars = set(str(n) for n in mel.get_scalar_parameter_names(mi))
    vectors = set(str(n) for n in mel.get_vector_parameter_names(mi))
    for value in source.get_editor_property("scalar_parameter_values"):
        name = str(value.parameter_info.name)
        if name in scalars:
            mel.set_material_instance_scalar_parameter_value(
                mi, name, value.parameter_value)
    for value in source.get_editor_property("vector_parameter_values"):
        name = str(value.parameter_info.name)
        if name in vectors and not template:
            mel.set_material_instance_vector_parameter_value(
                mi, name, value.parameter_value)
    source_switches = mel.get_static_switch_parameter_names(source)
    for name in mel.get_static_switch_parameter_names(mi):
        if template and str(name) == "Tint BaseColor":
            continue
        if name in source_switches:
            on = mel.get_material_instance_static_switch_parameter_value(source, name)
            mel.set_material_instance_static_switch_parameter_value(mi, name, on)
    print("   bark values copied from %s" % source_path)
    return None


def build_bark_material(spec, master, bark_master):
    """Create, repair or leave alone one species' bark material.

    Repaired IN PLACE rather than replaced: exported meshes reference the
    material by path, so every tree already exported picks a fix up with no
    re-export. Clone sources are checked against ``master``; a new instance is
    parented to ``bark_master``. An EXISTING instance on another parent is left
    alone and reported (2026-11-19: releases silently moved three species off
    the catalog master) unless the plan allows the reparent explicitly.
    """
    mi_path = spec["bark_material"]
    color = spec["bark_color"]["asset"]
    normal = spec["bark_normal"]["asset"]

    cloned = False
    if not eal.does_asset_exist(mi_path):
        source = resolve_clone_source(master)
        if source is None:
            return ["no known-good bark instance to clone for %s" % spec["species"]]
        print("   cloning %s -> %s" % (source, mi_path))
        if eal.duplicate_asset(source, mi_path) is None:
            return ["duplicate_asset failed: %s -> %s" % (source, mi_path)]
        cloned = True

    mi = eal.load_asset(mi_path)
    master_asset = eal.load_asset(bark_master)
    if mi is None or master_asset is None:
        return ["material or master missing: %s / %s" % (mi_path, bark_master)]

    before = _path_of(mi.get_editor_property("parent"))
    if before != bark_master:
        if not cloned and not PLAN["allow_bark_reparent"]:
            return ["%s parent is %s, plan wants %s; reparent explicitly "
                    "(--allow-bark-reparent)" % (mi_path, before, bark_master)]
        print("   reparenting %s (was %s)" % (spec["species"], before))
        mi.set_editor_property("parent", master_asset)

    if spec["bark_source_material"]:
        problem = copy_bark_source(
            mi, spec["bark_source_material"],
            template=not spec["bark_source_textures"])
        if problem:
            return [problem]
    if spec["bark_source_material"] and spec["bark_source_textures"]:
        source = eal.load_asset(spec["bark_source_material"])
        color, normal = (
            _path_of(mel.get_material_instance_texture_parameter_value(source, p))
            for p in ("Base Color", "Normal"))
    mel.set_material_instance_texture_parameter_value(
        mi, "Base Color", eal.load_asset(color))
    mel.set_material_instance_texture_parameter_value(
        mi, "Normal", eal.load_asset(normal))
    mel.update_material_instance(mi)
    eal.save_asset(mi_path, only_if_is_dirty=False)

    # Read back. A write that silently did not take is the failure this whole
    # step exists to prevent.
    check = eal.load_asset(mi_path)
    problems = []
    parent = _path_of(check.get_editor_property("parent"))
    if parent != bark_master:
        problems.append("%s parent is %s, expected %s" % (mi_path, parent, bark_master))
    for param, want in (("Base Color", color), ("Normal", normal)):
        got = _path_of(
            mel.get_material_instance_texture_parameter_value(check, param))
        if got != want:
            problems.append("%s %s is %s, expected %s" % (mi_path, param, got, want))
    return problems


def build_zone_material(spec, stage, blend_height, zone_master):
    """Create or repair MI_<species>_bark_zone_h<NN>, the two-bark height blend
    on generation 0 (owner 2026-11-19): Lower* and the single Base Color/Normal
    from the trunk source, Upper* from the zone source, the tested blend values
    and this class's Blend Height. Cloned from the species' trunk bark (built
    and read back just before; never factory-created), overrides cleared and
    re-parented to the zone master; repaired in place, then read back."""
    mi_path = "%s_zone_h%02d" % (spec["bark_material"], stage)
    name = mi_path.rsplit("/", 1)[1]
    if not eal.does_asset_exist(mi_path):
        print("   cloning %s -> %s" % (spec["bark_material"], name))
        if eal.duplicate_asset(spec["bark_material"], mi_path) is None:
            return ["duplicate_asset failed: %s -> %s"
                    % (spec["bark_material"], mi_path)]
    mi = eal.load_asset(mi_path)
    if mi is None:
        return ["bark zone material missing after clone: %s" % mi_path]
    mel.clear_all_material_instance_parameters(mi)
    mi.set_editor_property("parent", eal.load_asset(zone_master))
    textures = []
    for prefix, source_path in (("Lower ", spec["bark_source_material"]),
                                ("Upper ", spec["bark_zone_source_material"])):
        source = eal.load_asset(source_path)
        if source is None:
            return ["bark zone source material missing: %s" % source_path]
        for param in ("Base Color", "Normal"):
            tex = mel.get_material_instance_texture_parameter_value(source, param)
            textures.append((prefix + param, tex))
            if prefix == "Lower ":
                textures.append((param, tex))
    for param, tex in textures:
        mel.set_material_instance_texture_parameter_value(mi, param, tex)
    upper_u, upper_v = spec["bark_zone_upper_tiling"]
    scalars = [("Lower Trunk U Tiling", 1.0), ("Lower Trunk V Tiling", 1.0),
               ("Upper Trunk U Tiling", upper_u), ("Upper Trunk V Tiling", upper_v),
               ("Blend Height", blend_height)]
    scalars += sorted(PLAN["bark_zone_blend"].items())
    for param, value in scalars:
        mel.set_material_instance_scalar_parameter_value(mi, param, float(value))
    mel.update_material_instance(mi)
    eal.save_asset(mi_path, only_if_is_dirty=False)

    check = eal.load_asset(mi_path)
    problems = []
    parent = _path_of(check.get_editor_property("parent"))
    if parent != zone_master:
        problems.append("%s parent is %s, expected %s" % (mi_path, parent, zone_master))
    for param, tex in textures:
        got = _path_of(mel.get_material_instance_texture_parameter_value(check, param))
        if tex is None or got != _path_of(tex):
            problems.append("%s %s is %s, expected %s"
                            % (mi_path, param, got, _path_of(tex)))
    for param, value in scalars:
        got = mel.get_material_instance_scalar_parameter_value(check, param)
        if abs(got - float(value)) > 1e-4:
            problems.append("%s %s is %s, expected %s" % (mi_path, param, got, value))
    if not problems:
        print("   bark zone %s: Blend Height %.3f" % (name, blend_height))
    return problems


def audit_for_usd_stubs(folder):
    """Flag any material instance still parented to the USD import stub.

    This is the specific failure that went unnoticed for weeks, so it gets an
    explicit sweep rather than relying on someone looking at a tree.
    """
    stubs = []
    if not eal.does_directory_exist(folder):
        return stubs
    for listed in eal.list_assets(folder, recursive=True, include_folder=False):
        path = str(listed).split(".")[0]
        asset = eal.load_asset(path)
        if not isinstance(asset, unreal.MaterialInstanceConstant):
            continue
        parent = _path_of(asset.get_editor_property("parent"))
        if parent and USD_STUB in parent:
            stubs.append("%s is still parented to %s" % (path, parent))
    return stubs


def import_foliage_texture(entry, is_normal):
    """Import one packed leaf map with the settings the plugin's own foliage
    samples use: Base Color sRGB, Normal (normal X/Y in R/G, translucency in B)
    as Masks with sRGB off -- normal-map compression keeps only R/G and would
    drop the translucency -- and both virtual-texture streamed.

    Always re-imported, so a re-pack on disk reaches the project.
    """
    print("   importing texture %s" % entry["name"])
    _import(entry["source"], entry["asset"].rsplit("/", 1)[0], entry["name"])
    tex = eal.load_asset(entry["asset"])
    if tex is None:
        return "texture missing after import: %s" % entry["asset"]
    tcs = unreal.TextureCompressionSettings
    tex.set_editor_property(
        "compression_settings", tcs.TC_MASKS if is_normal else tcs.TC_DEFAULT)
    tex.set_editor_property("srgb", not is_normal)
    if not is_normal:
        # Hold each mip's leaf coverage at the master's 0.333 opacity clip:
        # averaged alpha otherwise stays above it, and from ~8 m every leaf
        # card renders as an opaque square.
        tex.set_editor_property(
            "alpha_coverage_thresholds", unreal.Vector4(0.0, 0.0, 0.0, 0.3333))
        tex.set_editor_property("do_scale_mips_for_alpha_coverage", True)
    tex.set_editor_property("virtual_texture_streaming", True)
    eal.save_asset(entry["asset"], only_if_is_dirty=False)
    if not eal.load_asset(entry["asset"]).get_editor_property(
            "virtual_texture_streaming"):
        return "virtual_texture_streaming did not stick: %s" % entry["asset"]
    return None


def build_foliage_material(spec, master):
    """Create or repair the species' leaf material, cloned from the plugin's
    foliage sample for its habit so the season and health switches come as
    Epic set them."""
    fol = spec["foliage"]
    mi_path = fol["material"]
    if not eal.does_asset_exist(mi_path):
        sample = eal.load_asset(fol["sample"])
        if sample is None or _path_of(sample.get_editor_property("parent")) != master:
            return ["foliage sample %s is missing or not parented to %s"
                    % (fol["sample"], master)]
        print("   cloning %s -> %s" % (fol["sample"], mi_path))
        if eal.duplicate_asset(fol["sample"], mi_path) is None:
            return ["duplicate_asset failed: %s -> %s" % (fol["sample"], mi_path)]

    mi = eal.load_asset(mi_path)
    if _path_of(mi.get_editor_property("parent")) != master:
        mi.set_editor_property("parent", eal.load_asset(master))
    mel.set_material_instance_texture_parameter_value(
        mi, "Base Color", eal.load_asset(fol["color"]["asset"]))
    mel.set_material_instance_texture_parameter_value(
        mi, "Normal", eal.load_asset(fol["normal"]["asset"]))
    # Colours the master has no texture slot for (leaf underside, autumn),
    # measured off the twig's own maps by growpy-pack-pve-textures.
    for name, value in sorted(fol["params"].items()):
        if isinstance(value, (list, tuple)) and len(value) >= 3:
            rgba = (list(value) + [1.0])[:4]
            mel.set_material_instance_vector_parameter_value(
                mi, name, unreal.LinearColor(*rgba))
        elif isinstance(value, (int, float)):
            mel.set_material_instance_scalar_parameter_value(mi, name, float(value))
    mel.set_material_instance_static_switch_parameter_value(
        mi, "Seasons", fol["seasons"])
    mel.update_material_instance(mi)
    eal.save_asset(mi_path, only_if_is_dirty=False)

    check = eal.load_asset(mi_path)
    problems = []
    parent = _path_of(check.get_editor_property("parent"))
    if parent != master:
        problems.append("%s parent is %s, expected %s" % (mi_path, parent, master))
    for param, want in (("Base Color", fol["color"]["asset"]),
                        ("Normal", fol["normal"]["asset"])):
        got = _path_of(
            mel.get_material_instance_texture_parameter_value(check, param))
        if got != want:
            problems.append("%s %s is %s, expected %s" % (mi_path, param, got, want))
    seasons = bool(
        mel.get_material_instance_static_switch_parameter_value(check, "Seasons"))
    if seasons != fol["seasons"]:
        problems.append("%s has Seasons %s, expected %s: every leaf material "
                        "follows the foliage actor's season"
                        % (mi_path, "on" if seasons else "off",
                           "on" if fol["seasons"] else "off"))
    return problems


def repoint_leaf_materials(spec):
    """Re-parent every *_leaf* instance in the species' palette to its leaf
    material, IN PLACE.

    The USD import gives each prototype its own leaf instances, parented to
    UsdPreviewSurface, and the exported trees reference exactly those by path.
    Re-parenting them (overrides cleared, so they inherit everything) reaches
    every tree already exported without a re-export. A leaf is found by name:
    growpy's twig converter names the leaf material "leaf" and the shoot's
    "bark", and the shoot keeps its own atlas.
    """
    want = spec["foliage"]["material"]
    parent = eal.load_asset(want)
    problems = []
    seen = moved = 0
    imported = [p for p in spec["prototypes"] if not p.get("existing")]
    if not imported:  # every part used in place keeps its own materials untouched
        print("   leaves: palette used in place, materials untouched")
        return problems
    for proto in imported:
        folder = "%s/%s/Materials" % (spec["foliage_folder"], proto["name"])
        if not eal.does_directory_exist(folder):
            problems.append("palette materials folder missing: %s" % folder)
            continue
        for listed in eal.list_assets(folder, recursive=False, include_folder=False):
            path = str(listed).split(".")[0]
            if "_leaf" not in path.rsplit("/", 1)[1]:
                continue
            mi = eal.load_asset(path)
            if not isinstance(mi, unreal.MaterialInstanceConstant):
                continue
            seen += 1
            if _path_of(mi.get_editor_property("parent")) == want:
                continue
            mel.clear_all_material_instance_parameters(mi)
            mi.set_editor_property(
                "base_property_overrides",
                unreal.MaterialInstanceBasePropertyOverrides())
            mi.set_editor_property("parent", parent)
            mel.update_material_instance(mi)
            eal.save_asset(path, only_if_is_dirty=False)
            moved += 1
            if _path_of(eal.load_asset(path).get_editor_property("parent")) != want:
                problems.append("%s did not take its new parent %s" % (path, want))
    if seen == 0:
        problems.append("no *_leaf* material in the palette of %s" % spec["species"])
    print("   leaves: %d leaf material(s), %d re-parented to %s"
          % (seen, moved, want.rsplit("/", 1)[1]))
    return problems


def compound_bark_parent(spec):
    """The limb bark a compound part's wood wears: the branch tile where the
    species has one, else the species bark -- both on the trunk master."""
    if spec["bark_branch_source_material"]:
        return spec["bark_material"] + "_branch"
    return spec["bark_material"]


def repoint_compound_bark(spec):
    """Re-parent every *_bark* instance of the species' compound parts to the
    species' limb bark, IN PLACE (XRFF-788, owner 2026-12-15).

    The USD import parents them to UsdPreviewSurfaceTwoSided, off the trunk
    master; the exported trees reference them by path, so re-parenting here
    reaches every tree without a re-export. Overrides are cleared (texture and
    values come from the limb bark), two-sided is carried as an override, and
    TrunkNormalOffset 0 keeps the trunk-DBH offset in its window mode: only wood
    within 2.4 Rz of the stem axis can move, as the stem it touches does.
    Twig prototypes keep their bark: it samples the foliage atlas.
    """
    want = compound_bark_parent(spec)
    parent = eal.load_asset(want)
    if parent is None:
        return ["limb bark for the compound parts missing: %s" % want]
    problems = []
    seen = moved = 0
    for proto in spec["prototypes"]:
        if not proto["compound"]:
            continue
        folder = "%s/%s/Materials" % (spec["foliage_folder"], proto["name"])
        if not eal.does_directory_exist(folder):
            problems.append("compound part materials folder missing: %s" % folder)
            continue
        for listed in eal.list_assets(folder, recursive=False, include_folder=False):
            path = str(listed).split(".")[0]
            if "_bark" not in path.rsplit("/", 1)[1]:
                continue
            mi = eal.load_asset(path)
            if not isinstance(mi, unreal.MaterialInstanceConstant):
                continue
            seen += 1
            if _path_of(mi.get_editor_property("parent")) == want:
                continue
            mel.clear_all_material_instance_parameters(mi)
            overrides = unreal.MaterialInstanceBasePropertyOverrides()
            overrides.set_editor_property("override_two_sided", True)
            overrides.set_editor_property("two_sided", True)
            mi.set_editor_property("base_property_overrides", overrides)
            mi.set_editor_property("parent", parent)
            # the new parent's parameters are known to the instance only after an update
            mel.update_material_instance(mi)
            # Ask for the name: the scalar setter returns False on every call
            # (UE 5.8 MaterialEditingLibrary.cpp never sets its result).
            if "TrunkNormalOffset" not in set(
                    str(n) for n in mel.get_scalar_parameter_names(mi)):
                problems.append("%s: no TrunkNormalOffset on %s" % (path, want))
                continue
            mel.set_material_instance_scalar_parameter_value(
                mi, "TrunkNormalOffset", 0.0)
            mel.update_material_instance(mi)
            eal.save_asset(path, only_if_is_dirty=False)
            moved += 1
            if _path_of(eal.load_asset(path).get_editor_property("parent")) != want:
                problems.append("%s did not take its new parent %s" % (path, want))
    print("   compound wood: %d bark material(s), %d re-parented to %s"
          % (seen, moved, want.rsplit("/", 1)[1]))
    return problems


def trees_in_open_level():
    """Skinned-mesh components in the open level showing a tree of this content.

    Re-parenting a leaf material refreshes every tree that shows it; with a
    gallery level open that overflowed the GPU-scene scatter buffer and took
    the editor down while the new material instance was saved (2026-09-25).
    """
    roots = sorted(set(s["content_folder"].rsplit("/{twigs_dir}/", 1)[0] + "/"
                       for s in PLAN["species"]))
    actors = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    found = 0
    for actor in actors.get_all_level_actors():
        for comp in actor.get_components_by_class(unreal.SkinnedMeshComponent):
            asset = comp.get_skinned_asset()
            if asset is not None and asset.get_path_name().startswith(tuple(roots)):
                found += 1
    return found


print("=" * 64)
print("GrowPy PVE asset import: %d species" % len(PLAN["species"]))
print("=" * 64)

master = PLAN["master_material"]
bark_master = PLAN["bark_master_material"]
species_masters = [s["bark_master_material"] for s in PLAN["species"]]
for path in sorted(set([master, bark_master] + [m for m in species_masters if m])):
    if eal.load_asset(path) is None:
        raise RuntimeError("master material not found: %s" % path)
zone_master = PLAN["bark_zone_master_material"]
if any(s["bark_zone_heights"] for s in PLAN["species"]) and (
        eal.load_asset(zone_master) is None):
    raise RuntimeError(
        "bark zone master not found: %s -- build the two-bark trunk master "
        "(MA_Foliage_Trees_TwoBarkBlend + the trunk-DBH offset) in the editor "
        "first; the zone instances MI_<species>_bark_zone_h<NN> need it" % zone_master)
trees = trees_in_open_level()
if trees:
    raise RuntimeError(
        "the open level shows %d tree(s) from this content: open an empty level "
        "first, the material updates below refresh every one of them and have "
        "crashed the editor that way" % trees)

for spec in PLAN["species"]:
    print("")
    print("--- %s -> %s" % (spec["species"], spec["content_folder"]))

    failures.extend(import_palette(spec))

    # Textures first, materials second: VT must be on before the material
    # points at the texture. A MegaPlants bark brings its own (VT, flipped).
    for entry, is_normal in (
            (spec["bark_color"], False), (spec["bark_normal"], True)):
        if spec["bark_source_material"] and spec["bark_source_textures"]:
            break
        problem = import_bark_texture(entry, is_normal)
        if problem:
            failures.append(problem)

    # The species' own bark master (pve_calibration) unless it names none.
    spec_master = spec["bark_master_material"] or bark_master
    failures.extend(build_bark_material(spec, master, spec_master))
    # Tile pair (XRFF-679): generations 1+ read MI_<species>_bark_branch, built
    # by the same routine -- same master, values and textures from its source.
    if spec["bark_branch_source_material"]:
        branch = dict(spec)
        branch["bark_material"] = spec["bark_material"] + "_branch"
        branch["bark_source_material"] = spec["bark_branch_source_material"]
        branch["bark_source_textures"] = True
        failures.extend(build_bark_material(branch, master, spec_master))
    # Young bark: generation 0 of thin trees reads MI_<species>_bark_young.
    if spec.get("bark_young_source_material"):
        young = dict(spec)
        young["bark_material"] = spec["bark_material"] + "_young"
        young["bark_source_material"] = spec["bark_young_source_material"]
        young["bark_source_textures"] = True
        failures.extend(build_bark_material(young, master, spec_master))
    # Bark zone: generation 0 of the other trees reads MI_<species>_bark_zone_h<NN>.
    for stage, blend_height in spec["bark_zone_heights"]:
        failures.extend(build_zone_material(spec, stage, blend_height, zone_master))
    failures.extend(audit_for_usd_stubs(spec["bark_folder"]))
    # Compound wood after the limb bark it is parented to exists (XRFF-788).
    failures.extend(repoint_compound_bark(spec))

    # Leaves: the same order, maps before the material that samples them.
    if spec["foliage"]:
        for entry, is_normal in (
                (spec["foliage"]["color"], False), (spec["foliage"]["normal"], True)):
            problem = import_foliage_texture(entry, is_normal)
            if problem:
                failures.append(problem)
        problems = build_foliage_material(spec, master)
        failures.extend(problems)
        if not problems:
            failures.extend(repoint_leaf_materials(spec))
    else:
        failures.append("%s has no packed foliage maps in the plan: its leaves "
                        "keep the USD import material, which season and health "
                        "cannot reach" % spec["species"])

    print("   palette: %d prototype(s)" % len(spec["prototypes"]))

print("")
print("=" * 64)
if failures:
    for problem in failures:
        print("FAIL: %s" % problem)
    raise RuntimeError("%d PVE asset problem(s) -- see above" % len(failures))
print("OK: palette, bark and foliage materials verified for %d species"
      % len(PLAN["species"]))
'''


def generate_pve_asset_script(
    output_dir: Path,
    plan: PVEAssetPlan,
    script_name: str = "growpy_pve_assets.py",
) -> Path:
    """Write a UE Python script that imports ``plan``'s assets in the open editor.

    Args:
        output_dir: Directory to write the script into; created if absent.
        plan: What to import, and which material sources to build from.
        script_name: File name for the generated script.

    Returns:
        Path to the written script, ready for ``growpy-ue-exec``.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    script_path = output_dir / script_name
    script_path.write_text(
        _SCRIPT_TEMPLATE.format(plan=_plan_payload(plan), twigs_dir=TWIGS_DIR),
        encoding="utf-8",
    )
    logger.info(
        "Generated PVE asset script: %s (%d species, %d prototype(s))",
        script_path,
        len(plan.species),
        sum(len(s.prototypes) for s in plan.species),
    )
    return script_path
