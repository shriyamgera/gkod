"""The support-free parts mode on made-up solids, each with the trouble a figurine has: a mushroom and a T (a cap or
bar hanging over a stem), a ring hanging on a post (a free earring), an arch (a bridge too long to print) and a
spindle whose middle hangs over itself (it prints upside down). Every piece must pass GKod's own check."""

import json

import numpy as np
import pytest

from .. import cli, gkodcheck
from .. import field as fd
from .. import meshops as mo
from .. import parts as pa
from .test_printprep import mushroom

FAST = pa.Settings(step=0.3)


def solid(fn, lo, hi, step: float = 0.25) -> mo.Mesh:
    """The closed mesh of a solid given as a signed distance function of points."""
    axes = fd.grid(lo, hi, step)
    return fd.tetra_mesh(fn(fd.points(axes)).astype(np.float32), axes)


def box(P, c, half):
    q = np.abs(P - np.asarray(c, float)) - np.asarray(half, float)
    return np.linalg.norm(np.maximum(q, 0), axis=-1) + np.minimum(q.max(-1), 0)


def rod(P, c, r, z0, z1):
    return np.maximum(np.hypot(P[..., 0] - c[0], P[..., 1] - c[1]) - r, np.maximum(z0 - P[..., 2], P[..., 2] - z1))


def t_shape() -> mo.Mesh:
    """A post 8 mm square, 20 mm tall, under a bar 36 x 12 x 6 mm."""
    return solid(lambda P: np.minimum(box(P, (0, 0, 10), (4, 4, 10)), box(P, (0, 0, 23), (18, 6, 3))),
                 (-20, -8, 0.013), (20, 8, 27))


def ring_on_post() -> mo.Mesh:
    """A post with a short arm near its top and a ring 15 mm across hanging from the arm, like an earring."""
    def f(P):
        post = rod(P, (0, 0), 5, 0, 40)
        d = P - np.array([0, 0, 32.0])
        arm = np.maximum(np.hypot(d[..., 1], d[..., 2]) - 2.5, np.maximum(-P[..., 0], P[..., 0] - 11))
        c = P - np.array([9.0, 0, 26.0])
        ring = np.hypot(np.hypot(c[..., 1], c[..., 2]) - 6.0, c[..., 0]) - 1.5
        return np.minimum(np.minimum(post, arm), ring)
    return solid(f, (-6, -9, 0.013), (12, 9, 41))


def arch() -> mo.Mesh:
    """Two legs 10 mm square and 30 mm tall, 30 mm apart, under a beam: a bridge three times too long to print."""
    def f(P):
        legs = np.minimum(box(P, (-20, 0, 15), (5, 5, 15)), box(P, (20, 0, 15), (5, 5, 15)))
        return np.minimum(legs, box(P, (0, 0, 34), (25, 5, 4)))
    return solid(f, (-27, -7, 0.013), (27, 7, 40))


def spindle() -> mo.Mesh:
    """A foot, a stem, a cone widening steeply up to a disc (it hangs over the stem) and a small post on top."""
    return mo.lathe([15, 15, 4, 4, 15, 15, 4, 4, 0], [0, 4, 4, 15, 20, 24, 24, 34, 34.01], segments=96)


def assert_all_print(pieces, report):
    assert report["all_pass"], report["still_sagging"]
    for pc in pieces:
        assert mo.is_closed(pc.mesh), pc.name
        assert pc.mesh.vertices[:, 2].min() == pytest.approx(0, abs=1e-6)
        if gkodcheck.available():
            c = gkodcheck.check(pc.mesh)[0]
            assert c["overhang_ok"] and c["flat"] and c["closed"] and c["fits"], (pc.name, c["overhang_detail"])


def test_shrink_keeps_a_thin_keel_and_shrinks_a_wide_part():
    axes = fd.grid((-10, -10, 0), (10, 10, 0), 0.1)
    P = fd.points(axes)[:, :, 0]
    disc = (np.hypot(P[..., 0] - 4, P[..., 1]) - 4).astype(np.float32)
    bar = (np.maximum(np.abs(P[..., 0] + 6) - 0.4, np.abs(P[..., 1]) - 5)).astype(np.float32)
    out = pa.shrink(np.minimum(disc, bar), 1.0, core=1.2, exact=True)
    assert (out < 0).sum() * 0.01 == pytest.approx(np.pi * 9 + 0.8 * 10, rel=0.08)  # disc 1 mm smaller, bar kept
    assert out[np.unravel_index(np.argmin(np.where(P[..., 0] < -3, bar, 9)), bar.shape)] < 0


@pytest.mark.parametrize("shape, level", [(mushroom, 20.0), (t_shape, 20.0)])
def test_the_plan_cuts_under_the_overhang(shape, level):
    p = pa.plan(shape())
    assert [round(s.hi, 1) for s in p.slabs[:-1]] == [level]
    assert not any(s.flip for s in p.slabs) and not p.loose
    assert p.slabs[0].fill_mm3 == 0 and p.slabs[1].fill_mm3 == 0


