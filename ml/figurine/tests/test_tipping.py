"""The tipping check: a figure leaning past its plinth gets the plinth moved under its centre of mass and widened;
a tall one that would tip at under 10 degrees gets a wider plinth too (or a warning at the cap); a figure that stands
is left exactly as it was; the numbers match a box worked out by hand."""

import json
import math

import pytest

from .. import meshops as mo
from .. import printprep as pp
from .. import tipping
from ..cli import main
from .test_printprep import leaning, snowman


def on_small_plinth(figure: mo.Mesh, height: float = 50.0) -> mo.Mesh:
    """The figure stood up and set on a plinth sized to its contact points only, as if its centre of mass were
    right above them (the print-ready layer's own plinth knows better)."""
    m = pp.stand_up(figure, height, mode="flat", up="z").mesh
    level = mo.safe_level(m, 0.3)
    part, loops = mo.cut(m, level, "above")
    part.vertices[:, 2] -= level
    return pp._on_plinth(part, loops, 3.0, 5.0, {}, com=None)


def test_check_on_a_box_worked_out_by_hand():
    box = mo.box((20, 30, 40), center=(0, 0, 20))
    found = tipping.check(box)
    assert found["stands"] and found["margin_mm"] == pytest.approx(10, abs=1e-6)
    assert found["footprint_width_mm"] == pytest.approx(20)
    # 3 mm, 10 % of 20 mm and 20 mm x tan(10 degrees): the last is most
    assert found["needed_mm"] == pytest.approx(20 * math.tan(math.radians(10)), abs=0.01)
    assert found["tipping_angle_deg"] == pytest.approx(math.degrees(math.atan2(10, 20)), abs=0.05)
    assert found["needed_angle_deg"] == 10.0
    wide = mo.box((60, 80, 10), center=(0, 0, 5))  # 10 % of 60 mm is more than 3 mm
    assert tipping.check(wide)["needed_mm"] == pytest.approx(6.0)


def test_a_stable_figure_is_left_alone():
    standing = pp.stand_up(snowman(), 64, mode="plinth", up="z").mesh
    out, report = tipping.steady(standing, 3.0)
    assert out is standing and not report["changed"] and report["stands"]
    assert report["margin_mm"] > report["needed_mm"] and report["tipping_angle_deg"] > 20


def test_a_figure_leaning_past_its_plinth_gets_a_bigger_shifted_plinth():
    tilted = on_small_plinth(leaning(mo.capsule(5, 40), 0.9))
    before = tipping.check(tilted)
    assert not before["stands"] and before["margin_mm"] < 0 and before["tipping_angle_deg"] < 0
    out, report = tipping.steady(tilted, 3.0)
    assert report["changed"] and report["stands"] and not report["at_cap"]
    assert report["margin_mm"] >= report["needed_mm"] and report["tipping_angle_deg"] > 5
    assert report["before"] == before
    old, new = report["old_plinth_mm"], report["plinth_mm"]
    assert new["length"] > old["length"] and report["moved_mm"] > 1
    assert mo.is_closed(out) and len(mo.split_pieces(out)) == 1
    assert tipping.check(out)["stands"]
    # the figure itself is not touched: the same height, the same part above the plinth (moved, not changed)
    assert out.extents[2] == pytest.approx(tilted.extents[2], abs=1e-9)
    above = lambda m: m.vertices[m.vertices[:, 2] > 3.0 + 1e-5]  # noqa: E731
    a, b = above(tilted), above(out)
    assert len(a) == len(b)
    shift = b.mean(0) - a.mean(0)
    assert shift[2] == pytest.approx(0, abs=1e-9)
    assert (b - shift) == pytest.approx(a, abs=1e-6)


def test_a_plinth_too_small_by_far_grows_only_up_to_the_cap():
    tilted = on_small_plinth(leaning(mo.capsule(5, 40), 0.9))
    out, report = tipping.steady(tilted, 3.0, bed=(45.0, 45.0, 250.0))  # a tiny bed: room for a 35 mm oval at most
    assert report["changed"] and report["plinth_mm"]["length"] <= 35.0 + 0.1
    assert mo.is_closed(out)
    assert report["at_cap"] == (not report["stands"])


def test_a_tall_figure_that_tips_under_10_degrees_gets_a_wider_plinth():
    # 3 mm round the contact and the centre of mass passes the margin rule, but a 90 mm capsule tips at 8 degrees
    tall = pp.stand_up(mo.capsule(5, 70), 90, mode="plinth", up="z", plinth_margin_mm=3.0).mesh
    before = tipping.check(tall)
    assert before["margin_mm"] >= 3.0 and before["tipping_angle_deg"] < 10 and not before["stands"]
    out, report = tipping.steady(tall, 3.0, margin_mm=3.0)
    assert report["changed"] and report["stands"] and not report["at_cap"]
    assert report["tipping_angle_deg"] >= 10 and report["margin_mm"] >= report["needed_mm"]
    assert report["plinth_mm"]["width"] > report["old_plinth_mm"]["width"]
    assert mo.is_closed(out) and out.extents[2] == pytest.approx(90, abs=1e-6)


def test_a_figure_the_cap_stops_short_of_10_degrees_is_flagged():
    # with 1 mm round the contact the plinth may only grow to 1.6 times its 8 mm (the capsule's shadow is smaller)
    tall = pp.stand_up(mo.capsule(5, 70), 90, mode="plinth", up="z", plinth_margin_mm=1.0).mesh
    out, report = tipping.steady(tall, 3.0, margin_mm=1.0)
    assert report["changed"] and report["at_cap"] and not report["stands"]
    assert report["before"]["tipping_angle_deg"] < report["tipping_angle_deg"] < 10
    assert report["plinth_mm"]["length"] <= 1.6 * report["old_plinth_mm"]["length"] + 0.1
    assert mo.is_closed(out)


def test_a_bottom_that_is_not_a_plinth_is_left_alone():
    capsule = pp.stand_up(leaning(mo.capsule(5, 40), 0.9), 50, mode="flat", up="z").mesh
    out, report = tipping.steady(capsule, 3.0)
    assert out is capsule and not report["stands"] and not report["changed"] and "note" in report


def test_prep_rebuilds_a_plinth_the_figure_would_tip_off(tmp_path, capsys):
    src = tmp_path / "lean.stl"
    mo.write_stl(leaning(mo.capsule(5, 40), 0.6), src)
    out = tmp_path / "lean-plinth.stl"
    # a plinth that only just reaches round the contact and the centre of mass: not enough to stand on
    assert main(["prep", str(src), "--height", "60", "--mode", "plinth", "--up", "z", "--plinth-margin", "0",
                 "--out", str(out)]) == 0
    report = json.loads(capsys.readouterr().out)
    tip = report["tipping"]
    assert tip["changed"] and tip["stands"] and tip["before"]["margin_mm"] < tip["before"]["needed_mm"]
    back = mo.weld(mo.read_triangles(out))
    assert mo.is_closed(back) and tipping.check(back)["stands"]
    assert back.extents[2] == pytest.approx(60, abs=1e-3)
    assert report["stability"]["stable"] and report["ok"]
