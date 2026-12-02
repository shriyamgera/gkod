"""ML-1's parts: reading a request's numbers, a part's structure, the labels it learns from and the decoder. No
benchmark set is needed; the parts here are hand-made."""

import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tree import cli  # noqa: E402
from tree.model import NONE, TreeModel, align  # noqa: E402
from tree.parts import signature, sizes_of, structure_of, structures  # noqa: E402
from tree.requests import masked, numbers, tokens, words_around  # noqa: E402


def plate(n: int, w: int, d: int, t: float, holes: int = 0, words: str | None = None) -> dict:
    """A plate row, with two holes in a row when holes is 2."""
    feats = [{"kind": "holes", "face": "top", "d": 4, "countersink": False, "place": {"pattern": "row", "count": holes, "inset": 8}}] if holes else []
    code = f"// Plate\n\n// Width (mm)\nwidth = {w}; // [20:1:200]\ndepth = {d}; // [20:1:200]\nthickness = {t}; // [2:0.5:12]\n"
    facts = [{"key": "width", "value": w, "unit": "mm"}, {"key": "depth", "value": d, "unit": "mm"}, {"key": "thickness", "value": t, "unit": "mm"}]
    if holes:
        code += "hole_d = 4; // [2:0.5:10]\nhole_count = 2; // [2:1:6]\nhole_inset = 8; // [4:0.5:16]\n"
        facts += [{"key": "hole_count", "value": holes, "unit": "count"}, {"key": "hole_d", "value": 4, "unit": "mm"}]
    code += "\n/* [Hidden] */\n$fn = 48;\nhidden = 3; // [1:1:5]\n"
    request = words or f"A plate, {w} x {d} mm and {t} mm thick" + (f", with {'two' if holes == 2 else holes} holes of 4 mm" if holes else "")
    return {"id": f"p{n:04d}", "split": "train", "family": "plate", "title": "Plate",
            "tree": {"family": "plate", "body": {"kind": "plate", "width": w, "depth": d, "thickness": t, "corner": "sharp", "cornerSize": 0}, "features": feats},
            "request": request, "facts": facts, "code": code}


def disc(n: int, d: int, t: float) -> dict:
    return {"id": f"d{n:04d}", "split": "train", "family": "coaster", "title": "Coaster",
            "tree": {"family": "coaster", "body": {"kind": "disc", "diameter": d, "thickness": t}, "features": []},
            "request": f"Make a round coaster {d} mm across and {t} mm thick", "facts": [{"key": "diameter", "value": d, "unit": "mm"}, {"key": "thickness", "value": t, "unit": "mm"}],
            "code": f"// Coaster\n\ndiameter = {d}; // [50:1:150]\nthickness = {t}; // [2:0.5:8]\n\n/* [Hidden] */\n"}


def test_numbers_keep_their_place_unit_and_words():
    toks = tokens("An 80 x 50 by 4mm plate with two holes of 4.5 mm, 1.2cm apart")
    ns = numbers(toks)
    assert [n.value for n in ns] == [80, 50, 4, 2, 4.5, 12]
    assert [(n.group_pos, n.group_len) for n in ns][:3] == [(0, 3), (1, 3), (2, 3)]
    assert ns[3].word and not ns[0].word and ns[5].unit == "cm"
    assert words_around(toks, ns[3].at)["w+1"] == "holes"
    assert masked("80 mm wide") == "<n> mm wide"


def test_a_structure_ignores_sizes_and_names_every_feature():
    a, b = plate(1, 80, 50, 4, holes=2), plate(2, 120, 90, 6, holes=2)
    assert signature(a["tree"]) == signature(b["tree"]) == "plate|plate/sharp|holes:top:row"
    assert signature(plate(3, 80, 50, 4)["tree"]) == "plate|plate/sharp|-"
    assert sizes_of(a["code"]) == {"width": 80, "depth": 50, "thickness": 4, "hole_d": 4, "hole_count": 2, "hole_inset": 8}