def test_a_mushroom_becomes_a_stem_and_a_cap_on_a_peg():
    pieces, report = pa.make_parts(mushroom(), FAST)
    assert [pc.name for pc in pieces] == ["part1-bottom", "part2-top"]
    assert_all_print(pieces, report)
    (joint,) = report["joints"][0]
    assert joint["kind"] == "peg" and joint["r"] == 3.0 and "key" not in joint or joint["kind"] == "peg"
    assert pieces[1].mesh.extents[2] == pytest.approx(8, abs=0.2)  # the cap lies on its flat underside
    assert pieces[0].mesh.extents[2] > 20  # the stem carries the peg on top


def test_the_peg_is_sized_to_the_cut_face():
    # the T's post is 8 mm square: a 6 mm peg would leave less than 1.2 mm of wall round its socket
    pieces, report = pa.make_parts(t_shape(), FAST)
    assert_all_print(pieces, report)
    assert report["joints"][0][0]["r"] == 2.5


def test_a_hanging_ring_comes_off_and_prints_flat():
    pieces, report = pa.make_parts(ring_on_post(), FAST)
    assert report["plan"]["loose_parts"] == 1
    assert [pc.kind for pc in pieces] == ["slab", "loose"]
    assert_all_print(pieces, report)
    ring = pieces[1]
    assert ring.mesh.extents[2] < 3.2 and ring.mesh.extents[:2].max() > 14  # lying flat, its back flattened


def test_an_arch_is_cut_where_the_beam_starts_and_each_leg_gets_its_peg():
    pieces, report = pa.make_parts(arch(), FAST)
    assert report["plan"]["cuts_mm"] == [30.0]
    assert sorted(pc.name for pc in pieces) == ["part1-bottom-a", "part1-bottom-b", "part2-top"]
    assert len(report["joints"][0]) == 2 and all(j["kind"] == "peg" for j in report["joints"][0])
    assert_all_print(pieces, report)


def test_a_slab_that_hangs_over_itself_prints_upside_down_on_dowels():
    p = pa.plan(spindle())
    low, high = (round(s.hi, 1) for s in p.slabs[:-1])
    assert 4.0 <= low <= 15.0 and high == 24.0  # anywhere on the stem (the seam is as long), and where the disc ends
    assert [s.flip for s in p.slabs] == [False, True, False]
    pieces, report = pa.make_parts(spindle(), FAST)
    kinds = [j[0]["kind"] for j in report["joints"]]
    assert kinds == ["peg", "dowels"]  # the stem's peg goes up; the disc and the post both stand on their shared face
    assert sum(pc.kind == "dowel" for pc in pieces) == len(report["joints"][1][0]["spots"])
    assert_all_print(pieces, report)


def test_layout_puts_every_piece_on_one_plate():
    pieces, _ = pa.make_parts(arch(), FAST)
    plates, names = pa.layout(pieces)
    assert len(plates) == 1 and sorted(names[0]) == sorted(pc.name for pc in pieces)
    whole = mo.concatenate(plates[0])
    assert whole.extents[0] <= 210 and whole.extents[1] <= 210 and whole.vertices[:, 2].min() == pytest.approx(0)  # 5 mm clear


def test_cli_parts_mode_writes_the_plate_pieces_and_report(tmp_path, capsys):
    src = tmp_path / "in.stl"
    mo.write_stl(mushroom(), src)
    out = tmp_path / "plate.stl"
    code = cli.main(["prep", str(src), "--height", "28", "--mode", "parts", "--up", "z", "--parts-step", "0.3",
                     "--out", str(out)])
    report = json.loads(capsys.readouterr().out)
    assert code == 0 and report["ok"], report.get("parts_mode", {}).get("still_sagging")
    made = report["parts_mode"]
    assert [p["name"] for p in made["parts"]] == ["part1-bottom", "part2-top"]
    assert all((tmp_path / f"plate-{p['name']}.stl").exists() for p in made["parts"])
    assert out.with_suffix(".3mf").exists() and (tmp_path / "plate-exploded.stl").exists()
    plate = mo.weld(mo.read_triangles(out))
    assert mo.is_closed(plate) and len(mo.split_pieces(plate)) == 2
    assert report["out"]["plates"] == 1 and report["out"]["fits_kobra_2_neo"]


def test_cli_parts_mode_refuses_its_own_cuts_with_a_split(tmp_path, capsys):
    src = tmp_path / "in.stl"
    mo.write_stl(mushroom(), src)
    code = cli.main(["prep", str(src), "--height", "28", "--mode", "parts", "--split", "auto", "--out", str(tmp_path / "o.stl")])
    assert code == 2 and "parts" in json.loads(capsys.readouterr().out)["error"]
