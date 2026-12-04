import hashlib
import json

import pytest

from gkod_bench.data import FROZEN, SplitClosed, check_open, fewshot, load_split, order_key
from gkod_bench.paths import SETS


def write_set(root, rows_by_file):
    """A tiny set folder with its own hash list."""
    lines = []
    for name, rows in rows_by_file.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(r) + "\n" for r in rows))
        lines.append(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {name}")
    hashes = root / "hashes.sha256"
    hashes.write_text("\n".join(lines) + "\n")
    return hashes


def part(id, split, tier, family="plate", features=1):
    return {"id": id, "split": split, "tier": tier, "family": family, "tree": {"features": [{}] * features}, "code": "cube(1);\n"}


def edit(id, split, kind="size", lines=10):
    return {"id": id, "split": split, "tier": "edit", "family": "plate", "op": {"kind": kind}, "a": {"code": "x;\n" * lines}}


def test_the_test_split_is_closed_without_final(tmp_path):
    with pytest.raises(SplitClosed, match="frozen until the final run"):
        check_open("test")
    check_open("test", final=True)
    check_open("dev")
    with pytest.raises(ValueError):
        check_open("train")
    # refused before any file is opened: the folder does not even exist
    with pytest.raises(SplitClosed):
        load_split("test", sets_dir=tmp_path / "nowhere", hashes=tmp_path / "none.sha256")
    assert "--final" in FROZEN


def test_load_split_reads_both_files_in_a_fixed_mixed_order(tmp_path):
    rows = {
        "dev/create.jsonl": [part(f"c{i}", "dev", f"t{1 + i % 3}") for i in range(9)],
        "dev/edit.jsonl": [edit(f"e{i}", "dev") for i in range(3)],
    }
    hashes = write_set(tmp_path, rows)
    items, files = load_split("dev", sets_dir=tmp_path, hashes=hashes)
    assert len(items) == 12 and set(files) == {"dev/create.jsonl", "dev/edit.jsonl"}
    assert [i.id for i in items] == sorted((i.id for i in items), key=order_key)
    assert {i.task for i in items} == {"create", "edit"}
    assert {i.tier for i in items} == {"t1", "t2", "t3", "edit"}


def test_a_changed_file_is_refused(tmp_path):
    rows = {"dev/create.jsonl": [part("c0", "dev", "t1")], "dev/edit.jsonl": [edit("e0", "dev")]}
    hashes = write_set(tmp_path, rows)
    (tmp_path / "dev" / "create.jsonl").write_text(json.dumps(part("c0", "dev", "t2")) + "\n")
    with pytest.raises(ValueError, match="not the frozen"):
        load_split("dev", sets_dir=tmp_path, hashes=hashes)


def test_a_row_from_another_split_is_refused(tmp_path):
    rows = {"dev/create.jsonl": [part("c0", "test", "t1")], "dev/edit.jsonl": [edit("e0", "dev")]}
    hashes = write_set(tmp_path, rows)
    with pytest.raises(ValueError, match="'test' split"):
        load_split("dev", sets_dir=tmp_path, hashes=hashes)


def test_fewshot_picks_by_rule_from_train(tmp_path):
    rows = {
        "train/create.jsonl": [
            part("s0", "train", "train", "spacer", features=0),
            part("s1", "train", "train", "spacer"),
            part("p0", "train", "train", "plate", features=2),
            part("p1", "train", "train", "plate"),
            part("b0", "train", "train", "bracket"),
        ],
        "train/edit.jsonl": [edit("e0", "train", "size", lines=60), edit("e1", "train", "size"), edit("e2", "train", "add"), edit("e3", "train", "remove")],
    }
    hashes = write_set(tmp_path, rows)
    picked, record = fewshot("create", sets_dir=tmp_path, hashes=hashes)
    assert [r["id"] for r in picked] == ["s1", "p1", "b0"] and record["ids"] == ["s1", "p1", "b0"]
    picked, record = fewshot("edit", sets_dir=tmp_path, hashes=hashes)
    assert record["ids"] == ["e1", "e2", "e3"] and record["file"] == "train/edit.jsonl"


needs_sets = pytest.mark.skipif(not (SETS / "dev" / "create.jsonl").exists(), reason="the frozen sets are not on this machine")


@needs_sets
def test_the_real_dev_split():
    items, files = load_split("dev")
    assert len(items) == 400
    tiers = {t: sum(i.tier == t for i in items) for t in ("t1", "t2", "t3", "edit")}
    assert tiers == {"t1": 100, "t2": 100, "t3": 100, "edit": 100}
    # the first 40 in the fixed order already reach every tier
    assert {i.tier for i in items[:40]} == {"t1", "t2", "t3", "edit"}


@needs_sets
def test_the_real_fewshot_examples_are_train_rows_and_not_hook_or_clip():
    for task in ("create", "edit"):
        picked, record = fewshot(task)
        assert len(picked) == 3 and all(r["split"] == "train" for r in picked)
        assert not {"hook", "clip"} & set(record["families"])


def test_the_real_world_set_is_closed_without_final_and_read_from_its_own_file(tmp_path, monkeypatch):
    from gkod_bench import data
    from gkod_bench.data import REAL_FROZEN

    with pytest.raises(SplitClosed, match="real-world set is scored only in the final run"):
        load_split("real", real_dir=tmp_path / "nowhere", real_hashes=tmp_path / "none.sha256")
    assert "--final" in REAL_FROZEN
    rows = [{"id": f"r1-{i:08d}", "split": "real", "task": "create", "tier": "real", "family": "real", "request": "Make a part: x.",
             "facts": [], "code": "cube(1);", "reference": {"stl_sha256": f"s{i}"}} for i in range(5)]
    (tmp_path / "real-1").mkdir()
    (tmp_path / "real-1" / "test.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    digest = hashlib.sha256((tmp_path / "real-1" / "test.jsonl").read_bytes()).hexdigest()
    (tmp_path / "real-1.sha256").write_text(f"{digest}  real-1/test.jsonl\n")
    monkeypatch.setattr(data, "REAL_SETS", tmp_path)
    monkeypatch.setattr(data, "REAL_HASHES", tmp_path / "real-1.sha256")
    items, files = load_split("real", final=True)
    assert files == {"real-1/test.jsonl": digest} and len(items) == 5
    assert {(i.task, i.tier) for i in items} == {("create", "real")}
    assert items[0].row["labels"] == {"stl_sha256": items[0].row["reference"]["stl_sha256"]}
    (tmp_path / "real-1" / "test.jsonl").write_text(json.dumps(rows[0]) + "\n")
    with pytest.raises(ValueError, match="frozen"):
        load_split("real", final=True)


def test_practice_requests_are_open_and_read_from_their_own_set(tmp_path, monkeypatch):
    from gkod_bench import data

    rows = [{"id": f"s106-{i:06d}", "split": "practice", "tier": "practice", "family": "plate", "request": "Make a plate.",
             "facts": [], "code": "cube(1);", "labels": {"stl_sha256": f"s{i}"}} for i in range(4)]
    (tmp_path / "practice").mkdir()
    (tmp_path / "practice" / "create.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    digest = hashlib.sha256((tmp_path / "practice" / "create.jsonl").read_bytes()).hexdigest()
    (tmp_path / "practice.sha256").write_text(f"{digest}  practice/create.jsonl\n")
    monkeypatch.setattr(data, "PRACTICE_SETS", tmp_path)
    monkeypatch.setattr(data, "PRACTICE_HASHES", tmp_path / "practice.sha256")
    items, files = load_split("practice")
    assert files == {"practice/create.jsonl": digest} and len(items) == 4
    assert {(i.task, i.tier) for i in items} == {("create", "practice")}
    bad = {**rows[0], "split": "train"}
    (tmp_path / "practice" / "create.jsonl").write_text(json.dumps(bad) + "\n")
    with pytest.raises(ValueError, match="frozen"):
        load_split("practice")
    digest = hashlib.sha256((tmp_path / "practice" / "create.jsonl").read_bytes()).hexdigest()
    (tmp_path / "practice.sha256").write_text(f"{digest}  practice/create.jsonl\n")
    with pytest.raises(ValueError, match="not a practice request"):
        load_split("practice")


def test_practice_edits_are_open_and_read_from_their_own_set(tmp_path, monkeypatch):
    from gkod_bench import data

    rows = [{"id": f"e110-{i:06d}", "split": "practice", "tier": "practice", "source_tier": "practice", "family": "plate", "instruction": "Make it wider.",
             "a": {"code": "cube(1);"}, "b": {"code": "cube(2);"}, "labels": {"stl_sha256": f"s{i}"}} for i in range(3)]
    (tmp_path / "practice").mkdir()
    (tmp_path / "practice" / "edit.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    digest = hashlib.sha256((tmp_path / "practice" / "edit.jsonl").read_bytes()).hexdigest()
    (tmp_path / "edits.sha256").write_text(f"{digest}  practice/edit.jsonl\n")
    monkeypatch.setattr(data, "EDIT_SETS", tmp_path)
    monkeypatch.setattr(data, "EDIT_HASHES", tmp_path / "edits.sha256")
    items, files = load_split("practice-edits")
    assert files == {"practice/edit.jsonl": digest} and {(i.task, i.tier) for i in items} == {("edit", "practice")}
    # each record names the file its prompt came from
    assert data.file_of("practice-edits", "edit") == "practice/edit.jsonl" and data.file_of("dev", "edit") == "dev/edit.jsonl"
    (tmp_path / "practice" / "edit.jsonl").write_text(json.dumps({**rows[0], "split": "train"}) + "\n")
    with pytest.raises(ValueError, match="frozen"):
        load_split("practice-edits")
