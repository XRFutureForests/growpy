"""Library check: boundary allowlist, FName-numbered references, exit codes."""

from growpy.tools import library_check as lc

LIB = "/Game/00_XRFF/30_Forest/TreeLibrary"


def put(content, pkg, body=b""):
    f = content / (pkg.removeprefix("/Game/") + ".uasset")
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(b"\x00" + body + b"\x00")


def test_clean_library_passes(tmp_path):
    c = tmp_path / "Content"
    put(
        c,
        f"{LIB}/Trees/beech/SK_Beech",
        f"{LIB}/Materials/MI_Bark.MI_Bark\x00/Engine/EngineMaterials/X"
        "\x00/Game/00_XRFF/20_DigitalTwinDatabase/ST_Tree"
        "\x00/PVE/Wind/MPC_Wind".encode(),
    )
    put(
        c,
        f"{LIB}/Materials/MI_Bark",
        f"{LIB}/Materials/MA_Foliage_Trees_TrunkDBH".encode(),
    )
    put(c, f"{LIB}/Materials/MA_Foliage_Trees_TrunkDBH")
    put(c, f"{LIB}/DT_TreeLibrary", f"{LIB}/Trees/beech/SK_Beech".encode())
    assert lc.check(c, [LIB]) == ({}, 4)
    assert lc.main(["--project", str(tmp_path), "--root", LIB]) == 0


def test_experiment_pack_and_old_materials_fail(tmp_path, capsys):
    c = tmp_path / "Content"
    put(
        c,
        f"{LIB}/Trees/spruce/SK_Spruce",
        b"/Game/PVE_E150/Foliage/SM_A.SM_A\x00/Game/00_XRFF/30_Forest/Materials/"
        b"MA_Foliage_Trees_TrunkDBH\x00/Game/Megaplant_Library/Spruce/Branch_Spruce",
    )
    put(c, "/Game/PVE_E150/Foliage/SM_A")
    put(c, "/Game/00_XRFF/30_Forest/Materials/MA_Foliage_Trees_TrunkDBH")
    # FName-numbered: the file names Branch_Spruce, the packages are _10 and _11
    put(c, "/Game/Megaplant_Library/Spruce/Branch_Spruce_10")
    put(c, "/Game/Megaplant_Library/Spruce/Branch_Spruce_11")
    # a leading zero is not an FName number
    put(c, "/Game/Megaplant_Library/Spruce/Branch_Spruce_011")
    violations, scanned = lc.check(c, [LIB])
    assert scanned == 1
    assert violations == {
        f"{LIB}/Trees/spruce/SK_Spruce": [
            "/Game/00_XRFF/30_Forest/Materials/MA_Foliage_Trees_TrunkDBH",
            "/Game/Megaplant_Library/Spruce/Branch_Spruce_10",
            "/Game/Megaplant_Library/Spruce/Branch_Spruce_11",
            "/Game/PVE_E150/Foliage/SM_A",
        ]
    }
    assert lc.main(["--project", str(tmp_path / "P.uproject"), "--root", LIB]) == 1
    assert "1 of 1 packages reference 4 outside" in capsys.readouterr().out


def test_roots_are_separate_and_case_insensitive(tmp_path):
    c = tmp_path / "Content"
    legacy = "/Game/Generated/Trees"
    put(c, f"{legacy}/Catalog/SK_A", b"/Game/generated/TREES/Materials/MI_A")
    put(c, f"{LIB}/Trees/SK_B", f"{legacy}/Materials/MI_A".encode())
    put(c, f"{LIB}Old/X")  # a sibling folder with the root as name prefix is outside
    put(c, f"{LIB}/Trees/SK_C", f"{LIB}Old/X".encode())
    violations, _ = lc.check(c, [LIB, legacy])
    assert violations == {
        f"{LIB}/Trees/SK_B": [f"{legacy}/Materials/MI_A"],
        f"{LIB}/Trees/SK_C": [f"{LIB}Old/X"],
    }


def test_no_package_exits_2(tmp_path):
    assert lc.main(["--project", str(tmp_path), "--root", LIB]) == 2


def test_every_non_foliage_slot_must_descend_from_a_trunk_master(tmp_path, capsys):
    # tree library standard section 1: trunk AND branch bark are MIs of the TrunkDBH
    # master. E206 item 12: the spruce decorations (dead lower limbs) wore a child of a
    # plugin-master bark MI and floated off the narrowed stem; a right stem slot alone
    # must not pass.
    c = tmp_path / "Content"
    mats = f"{LIB}/Materials"
    put(c, f"{mats}/MA_Foliage_Trees_TrunkDBH")
    put(c, f"{mats}/Season/MA_XRFF_Foliage_Trees")
    put(c, f"{mats}/Bark/MI_Stem", f"{mats}/MA_Foliage_Trees_TrunkDBH.X".encode())
    put(
        c,
        f"{mats}/_shared/MI_Bark01",
        f"{mats}/Season/MA_XRFF_Foliage_Trees.X".encode(),
    )
    put(
        c,
        f"{mats}/_shared/MI_Decorations01",
        f"{mats}/_shared/MI_Bark01.MI_Bark01".encode(),
    )
    put(
        c,
        f"{mats}/_shared/MI_Foliage01",
        f"{mats}/Season/MA_XRFF_Foliage_Trees.X".encode(),
    )
    put(
        c,
        f"{LIB}/Twigs/_shared/MI_TwigBark",
        f"{mats}/Season/MA_XRFF_Foliage_Trees.X".encode(),
    )
    body = (
        "\x00".join(
            f"{mats}/{m}"
            for m in (
                "Bark/MI_Stem",
                "_shared/MI_Bark01",
                "_shared/MI_Decorations01",
                "_shared/MI_Foliage01",
            )
        )
        + f"\x00{LIB}/Twigs/_shared/MI_TwigBark"
    )
    put(c, f"{LIB}/Trees/spruce/SK_Spruce", body.encode())
    put(
        c,
        f"{LIB}/Trees/spruce/SK_Spruce_Skeleton",
        f"{mats}/_shared/MI_Bark01".encode(),
    )
    put(c, f"{LIB}/TreesStatic/spruce/SM_Spruce", f"{mats}/Bark/MI_Stem".encode())
    master = f"{mats}/Season/MA_XRFF_Foliage_Trees"
    assert lc.master_violations(c, [LIB]) == {
        f"{LIB}/Trees/spruce/SK_Spruce": [
            f"{mats}/_shared/MI_Bark01 > {master}",
            f"{mats}/_shared/MI_Decorations01 > {master}",
        ]
    }
    assert lc.main(["--project", str(tmp_path), "--root", LIB]) == 1
    assert (
        "1 tree meshes wear a non-foliage material off the trunk masters"
        in capsys.readouterr().out
    )


def test_a_missing_or_unclear_parent_fails(tmp_path):
    c = tmp_path / "Content"
    mats = f"{LIB}/Materials"
    put(c, f"{mats}/MI_Two", f"{mats}/MA_A\x00{mats}/MA_B".encode())
    put(c, f"{LIB}/Trees/x/SK_X", f"{mats}/MI_Two\x00{mats}/MI_Gone".encode())
    assert lc.master_violations(c, [LIB]) == {
        f"{LIB}/Trees/x/SK_X": [
            f"{mats}/MI_Gone > {mats}/MI_Gone (missing)",
            f"{mats}/MI_Two > {mats}/MI_Two (parent unclear)",
        ]
    }
