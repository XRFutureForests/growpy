"""growpy-leafoff (XRFF-682): plan, steps, variants file, and the winter entries of the
manifest."""

import json
import tomllib

from growpy.tools import leafoff, tree_catalog


def _manifest(path, species="european_oak", n=5, static=True):
    lines = []
    for i in range(n):
        tid = f"r07_h{5 * (i + 1):02d}m"
        lines += [
            f"[trees.{species}.{tid}]",
            f'species = "{species}"',
            'variant = "summer"',
            f'mesh = "/Game/00_XRFF/30_Forest/TreeLibrary/Trees/{species}/SK_X_{tid}"',
        ]
        if static:
            lines.append(f'static_mesh = "/Game/00_XRFF/30_Forest/TreeLibrary/TreesStatic/{species}/SM_X_{tid}"')
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def test_name_rule_keeps_the_folder():
    assert (
        leafoff.leafoff_path("/Game/L/Trees/b/SK_B_r07_h20m")
        == "/Game/L/Trees/b/SK_B_r07_h20m_LeafOff"
    )


def test_oak_runs_in_pairs_and_every_batch_gets_a_step_plus_verify(tmp_path):
    m = _manifest(tmp_path / "m.toml", n=5)
    job_path, job = leafoff.write_job("european_oak", tmp_path / "oak", m)
    assert [len(b) for b in job["batches"]] == [2, 2, 1]
    assert job["batches"][0][0] == {
        "tree_id": "r07_h05m",
        "sk": "/Game/00_XRFF/30_Forest/TreeLibrary/Trees/european_oak/SK_X_r07_h05m",
        "sm": "/Game/00_XRFF/30_Forest/TreeLibrary/TreesStatic/european_oak/SM_X_r07_h05m",
    }
    steps = leafoff.session_steps(job_path, job)
    assert steps.count("--run") == 4
    stub = (tmp_path / "oak" / "steps" / "b1.py").read_text(encoding="utf-8")
    assert "leafoff_build.py" in stub and "'MODE': '1'" in stub
    assert json.loads(job_path.read_text())["stage"].startswith("/Game/Experiments/")


def test_other_species_run_in_threes_and_a_tree_without_twin_has_no_sm(tmp_path):
    m = _manifest(tmp_path / "m.toml", species="wild_cherry", n=4, static=False)
    _, job = leafoff.write_job("wild_cherry", tmp_path / "c", m)
    assert [len(b) for b in job["batches"]] == [3, 1]
    assert job["batches"][0][0]["sm"] is None


def test_only_verified_trees_reach_the_variants_file_and_other_species_stay(tmp_path):
    path = tmp_path / "v.toml"
    path.write_text(
        '[european_beech.r07_h05m]\nmesh = "/Game/B_LeafOff"\nbones = 369\n',
        encoding="utf-8",
    )
    results = {
        "r07_h05m": {
            "mesh": "/Game/O1_LeafOff",
            "static_mesh": "/Game/S1_LeafOff",
            "sk": {"ok": True, "bones": 6575},
            "sm": {"ok": True},
        },
        "r07_h10m": {
            "mesh": "/Game/O2_LeafOff",
            "sk": {"ok": True, "bones": 11945},
            "sm": {"ok": False},
        },
        "r07_h15m": {
            "mesh": "/Game/O3_LeafOff",
            "sk": {"ok": False, "problems": ["missing"]},
        },
    }
    leafoff.write_variants({"european_oak": results}, path)
    table = tomllib.loads(path.read_text(encoding="utf-8"))
    assert table["european_beech"]["r07_h05m"]["bones"] == 369
    assert table["european_oak"] == {
        "r07_h05m": {
            "mesh": "/Game/O1_LeafOff",
            "static_mesh": "/Game/S1_LeafOff",
            "bones": 6575,
        }
    }