def test_each_number_is_labelled_with_the_fact_it_states():
    row = plate(1, 80, 50, 4, holes=2, words="A plate, 80 x 50 mm and 4 mm thick, with two holes of 4 mm for the 3 M4 screws")
    labels = align(row, tokens(row["request"]))
    # 80, 50, 4 (thick), two, 4 (holes), 3, 4 (in M4): the last two state no size of the part
    assert labels == ["width", "depth", "thickness", "hole_count", "hole_d", NONE, NONE]


def test_parts_with_other_size_names_are_other_structures():
    a, b = plate(1, 80, 50, 4), plate(2, 80, 50, 4)
    b["code"] = b["code"].replace("thickness", "height")
    assert signature(a["tree"]) == signature(b["tree"]) and structure_of(a) != structure_of(b)


def test_structures_take_the_lower_middle_of_every_size():
    rows = [plate(n, w, 50, 4) for n, w in enumerate((60, 70, 90, 100))]
    s = structures(rows)[structure_of(rows[0])]
    assert s.medians == {"width": 70, "depth": 50, "thickness": 4} and s.count == 4


def test_sizes_left_out_can_come_from_the_most_similar_parts():
    # in these parts the thickness follows the width: 2 mm at 60, 4 mm at 120, 6 mm at 180
    rows = [plate(n, w, 50, 2 + 2 * (w - 60) / 60) for n, w in enumerate([60, 61, 62, 63, 64, 120, 121, 122, 123, 124, 180, 181, 182, 183, 184])]
    s = structures(rows)[structure_of(rows[0])]
    assert s.medians["thickness"] == pytest.approx(4.07, abs=0.2)
    assert s.nearest({"width": 182, "depth": 50}, k=5)["thickness"] == pytest.approx(6, abs=0.1)
    assert s.nearest({})["thickness"] == s.medians["thickness"]
    like = s.like({"width": 121, "depth": 50}, 3)
    assert len(like) == 3 and all(x["width"] == 121 for x in like) and {x["thickness"] for x in like} <= {2 + 2 * (w - 60) / 60 for w in (120, 121, 122)}
    model = TreeModel(structures(rows), fill="nearest").fit(rows + [disc(n, 60 + n, 3) for n in range(10)])
    with pytest.raises(ValueError, match="fill"):
        TreeModel({}, fill="best")
    assert model.fill == "nearest"


def test_the_model_learns_structures_and_puts_numbers_in_the_right_sizes():
    rows = [plate(n, 60 + 3 * n, 30 + 2 * n, 2 + (n % 6) * 0.5, holes=2 if n % 2 else 0) for n in range(40)] + [disc(n, 60 + n, 2 + (n % 5) * 0.5) for n in range(20)]
    model = TreeModel(structures(rows)).fit(rows)
    g = model.guess("A plate, 133 x 71 mm and 3.5 mm thick")
    assert g.signature == structure_of(rows[0])
    assert {k: g.values[k] for k in ("width", "depth", "thickness")} == {"width": 133, "depth": 71, "thickness": 3.5}
    g = model.guess("A plate, 133 x 71 mm and 3.5 mm thick, with two holes of 4 mm")
    assert g.signature == structure_of(rows[1]) and g.values["hole_d"] == 4 and g.values["hole_inset"] == 8
    g = model.guess("Make a round coaster 88 mm across and 3 mm thick")
    assert g.signature == structure_of(rows[40]) and g.values == {"diameter": 88, "thickness": 3}
    assert math.isfinite(g.score) and 0 < g.structure_p <= 1


def test_dev_answers_need_a_logged_look_and_the_test_split_stays_closed(tmp_path):
    with pytest.raises(SystemExit, match="PICK_RULE"):
        cli.main(["answers", "--split", "dev", "--out", str(tmp_path / "a.jsonl")])
    from gkod_bench.data import SplitClosed

    with pytest.raises(SplitClosed):
        cli.main(["answers", "--split", "test", "--out", str(tmp_path / "a.jsonl")])
