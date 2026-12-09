"""Decomposition on made-up solids: a dumbbell that no pose can print splits into two parts that print without
supports (a peg joint, or a filament pin for a thin stem); support columns, plate layout and the exploded view."""

import numpy as np
import pytest

from .. import decompose as dc
from .. import gkodcheck
from .. import meshops as mo
from .. import printprep as pp
from .test_printprep import mushroom


def dumbbell(stem: float = 7.5) -> mo.Mesh:
    """Two flat caps 40 mm across joined by a stem: whichever way it lies, a cap or the stem hangs."""
    return mo.lathe([20, 20, stem, stem, 20, 20, 0], [0, 8, 8, 40, 40, 48, 48.01])


def test_no_pose_prints_the_dumbbell():
    pose = dc.print_pose(dumbbell())
    assert pose is not None and pose[2] > 500


@pytest.mark.parametrize("stem, joint", [(7.5, "peg"), (3.5, "pin")])
def test_decompose_splits_the_dumbbell_into_parts_that_need_no_support(stem, joint):
    parts, joints = dc.decompose(dumbbell(stem), max_parts=3)
    assert len(parts) == 2 and joints[0]["type"] == joint
    prints = [dc.printed(p) for p in parts]
    assert all(mo.is_closed(m) and len(mo.split_pieces(m)) == 1 for m in prints + [p.mesh for p in parts])
    assert all(pp.steep_area(m) < 50 for m in prints)
    assert all(pp.stability(m)["stable"] for m in prints)
    if gkodcheck.available():
        assert all(r[0]["overhang_ok"] and r[0]["flat"] for r in (gkodcheck.check(m) for m in prints))


def test_peg_part_prints_with_its_peg_up():
    parts, _ = dc.decompose(dumbbell(), max_parts=2)
    with_peg = [p for p in parts if p.pegs]
    assert len(with_peg) == 1
    R = with_peg[0].pose[0]
    assert (R @ np.asarray(with_peg[0].pegs[0][1]))[2] > 0.7


def test_support_columns_stand_under_a_mushroom_cap():
    m = mushroom()
    normals, _ = m.face_normals()
    sagging = np.flatnonzero(normals[:, 2] < -0.9)
    sagging = sagging[m.triangles()[sagging, :, 2].min(1) > 1]  # the underside of the cap, not the base
    columns = dc.support_columns(m, sagging)
    assert len(columns) > 10 and all(mo.is_closed(c) for c in columns)
    tops = np.array([c.vertices[:, 2].max() for c in columns])
    assert np.allclose(tops, 20 - 0.3)
    axes = np.array([c.vertices[:, :2].mean(0) for c in columns])
    assert np.hypot(axes[:, 0], axes[:, 1]).min() > 5  # none goes through the stem
    if gkodcheck.available():  # the columns stay clear of the part, so the plate is still one clean set of solids
        assert gkodcheck.check(mo.concatenate([m] + columns))[0]["closed"]


def test_plate_layout_uses_as_many_beds_as_needed():
    boxes = [mo.box((80, 80, 10), center=(0, 0, 5)) for _ in range(6)]
    plates = dc.plate_layout(boxes)
    assert [len(p) for p in plates] == [4, 2]
    for plate in plates:
        assert pp.fits(mo.concatenate(plate))


def test_exploded_view_pushes_parts_apart():
    parts, _ = dc.decompose(dumbbell(), max_parts=2)
    view = dc.exploded(parts)
    assert view.extents[2] > dumbbell().extents[2] + 5