def test_winter_entries_copy_summer_and_take_the_variant_status(tmp_path):
    variants = tmp_path / "v.toml"
    variants.write_text(
        '[european_oak.r07_h05m]\nmesh = "/Game/O_LeafOff"\nbones = 6575\n'
        '[european_oak.r09_h99m]\nmesh = "/Game/Gone_LeafOff"\n',
        encoding="utf-8",
    )
    trees = {
        "european_oak.r07_h05m": {
            "species": "european_oak",
            "tree_id": "r07_h05m",
            "variant": "summer",
            "mesh": "/Game/O",
            "static_mesh": "/Game/SO",
            "leaf_area_m2": 12.0,
            "leaf_area_target_m2": 11.0,
            "bones": 6575,
            "status": "accepted",
        },
        "european_oak.r07_h01m_leafoff": {
            "species": "european_oak",
            "variant": "winter",
            "mesh": "/Game/stale",
        },
    }
    tree_catalog.add_winter(trees, variants)
    assert sorted(trees) == ["european_oak.r07_h05m", "european_oak.r07_h05m_leafoff"]
    w = trees["european_oak.r07_h05m_leafoff"]
    assert (w["variant"], w["mesh"], w["summer"], w["leaf_area_m2"]) == (
        "winter",
        "/Game/O_LeafOff",
        "/Game/O",
        0.0,
    )
    assert (
        "static_mesh" not in w and "leaf_area_target_m2" not in w and "status" not in w
    )
    table = {
        "european_oak": {"status": "accepted", "origin": "legacy-r46"},
        "european_oak.winter": {"status": "candidate", "origin": "E201"},
    }
    tree_catalog.apply_status(trees, table)
    assert (
        trees["european_oak.r07_h05m"]["status"],
        trees["european_oak.r07_h05m"]["origin"],
    ) == ("accepted", "legacy-r46")
    assert (w["status"], w["origin"]) == ("candidate", "E201")


def test_only_ash_drops_its_rachis_strip(tmp_path):
    _, oak = leafoff.write_job(
        "european_oak", tmp_path / "o", _manifest(tmp_path / "o.toml")
    )
    m = _manifest(tmp_path / "a.toml", species="common_ash", n=2)
    _, ash = leafoff.write_job("common_ash", tmp_path / "a", m)
    assert oak["drop_uv"] == []
    ((u0, v0, u1, v1),) = ash["drop_uv"]
    assert 0 <= u0 < u1 <= 1 and 0 <= v0 < v1 <= 1


def test_one_batch_or_verify_only(tmp_path):
    job_path, job = leafoff.write_job(
        "european_oak", tmp_path / "o", _manifest(tmp_path / "o.toml", n=5)
    )
    one = leafoff.session_steps(job_path, job, only=1, verify=False)
    assert one.count("--run") == 1 and one[1].endswith("b1.py")
    verify = leafoff.session_steps(job_path, job, build=False)
    assert len(verify) == 3 and verify[1].endswith("verify.py")


def test_a_row_outside_the_library_is_not_planned(tmp_path):
    m = _manifest(tmp_path / "m.toml", species="sycamore_maple", n=2)
    text = m.read_text(encoding="utf-8").replace(
        "TreeLibrary/Trees/sycamore_maple/SK_X_r07_h10m",
        "Assets/Trees/Catalog/sycamore_maple/SK_X_r07_h10m",
    )
    m.write_text(text, encoding="utf-8")
    assert [t["tree_id"] for t in leafoff.library_trees("sycamore_maple", m)] == [
        "r07_h05m"
    ]


def test_rebuild_flag_reaches_the_job(tmp_path):
    m = tmp_path / "m.toml"
    m.write_text(
        '[trees.european_beech.r07_h10m]\nvariant = "summer"\n'
        'mesh = "/Game/00_XRFF/30_Forest/TreeLibrary/Trees/european_beech/SK_B_r07_h10m"\n',
        encoding="utf-8",
    )
    assert leafoff.write_job("european_beech", tmp_path / "a", m)[1]["rebuild"] is None
    assert leafoff.write_job("european_beech", tmp_path / "b", m, rebuild=1.5, batch_size=1)[1]["rebuild"] == 1.5


def test_a_build_only_batch_does_not_judge_the_last_results(tmp_path, monkeypatch):
    """--only builds one batch without verify; its exit code is the session's, and the
    results.json left by an earlier verify (here: one failed tree) is not re-judged."""
    from growpy.tools import ue_session

    m = _manifest(tmp_path / "m.toml", n=2)
    out = tmp_path / "out"
    (out / "european_oak").mkdir(parents=True)
    (out / "european_oak" / "results.json").write_text(
        json.dumps({"r07_h05m": {"mesh": "/Game/O_LeafOff", "sk": {"ok": False}}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(ue_session, "main", lambda argv: 0)
    written = []
    monkeypatch.setattr(leafoff, "write_variants", lambda r: written.append(r))
    args = ["european_oak", "--manifest", str(m), "--out", str(out)]
    assert leafoff.main([*args, "--only", "0"]) == 0
    assert written == []
    # a run that verifies judges the same file: the failed tree fails it
    assert leafoff.main(args) == 1
    assert written
