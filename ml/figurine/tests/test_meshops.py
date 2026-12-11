"""The mesh basics on small made-up solids: closed solids stay closed through a cut and a cap, and files round-trip."""

import zipfile

import numpy as np

from .. import meshops as mo


def capped(mesh, z, keep):
    part, loops = mo.cut(mesh, mo.safe_level(mesh, z), keep)
    cap = mo.flat_faces(part.vertices, [l[::-1] for l in loops], up=keep == "below")
    return mo.Mesh(part.vertices, np.concatenate([part.faces, cap]))


def test_solids_are_closed():
    for m in (mo.box((10, 20, 30)), mo.capsule(5, 20), mo.sphere(8), mo.lathe([5, 5, 3, 6, 0], [0, 10, 15, 20, 25])):
        assert mo.is_closed(m)


def test_cut_and_cap_keeps_both_halves_closed():
    m = mo.capsule(5, 20)
    top, bottom = capped(m, 12.0, "above"), capped(m, 12.0, "below")
    assert mo.is_closed(top) and mo.is_closed(bottom)
    assert abs(top.volume + bottom.volume - m.volume) < 1e-6 * m.volume
    assert abs(top.vertices[:, 2].min() - 12.0) < 1e-2


def gently_sloping_base(rings: int = 2001, rim_mm: float = 0.6) -> mo.Mesh:
    """A 95 mm figure whose base is a very shallow cone: a ring of corners every 0.0003 mm of height for its lowest
    0.6 mm, as on a generated figure whose flat base slopes gently (the first real Hunyuan3D-2 sled, 10 Dec)."""
    radii = list(np.linspace(0, 30, rings)) + [30, 0]
    heights = list(np.linspace(0, rim_mm, rings)) + [95, 95]
    return mo.lathe(radii, heights)


def test_a_cut_through_thick_corners_still_finds_a_clean_level(tmp_path):
    m = gently_sloping_base()
    level = mo.safe_level(m, 0.3)
    # no corner exactly on it or close enough to weld into a cut point, and still next to the level asked for
    assert np.abs(m.vertices[:, 2] - level).min() >= 5e-5 and abs(level - 0.3) < 0.01
    top, bottom = capped(m, 0.3, "above"), capped(m, 0.3, "below")
    assert mo.is_closed(top) and mo.is_closed(bottom)
    assert abs(top.volume + bottom.volume - m.volume) < 1e-6 * m.volume
    # and it stays closed through an STL, as the figurine engine reads it back
    mo.write_stl(top, tmp_path / "top.stl")
    assert mo.is_closed(mo.weld(mo.read_triangles(tmp_path / "top.stl")))


def test_fill_region_with_a_hole():
    xy = np.array([[0, 0], [10, 0], [10, 10], [0, 10], [3, 3], [3, 7], [7, 7], [7, 3]], float)
    tris = mo.fill_region(xy, [np.array([0, 1, 2, 3]), np.array([4, 5, 6, 7])])
    areas = [mo.signed_area(xy[t]) for t in tris]
    assert min(areas) >= 0 and abs(sum(areas) - 84) < 1e-9


def test_section_area_of_a_sphere():
    m = mo.sphere(10, segments=96, rings=48)
    assert abs(mo.section_area(m, 0.3) - np.pi * (100 - 0.09)) < 0.01 * np.pi * 100


def test_orient_outward_fixes_flipped_faces():
    m = mo.sphere(5)
    bad = m.copy()
    bad.faces[::7] = bad.faces[::7][:, ::-1]
    fixed, turned = mo.orient_outward(bad)
    assert turned > 0 and mo.is_closed(fixed)
    inside_out = mo.Mesh(m.vertices, m.faces[:, ::-1])
    assert mo.orient_outward(inside_out)[0].volume > 0


def test_stl_and_3mf_round_trip(tmp_path):
    m = mo.box((4, 5, 6))
    mo.write_stl(m, tmp_path / "b.stl")
    back = mo.weld(mo.read_triangles(tmp_path / "b.stl"))
    assert mo.is_closed(back) and abs(back.volume - 120) < 1e-3
    mo.write_3mf([m, m.transformed(shift=(10, 0, 0))], tmp_path / "b.3mf")
    with zipfile.ZipFile(tmp_path / "b.3mf") as z:
        assert "3D/3dmodel.model" in z.namelist()
    assert len(mo.read_triangles(tmp_path / "b.3mf")) == 24


def test_fill_region_makes_no_flat_triangles_where_corners_lie_on_a_line():
    # an outline with a point between every two corners, exactly on the line joining them, as a cut through quads puts
    # a point on each diagonal; triangles with no area would face either way once rounded to an STL's floats
    ring = mo.lathe([5, 5], [0, 10], segments=24)
    part, loops = mo.cut(ring, mo.safe_level(ring, 3.0), "above")
    xy = part.vertices[:, :2]
    loop = loops[0] if mo.signed_area(xy[loops[0]]) > 0 else loops[0][::-1]  # counter-clockwise: an outer edge
    tris = mo.fill_region(xy, [loop])
    areas = np.array([mo.signed_area(xy[t]) for t in tris])
    assert len(loop) == 48 and areas.min() > 1e-3
    assert abs(areas.sum() - mo.signed_area(xy[loop])) < 1e-9
