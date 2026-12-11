"""The figurine steps on small made-up solids (capsules, boxes, a snowman, a mushroom): fast, no files, no GPU."""

import math
import sys

import numpy as np
import pytest

from .. import meshops as mo
from .. import printprep as pp


def snowman(neck: float = 7.5) -> mo.Mesh:
    """Body, a narrow neck at z = 38 to 42, and a head: a solid of revolution with a flat bottom."""
    return mo.lathe([15, 15, 12, neck, neck, 10, 12, 10, 0], [0, 25, 32, 38, 42, 47, 52, 60, 64])


def mushroom() -> mo.Mesh:
    """A stem 5 mm in radius up to z = 20 under a flat-bottomed cap 20 mm in radius."""
    return mo.lathe([5, 5, 20, 20, 0], [0, 20, 20, 28, 28.01])


def leaning(mesh: mo.Mesh, lean: float) -> mo.Mesh:
    m = mesh.copy()
    m.vertices[:, 0] += lean * m.vertices[:, 2]
    return m


def bed_area(mesh: mo.Mesh) -> float:
    normals, areas = mesh.face_normals()
    tri = mesh.triangles()
    on = (normals[:, 2] < 0) & (tri[:, :, 2].max(1) <= mesh.vertices[:, 2].min() + 0.05)
    return float((areas[on] * -normals[on, 2]).sum())


def winding(mesh: mo.Mesh, pts: np.ndarray) -> np.ndarray:
    """Generalised winding number: about 1 inside a closed solid, 0 outside."""
    t = mesh.triangles()[None] - pts[:, None, None, :]
    a, b, c = t[..., 0, :], t[..., 1, :], t[..., 2, :]
    la, lb, lc = (np.linalg.norm(x, axis=-1) for x in (a, b, c))
    det = np.einsum("pfi,pfi->pf", a, np.cross(b, c))
    div = la * lb * lc + (a * b).sum(-1) * lc + (b * c).sum(-1) * la + (c * a).sum(-1) * lb
    return 2 * np.arctan2(det, div).sum(1) / (4 * math.pi)


@pytest.mark.parametrize("mode", ["flat", "tilt", "plinth"])
def test_stand_up_gives_a_flat_bottom_and_the_height(mode):
    result = pp.stand_up(mo.capsule(5, 30), 50, mode=mode, up="z")
    m = result.mesh
    assert m.vertices[:, 2].min() == pytest.approx(0, abs=1e-9)
    assert m.vertices[:, 2].max() == pytest.approx(50, abs=1e-6)
    assert bed_area(m) >= 30  # GKod's flat-base check asks for 20 mm²
    assert mo.is_closed(m) and len(mo.split_pieces(m)) == 1
    assert result.info["closed"]


def test_stand_up_cuts_a_base_that_slopes_gently():
    # the base cut lands where tens of thousands of corners lie within a millimetre of height
    from .test_meshops import gently_sloping_base

    standing = pp.stand_up(gently_sloping_base(), 95.0, mode="flat", up="z")
    assert standing.info["closed"]
    assert abs(standing.mesh.extents[2] - 95.0) < 1e-6
    assert standing.mesh.vertices[:, 2].min() == pytest.approx(0, abs=1e-9)


def test_stand_up_finds_the_up_axis_of_a_y_up_model():
    lollipop = mo.lathe([20, 20, 2, 2, 6, 0], [0, 3, 3, 40, 44, 50])
    y_up = lollipop.transformed(pp.rotation_between((0, 0, 1), (0, 1, 0)))
    assert pp.find_up(y_up) == "y"
    result = pp.stand_up(y_up, 60)
    assert result.info["up"] == "y"
    assert result.mesh.extents[2] == pytest.approx(60)
    assert bed_area(result.mesh) > 0.9 * math.pi * (20 * 60 / 50) ** 2


def test_tilt_sets_a_leaning_block_on_its_face():
    block = mo.box((20, 30, 10)).transformed(pp.rotation_between((0, 0, 1), (0.3, 0.2, 1)))
    flat = pp.stand_up(block, 25, mode="flat", up="z").mesh
    tilt = pp.stand_up(block, 25, mode="tilt", up="z")
    assert tilt.info["tilt_deg"] == pytest.approx(math.degrees(math.acos(1 / math.sqrt(1.13))), abs=0.1)
    assert bed_area(tilt.mesh) > 5 * bed_area(flat)
    assert pp.stability(tilt.mesh)["margin_mm"] > pp.stability(flat)["margin_mm"]


