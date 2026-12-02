"""ML-3's edit reader on small hand-made edits: every operation a part allows is listed, and the words pick one."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_tree import plate  # noqa: E402
from tree.edits import Adds, EditModel, candidates, edit_text, fields_of, same_op, shape_of, size_kind, with_fields  # noqa: E402

SLOT = {"kind": "slots", "face": "top", "count": 1, "length": 20, "width": 4, "spacing": 0, "along": "u"}


def edit(n: int, row: dict, instruction: str, op: dict) -> dict:
    return {"id": f"e{n}", "split": "train", "source": {"id": row["id"]}, "instruction": instruction, "op": op, "a": {"tree": row["tree"], "code": row["code"]}}


def made() -> list[dict]:
    out, n = [], 0
    for k in range(30):
        row = plate(k, 60 + k, 40 + k, 4, holes=2)
        w, hd = 60 + k, 4
        for instruction, op in (
            (f"Make it {w + 10} mm wide", {"kind": "size", "name": "width", "mode": "to", "from": w, "to": w + 10}),
            (f"make it {5 + k % 4} mm wider", {"kind": "size", "name": "width", "mode": "by", "from": w, "to": w + 5 + k % 4}),
            (f"Please make it {3 + k % 3} mm narrower", {"kind": "size", "name": "width", "mode": "by", "from": w, "to": w - 3 - k % 3}),
            (f"make the holes {5 + k % 2} mm", {"kind": "hole_d", "name": "hole_d", "mode": "to", "from": hd, "to": 5 + k % 2}),
            ("take out the holes", {"kind": "remove", "index": 0, "feature": row["tree"]["features"][0]}),
            (f"scale the whole part up by {10 + 5 * (k % 4)}%", {"kind": "scale", "factor": 1 + (10 + 5 * (k % 4)) / 100}),
            ("add another hole", {"kind": "count", "name": "hole_count", "mode": "to", "from": 2, "to": 3}),
            (f"add a slot {20 + k} mm long", {"kind": "add", "feature": {**SLOT, "length": 20 + k}}),
        ):
            out.append(edit(n, row, instruction, op))
            n += 1
    return out


def test_size_kinds_follow_the_generators_rule():
    assert [size_kind(n) for n in ("width", "hole_count", "bore_d", "base_hole_d", "hole_spacing", "hole_inset")] == ["size", "count", "hole_d", "hole_d", "move", "move"]


def test_a_feature_splits_into_its_shape_and_its_sizes():
    f = {"kind": "holes", "face": "top", "d": 4, "countersink": True, "place": {"pattern": "row", "count": 3, "inset": 8}}
    assert shape_of(f) == "holes:top:row:countersink" and fields_of(f) == {"d": 4, "place.count": 3, "place.inset": 8}
    new = with_fields(f, {"d": 5.5, "place.count": 4.0})
    assert new["d"] == 5.5 and new["place"] == {"pattern": "row", "count": 4, "inset": 8} and f["d"] == 4
    assert same_op({"kind": "add", "feature": f}, {"kind": "add", "feature": new}) and not same_op({"kind": "add", "feature": f}, {"kind": "add", "feature": SLOT})


def test_every_operation_an_instruction_could_mean_is_listed():
    row = plate(1, 80, 50, 4, holes=2)
    ops = [c.op for c in candidates("make it 5 mm wider and add another hole", row["tree"], row["code"], Adds(made()))]
    assert {"kind": "size", "name": "width", "mode": "by", "from": 80, "to": 85} in ops
    assert any(o["kind"] == "count" and o["name"] == "hole_count" and o["to"] == 3 for o in ops)
    assert {"kind": "remove", "index": 0, "feature": row["tree"]["features"][0]} in ops
    assert any(o["kind"] == "add" and o["feature"]["kind"] == "slots" for o in ops)


def test_the_reader_learns_what_the_words_ask_for():
    model = EditModel().fit(made())
    row = plate(99, 133, 71, 4, holes=2)

    def first(text):
        return model.best(text, row["tree"], row["code"])[0]

    assert first("Make it 150 mm wide") == {"kind": "size", "name": "width", "mode": "to", "from": 133, "to": 150}
    assert first("make it 7 mm wider")["to"] == 140 and first("make it 4 mm narrower")["to"] == 129
    assert first("make the holes 5 mm")["name"] == "hole_d" and first("take out the holes")["kind"] == "remove"
    assert first("scale the whole part up by 20%")["factor"] == 1.2 and first("add another hole")["to"] == 3
    add = first("add a slot 33 mm long")
    assert add["kind"] == "add" and add["feature"]["kind"] == "slots" and add["feature"]["length"] == 33 and add["feature"]["width"] == 4


def test_a_size_is_changed_in_the_code_and_nothing_else():
    code = plate(1, 80, 50, 4, holes=2)["code"]
    new = edit_text(code, {"kind": "size", "name": "width", "to": 90})
    assert new == code.replace("width = 80; // [20:1:200]", "width = 90; // [20:1:200]")
    # a range that does not reach the new value is widened to it; hidden values are never touched
    assert "width = 240; // [20:1:240]" in edit_text(code, {"kind": "size", "name": "width", "to": 240})
    scaled = edit_text(code, {"kind": "scale", "factor": 1.5})
    assert "width = 120;" in scaled and "hole_count = 2; // [2:1:6]" in scaled and "hidden = 3; // [1:1:5]" in scaled
    assert edit_text(code, {"kind": "size", "name": "nope", "to": 3}) is None


def test_a_part_it_does_not_know_is_edited_by_its_sizes_or_left_alone():
    model = EditModel().fit(made())
    code = plate(99, 133, 71, 4, holes=2)["code"]
    assert model.on_code("Make it 150 mm wide", code)["to"] == 150
    assert model.on_code("scale the whole part up by 20%", code)["factor"] == 1.2
    # taking a feature out, or putting one in, needs to know the part
    assert model.on_code("take out the holes", code) is None and model.on_code("add a slot 33 mm long", code) is None
