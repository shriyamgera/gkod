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
