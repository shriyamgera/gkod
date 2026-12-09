"""GKod's own checks run from Python: a mushroom's cap sags, a cylinder does not, and a rotation is applied."""

import math

import numpy as np
import pytest

from .. import gkodcheck
from .. import meshops as mo
from .test_printprep import mushroom

pytestmark = pytest.mark.skipif(not gkodcheck.available(), reason="Node or checks/src is not available")


def test_mushroom_cap_sags_and_a_cylinder_does_not():
    cap, cylinder = gkodcheck.check(mushroom()), gkodcheck.check(mo.lathe([5, 5], [0, 20]))
    ring = 0.5 * 48 * math.sin(2 * math.pi / 48) * (20**2 - 5**2)
    assert not cap[0]["overhang_ok"] and cap[0]["sag_area_mm2"] == pytest.approx(ring, abs=1)
    assert cap[0]["bands"][0]["from_mm"] == 20 and cap[0]["closed"]
    assert cylinder[0]["ok"] and cylinder[0]["sag_area_mm2"] == 0


def test_rotations_are_applied():
    upside_down = np.diag([1.0, -1.0, -1.0])
    out = gkodcheck.check(mushroom(), [np.eye(3), upside_down])
    assert out[0]["sag_area_mm2"] > 1000
    assert out[1]["sag_area_mm2"] < out[0]["sag_area_mm2"]  # on its cap, only the stem's small end hangs
