import json

import pytest

from gkod_bench import cli
from gkod_bench.data import SplitClosed
from gkod_bench.failures import band, error_kind, failure_table, table
from gkod_bench.run import raw_dir, write_json

MESH = {"shells": 1, "holes": 2}


def scores(*, compiles=True, checks=None, facts=(), iou=1.0, shells=1, holes=2, edit=None, error=None, extract_ok=True):
    s = {
        "compiles": compiles,
        "extract": {"ok": extract_ok, "problem": None if extract_ok else "no-code"},
        "compile": {"error": error},
        "reference": {"mesh": MESH},
    }
    if compiles:
        checks = checks or {"closed": True, "fits-bed": True, "flat-base": True, "overhang": True}
        s.update({"checks": checks, "checks_pass": all(checks.values()), "facts": list(facts), "iou": iou, "mesh": {"shells": shells, "holes": holes}})
    else:
        s.update({"checks": None, "checks_pass": False, "facts": [], "iou": 0.0})
    if edit is not None:
        s["edit"] = {"sizes_ok": edit}
    return s


def record(i, tier, family, s, task=None):
    return {"id": i, "status": "done", "tier": tier, "family": family, "task": task or ("edit" if tier == "edit" else "create"), "scores": s}


def save(results, row, records, files=None):
    for r in records:
        write_json(raw_dir(results, row, "dev") / f"{r['id']}.json", r)
    write_json(results / row / "dev" / "run.json", {"data": {"files": files or {"dev/create.jsonl": "abc"}}})


def test_error_kinds_and_bands():
    assert error_kind({"compile": {"error": 'Line 23: Unknown variable "hole_count"'}}) == "Unknown variable X"
    assert error_kind({"compile": {"error": "Line 9: Unknown module 'tab'"}}) == "Unknown module X"
    assert error_kind({"compile": {"error": "Unable to convert translate([2, nan, 3.5])"}}) == "Unable to convert translate([N, nan, N])"
    assert error_kind({"compile": {"error": None}, "extract": {"ok": False, "problem": "no-code"}}) == "no code (no-code)"
    assert band(1.0) == "0.99+" and band(0.97) == "0.95-0.99" and band(0.3) == "under 0.5"


def test_counts_each_miss_once_under_its_first_check_and_reads_the_ceiling(tmp_path):
    results = tmp_path / "results"
    fail_fact = {"key": "thickness", "status": "fail"}
    records = [
        record("a", "t1", "plate", scores()),  # right
        record("b", "t1", "plate", scores(iou=0.9)),  # only shape, the median guess reaches
        record("c", "t1", "plate", scores(iou=0.7)),  # only shape, the median guess misses
        record("d", "t2", "tray", scores(iou=0.9, facts=[fail_fact], checks={"closed": True, "fits-bed": True, "flat-base": True, "overhang": False})),
        record("e", "t3", "comb", scores(compiles=False, error='Line 3: Unknown variable "w"')),
        record("f", "edit", "hook", scores(edit=False)),  # only sizes
        record("g", "t1", "spacer", scores(iou=0.9)),  # only shape, not in the ceiling
    ]
    save(results, "row", records)
    write_json(results / "ceiling" / "dev.json", {
        "version": 1, "voxel_resolution": __import__("gkod_bench.voxel", fromlist=["RESOLUTION"]).RESOLUTION,
        "files": {"dev/create.jsonl": "abc"},
        "prompts": {"b": {"iou": 0.995}, "c": {"iou": 0.8}},
    })
    out = failure_table("row", results=results)
    o = out["overall"]
    assert (o["prompts"], o["right"], o["missed"]) == (7, 1, 6)
    assert o["first_miss"] == {"compiles": 1, "checks": 1, "shape": 3, "sizes": 1}
    assert sum(o["first_miss"].values()) == o["missed"]
    assert o["only_miss"] == {"compiles": 1, "shape": 3, "sizes": 1}
    assert o["only_shape_creates"] == {"answers": 3, "guess_reaches": 1, "guess_misses": 1, "not_in_ceiling": 1}
    assert o["compile_errors"] == {"Unknown variable X": 1}
    assert o["checks_failed"] == {"overhang": 1} and o["facts_failed"] == {"thickness": 1}
    assert o["iou_of_compiled_misses"] == {"0.99+": 1, "0.8-0.95": 3, "0.5-0.8": 1}
    assert out["tiers"]["t1"]["right"] == 1 and list(out["tiers"]) == ["t1", "t2", "t3", "edit"]
    assert out["create_families"]["plate"] == {"prompts": 3, "right": 1}
    assert out["ceiling"] == "used"
    assert json.loads((results / "failures" / "row" / "dev.json").read_text())["overall"]["right"] == 1
    text = table(out)
    assert "1 of 7 right" in text and "only shape 3 (median guess misses too 1, median guess reaches 1, no ceiling 1)" in text


def test_a_changed_create_file_leaves_the_ceiling_out(tmp_path):
    results = tmp_path / "results"
    save(results, "row", [record("b", "t1", "plate", scores(iou=0.9))], files={"dev/create.jsonl": "other"})
    write_json(results / "ceiling" / "dev.json", {"version": 1, "voxel_resolution": 0, "files": {"dev/create.jsonl": "abc"}, "prompts": {"b": {"iou": 1.0}}})
    out = failure_table("row", results=results)
    assert out["overall"]["only_shape_creates"]["not_in_ceiling"] == 1 and out["ceiling"].startswith("none")


def test_closed_test_split_and_a_missing_row(tmp_path):
    with pytest.raises(SplitClosed):
        failure_table("row", "test", results=tmp_path)
    with pytest.raises(FileNotFoundError):
        failure_table("nothing", results=tmp_path)
    assert cli.main(["failures", "row", "--split", "test", "--results", str(tmp_path)]) != 0