def test_plinth_holds_up_a_figure_that_would_tip():
    figure = leaning(mo.capsule(4, 30), 0.35)
    alone = pp.stand_up(figure, 60, mode="flat", up="z").mesh
    assert not pp.stability(alone)["stable"]
    based = pp.stand_up(figure, 60, mode="plinth", up="z")
    s = pp.stability(based.mesh)
    assert s["stable"] and s["margin_mm"] >= 3
    assert mo.is_closed(based.mesh) and len(mo.split_pieces(based.mesh)) == 1
    assert based.mesh.extents[2] == pytest.approx(60)
    assert pp.fits(based.mesh)


def test_stability_margin_in_mm():
    block = mo.box((10, 10, 20), center=(0, 0, 10))
    s = pp.stability(block)
    assert s["stable"] and s["margin_mm"] == pytest.approx(5, abs=0.01) and s["contact_mm2"] == pytest.approx(100)
    tipping = leaning(block, 1.5)  # the top half overhangs so far the centre of mass is 10 mm past the base edge
    s = pp.stability(tipping)
    assert not s["stable"] and s["margin_mm"] == pytest.approx(-10, abs=0.01)


def test_overhang_report_finds_the_underside_of_a_mushroom():
    r = pp.overhang_report(mushroom())
    ring = 0.5 * 48 * math.sin(2 * math.pi / 48) * (20**2 - 5**2)  # the 48-sided ring under the cap
    assert r["area_mm2"] == pytest.approx(ring, abs=0.5)
    assert len(r["bands"]) == 1 and r["worst_band"]["from_mm"] <= 20 < r["worst_band"]["to_mm"]
    assert not r["steep"][np.abs(mushroom().face_normals()[0][:, 2]) < 0.5].any()  # the stem's walls


def test_overhang_report_passes_a_45_degree_slope_and_the_bed():
    cone = mo.lathe([5, 5, 15, 15, 0], [0, 10, 20, 25, 25.01])
    assert pp.overhang_report(cone)["faces"] == 0


def test_split_gives_two_closed_parts_and_a_peg_that_fits():
    peg = pp.Peg()
    split = pp.split_with_peg(snowman(), peg=peg)
    lower, upper = split.assembled
    cut = split.cut_z
    assert 38 <= cut <= 42  # the neck
    for part in split.parts + split.assembled:
        assert mo.is_closed(part) and len(mo.split_pieces(part)) == 1

    # Put together, the parts meet at the cut; only the pegs rise above it, into the upper part.
    assert upper.vertices[:, 2].min() == pytest.approx(cut, abs=1e-9)
    assert lower.vertices[:, 2].max() == pytest.approx(cut + peg.length, abs=1e-9)
    px, py = split.peg_xy
    kx, ky = split.key_xy
    risen = lower.vertices[lower.vertices[:, 2] > cut + 1e-9]
    near_peg = np.hypot(risen[:, 0] - px, risen[:, 1] - py) <= peg.diameter / 2 + 1e-9
    near_key = np.hypot(risen[:, 0] - kx, risen[:, 1] - ky) <= peg.key_diameter / 2 + 1e-9
    assert np.all(near_peg | near_key)

    # Each socket is 0.2 mm wider all round than its peg, even across its flats, and deeper than the peg is long.
    for (cx, cy), r, length in (((px, py), peg.diameter / 2, peg.length), ((kx, ky), peg.key_diameter / 2, peg.key_length)):
        v = upper.vertices
        d = np.hypot(v[:, 0] - cx, v[:, 1] - cy)
        socket = (d < r + 1) & (v[:, 2] <= cut + length + peg.end_gap + 1e-9)
        ceiling = socket & (d < 1e-9)
        assert ceiling.sum() == 1 and v[ceiling, 2][0] - cut == pytest.approx(length + peg.end_gap)
        flats = d[socket & ~ceiling] * math.cos(math.pi / peg.segments)
        assert len(flats) == 2 * peg.segments and flats.min() - r >= peg.clearance - 1e-9

    # Points inside the pegs are in the sockets' empty space, not inside the upper part.
    probes = np.array([[px, py, cut + h] for h in (1, 4, 7.5)] + [[kx, ky, cut + 2], [px + 2.9, py, cut + 3]])
    assert np.all(np.abs(winding(upper, probes)) < 0.01)
    assert np.all(winding(lower, probes) > 0.99)

    # The key sits off the peg's axis, so the head goes on one way only.
    assert math.hypot(kx - px, ky - py) >= peg.diameter / 2 + peg.key_diameter / 2 + 2 * peg.clearance

    # Print poses: both rest flat on the bed; the upper part on its cut face, less the two socket mouths.
    for part in split.parts:
        assert part.vertices[:, 2].min() == pytest.approx(0, abs=1e-9)
    neck = mo.section_area(snowman(), cut)
    sockets = math.pi * ((peg.diameter / 2 + peg.clearance) ** 2 + (peg.key_diameter / 2 + peg.clearance) ** 2)
    assert bed_area(split.parts[1]) == pytest.approx(neck - sockets, rel=0.03)
    lo0, hi0 = split.parts[0].bounds
    lo1, hi1 = split.parts[1].bounds
    assert hi0[0] < lo1[0] or hi0[1] < lo1[1]  # laid out side by side
    assert pp.fits(pp.plate(split.parts))


def test_split_search_finds_a_sideways_neck():
    lying = snowman().transformed(pp.rotation_between((0, 0, 1), (1, 0, 0)))
    figure = pp.stand_up(lying, 30, mode="flat", up="z").mesh
    split = pp.split_with_peg(figure, plane="search")
    normal = np.array(split.info["plane_normal"])
    assert abs(normal[0]) > 0.9  # square to the body's long axis, not a level cut
    lower, upper = split.assembled
    assert all(mo.is_closed(p) and len(mo.split_pieces(p)) == 1 for p in split.parts + split.assembled)
    assert 0.1 < split.info["head_share"] < 0.4
    head_x = upper.vertices[:, 0].mean() * np.sign(normal[0])
    body_x = lower.vertices[:, 0].mean() * np.sign(normal[0])
    assert head_x > body_x  # the upper part is the head end
    assert pp.stability(split.parts[1])["stable"]  # the head stands on its cut face


def test_split_search_keeps_a_level_neck_level():
    split = pp.split_with_peg(snowman(), plane="search")
    assert split.info["plane_normal"][2] > 0.9
    assert all(mo.is_closed(p) for p in split.parts)


def test_split_search_leaves_the_plinth_on_the_lower_part():
    figure = pp.stand_up(snowman(), 67, mode="plinth", up="z").mesh
    split = pp.split_with_peg(figure, plane="search")
    lower, upper = split.assembled
    assert lower.vertices[:, 2].min() == pytest.approx(0, abs=1e-9)
    assert upper.vertices[:, 2].min() > 1.0
    assert pp.stability(split.parts[0])["contact_mm2"] > 0.9 * pp.stability(figure)["contact_mm2"]


def test_split_refuses_a_neck_too_thin_for_the_peg():
    with pytest.raises(ValueError):
        pp.split_with_peg(snowman(), z=40.0, peg=pp.Peg(diameter=14))


def test_load_and_clean_keeps_the_largest_piece(tmp_path):
    big = mo.sphere(10)
    big.faces[::5] = big.faces[::5][:, ::-1]  # some faces wound the wrong way
    crumb = mo.box((1, 1, 1), center=(30, 0, 0))
    path = tmp_path / "soup.stl"
    mo.write_stl(mo.concatenate([big, crumb]), path)
    mesh, report = pp.load_and_clean(path)
    assert report["pieces"] == 2 and report["dropped_pieces"] == 1
    assert report["watertight"] and report["winding_consistent"] and report["turned_faces"] > 0
    assert mesh.volume == pytest.approx(mo.sphere(10).volume, rel=1e-4)


@pytest.mark.parametrize("use_gkod", [False, True])
def test_support_report_lists_the_cap_band_and_a_settings_line(use_gkod):
    from .. import gkodcheck

    if use_gkod and not gkodcheck.available():
        pytest.skip("Node or checks/src is not available")
    r = pp.support_report(mushroom(), use_gkod=use_gkod)
    assert r["total_mm2"] > 1000 and r["bands"][0]["from_mm"] == 20
    line = r["slicer_settings"]
    assert "tree" in line and "top Z distance 0.25" in line and "XY distance 0.7" in line and "interface layers 1" in line
    assert "would sag" in pp.support_text("mushroom", r)
    assert "supports off" in pp.support_report(mo.lathe([5, 5], [0, 20]), use_gkod=use_gkod)["slicer_settings"]


@pytest.mark.parametrize("shape", ["oval", "round"])
def test_plinth_is_sized_to_the_contact_points(shape):
    figure = leaning(mo.capsule(4, 30), 0.6)
    based = pp.stand_up(figure, 60, mode="plinth", up="z", plinth_shape=shape)
    plinth = based.info["plinth_mm"]
    s = pp.stability(based.mesh)
    assert mo.is_closed(based.mesh) and s["stable"] and s["margin_mm"] >= 4.5
    assert plinth["length"] < 0.85 * based.mesh.extents[0]  # the figure leans out past its plinth
    if shape == "round":
        assert plinth["length"] == plinth["width"]


@pytest.mark.parametrize("use_gkod", [False, True])
def test_best_orientation_turns_a_mushroom_onto_its_cap(use_gkod):
    from .. import gkodcheck

    if use_gkod and not gkodcheck.available():
        pytest.skip("Node or checks/src is not available")
    standing = pp.stand_up(mushroom(), 28, mode="flat", up="z").mesh
    R, info = pp.best_orientation(standing, use_gkod=use_gkod)
    assert info["as_is_mm2"] > 1000 and info["best_mm2"] < 0.05 * info["as_is_mm2"]
    assert (R @ np.array([0, 0, 1.0]))[2] < -0.99  # upside down, on the flat top of the cap
    printed = pp.orient_for_print(standing, use_gkod=use_gkod)
    assert mo.is_closed(printed.mesh) and printed.mesh.vertices[:, 2].min() == pytest.approx(0, abs=1e-9)
    assert pp.stability(printed.mesh)["stable"] and pp.steep_area(printed.mesh) < 0.05 * pp.steep_area(standing)
    footprint = float(np.prod(printed.mesh.extents[:2]))
    assert bed_area(printed.mesh) >= max(20, 0.01 * footprint)  # GKod's flat-base rule


def fine_sphere() -> mo.Mesh:
    """A smooth closed sphere of about 37,000 faces, 40 mm across."""
    return mo.sphere(20, segments=192, rings=96)


def test_reduce_faces_keeps_the_shape_closed():
    pytest.importorskip("fast_simplification")
    m = fine_sphere()
    out, info = pp.reduce_faces(m, 5000)
    assert info["reduced"] and info["faces_before"] == len(m.faces) and "warning" not in info
    assert abs(len(out.faces) - 5000) <= 50 and info["faces_after"] == len(out.faces)
    assert mo.is_closed(out) and len(mo.split_pieces(out)) == 1
    assert abs(out.volume - m.volume) < 0.01 * m.volume and abs(info["volume_change"]) < 0.01
    assert out.extents == pytest.approx(m.extents, rel=0.01)


def test_reduce_faces_leaves_a_light_mesh_or_target_0_alone():
    m = fine_sphere()
    for target in (0, len(m.faces), len(m.faces) + 1):
        out, info = pp.reduce_faces(m, target)
        assert out is m and not info["reduced"] and "warning" not in info


def test_reduce_faces_without_the_library_keeps_every_face(monkeypatch):
    monkeypatch.setitem(sys.modules, "fast_simplification", None)  # import fails as if it were not installed
    m = fine_sphere()
    out, info = pp.reduce_faces(m, 5000)
    assert out is m and not info["reduced"] and "not installed" in info["warning"]


def test_reduce_faces_is_undone_when_it_opens_the_mesh(monkeypatch):
    lib = pytest.importorskip("fast_simplification")
    real = lib.simplify

    def leaky(points, triangles, **kw):
        p, f = real(points, triangles, **kw)
        return p, f[:-1]  # one face lost: a hole

    monkeypatch.setattr(lib, "simplify", leaky)
    m = fine_sphere()
    out, info = pp.reduce_faces(m, 5000)
    assert out is m and not info["reduced"] and "not closed" in info["warning"]


def test_reduce_faces_tries_a_gentler_pass_before_giving_up(monkeypatch):
    lib = pytest.importorskip("fast_simplification")
    real = lib.simplify
    tried = []

    def leaky_when_hard(points, triangles, **kw):
        tried.append(kw.get("agg"))
        p, f = real(points, triangles, **kw)
        return (p, f[:-1]) if kw.get("agg", 7) >= 7 else (p, f)  # the default pass leaves a hole

    monkeypatch.setattr(lib, "simplify", leaky_when_hard)
    m = fine_sphere()
    out, info = pp.reduce_faces(m, 5000)
    assert tried == [7, 5] and info["reduced"] and info["agg"] == 5 and "warning" not in info
    assert out is not m and pp.is_closed(out)


def lean_of_top(mesh: mo.Mesh, above: float = 0.0) -> np.ndarray:
    """Where the top point is (x, y) from the middle of the figure's lowest few mm."""
    v = mesh.vertices
    low = v[(v[:, 2] > above + 0.05) & (v[:, 2] < above + 3.0)]
    return v[np.argmax(v[:, 2]), :2] - low[:, :2].mean(0)


def test_stand_up_turns_the_front_axis_to_the_front_view():
    # a capsule whose top leans towards +x, as if +x faced the picture's camera
    shape = leaning(mo.capsule(5, 30), 0.3)
    kept = lean_of_top(pp.stand_up(shape, 50, mode="flat", up="z").mesh)
    assert kept[0] > 10 and abs(kept[1]) < 0.5
    turned = pp.stand_up(shape, 50, mode="flat", up="z", front="x")
    lean = lean_of_top(turned.mesh)
    assert lean[1] < -10 and abs(lean[0]) < 0.5  # now it leans towards -y: the front view's side
    assert turned.info["front"] == "x" and turned.info["closed"]
    # -y already faces the front view, so nothing turns
    assert lean_of_top(pp.stand_up(shape, 50, mode="flat", up="z", front="-y").mesh) == pytest.approx(kept, abs=1e-6)
    with pytest.raises(ValueError, match="square to the up axis"):
        pp.stand_up(shape, 50, up="z", front="-z")
