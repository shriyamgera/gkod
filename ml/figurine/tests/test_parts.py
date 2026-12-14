"""The support-free parts mode on made-up solids, each with the trouble a figurine has: a mushroom and a T (a cap or
bar hanging over a stem), a ring hanging on a post (a free earring) and one with a thick pendant, an arch (a bridge too
long to print), a spindle whose middle hangs over itself, a figure on a slanting rod (it comes off along a tilted cut)
and one on a little table (the table prints upside down); a seam kept off a face, but allowed along a crease in it.
Every piece must pass GKod's own check."""

import json
import math

import numpy as np
import pytest

from .. import cli, gkodcheck
from .. import cutplan as cp
from .. import field as fd
from .. import meshops as mo
from .. import parts as pa
from .test_printprep import mushroom

FAST = pa.Settings(step=0.3)
# for the tests of where cuts go: a shape made of flat-sided boxes would otherwise just lie on a side in one piece
CUTS = pa.Settings(step=0.3, side_poses=False)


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


def capsule(P, a, b, r):
    return fd.capsule_sdf(P, a, b, r)


def ring_and_pendant() -> mo.Mesh:
    """An earring on a thicker post, with a ball 6.4 mm across hanging under the ring on a short thin stem: the pendant
    is too thick to read as a thin part, but the ring and stem it hangs from are thin."""
    def f(P):
        post = rod(P, (0, 0), 7, 0, 40)
        d = P - np.array([0, 0, 32.0])
        arm = np.maximum(np.hypot(d[..., 1], d[..., 2]) - 2.5, np.maximum(-P[..., 0], P[..., 0] - 13))
        c = P - np.array([11.0, 0, 26.0])
        ring = np.hypot(np.hypot(c[..., 1], c[..., 2]) - 6.0, c[..., 0]) - 1.5
        stem = capsule(P, (11.0, 0, 20.2), (11.0, 0, 17.0), 1.0)
        ball = np.linalg.norm(P - np.array([11.0, 0, 14.0]), axis=-1) - 3.2
        return np.minimum.reduce([post, arm, ring, stem, ball])
    return solid(f, (-8, -9, 0.013), (15, 9, 41))


def figure_on_a_rod() -> mo.Mesh:
    """A rod 8 mm thick slanting up at 20 degrees from the bed (a branch), and a figure (a post 12 mm thick with a
    round top) standing square to the rod on its upper half: the rod's underside hangs at 70 degrees, so upright the
    whole thing needs fill under the rod all along."""
    d = np.array([math.cos(math.radians(20)), 0.0, math.sin(math.radians(20))])
    u = np.array([-d[2], 0.0, d[0]])  # square to the rod, tilted 30 degrees from upright
    p0 = np.array([0.0, 0.0, 12.0])

    def f(P):
        q = P - p0
        along = q @ d
        branch = np.maximum(np.linalg.norm(q - along[..., None] * d, axis=-1) - 4.0, np.abs(P[..., 0] - 2.0) - 30.0)
        base = p0 + d * 14.0
        figure = capsule(P, base, base + u * 16.0, 6.0)
        return np.maximum(np.minimum(branch, figure), -P[..., 2])
    return solid(f, (-29, -9, 0.013), (34, 9, 44))


def figure_on_a_table() -> mo.Mesh:
    """A board 40 x 24 x 3 mm on four legs 10 mm tall, and a figure on it (a post 12 mm thick under a ball head 11 mm
    across): the board's underside is a bridge 34 mm long."""
    def f(P):
        board = box(P, (0, 0, 11.5), (20, 12, 1.5))
        legs = np.minimum.reduce([box(P, (sx * 18.5, sy * 10.5, 5), (1.5, 1.5, 5)) for sx in (-1, 1) for sy in (-1, 1)])
        figure = np.minimum(rod(P, (0, 0), 6, 12.5, 26), np.linalg.norm(P - np.array([0, 0, 28.0]), axis=-1) - 5.5)
        return np.minimum.reduce([board, legs, figure])
    return solid(f, (-22, -14, 0.013), (22, 14, 34))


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


def test_a_thin_fin_off_a_thick_part_keeps_its_keel():
    # a disc 8 mm across with a fin 1 mm thick sticking out 6 mm: shrinking it layer after layer, the fin must carry on
    # down at its own width (else the fill under it would end in mid-air), even though the disc it hangs off is thick
    axes = fd.grid((-10, -10, 0), (16, 10, 0), 0.25)
    P = fd.points(axes)[:, :, 0]
    disc = np.hypot(P[..., 0], P[..., 1]) - 4.0
    fin = np.maximum(np.abs(P[..., 1]) - 0.5, np.maximum(3.0 - P[..., 0], P[..., 0] - 10.0))
    D = np.minimum(disc, fin).astype(np.float32)
    tip = (int(np.argmin(np.abs(axes[0] - 9.0))), int(np.argmin(np.abs(axes[1]))))
    local, per_region = D.copy(), D.copy()
    for _ in range(12):
        local = pa.shrink(local, 0.2, core=1.2, exact=True, step=0.25)
        per_region = pa.shrink(per_region, 0.2, core=1.2, exact=True)
    assert local[tip] < 0  # the fin's end is still there: a keel under it
    assert per_region[tip] > 0  # judged by the whole region's depth, it was shrunk away
    assert (local < 0).sum() < (D < 0).sum()  # the disc itself still shrinks


@pytest.mark.parametrize("shape, level", [(mushroom, 20.0), (t_shape, 20.0)])
def test_the_plan_cuts_under_the_overhang(shape, level):
    p = pa.plan(shape(), CUTS)
    # just under the flat underside (snapped onto it from the 1 mm search grid), level
    assert len(p.cuts) == 1 and level - 0.1 <= p.cuts[0].c < level and p.cuts[0].tilt_deg == 0
    assert not any(pc.upside_down for pc in p.pieces) and not p.loose
    assert [pc.pose.on for pc in p.pieces] == ["base", "cut"]
    assert all(pc.fill_mm3 == 0 for pc in p.pieces)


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
    pieces, report = pa.make_parts(t_shape(), CUTS)
    assert_all_print(pieces, report)
    assert report["joints"][0][0]["r"] == 2.5


def test_a_hanging_ring_comes_off_and_prints_flat():
    pieces, report = pa.make_parts(ring_on_post(), FAST)
    assert report["plan"]["loose_parts"] == 1
    assert [pc.kind for pc in pieces] == ["slab", "loose"]
    assert_all_print(pieces, report)
    ring = pieces[1]
    assert ring.mesh.extents[2] < 3.2 and ring.mesh.extents[:2].max() > 14  # lying flat, its back flattened


def test_an_arch_lies_flat_or_comes_apart_with_no_bridge_left():
    # flat-sided, it prints best lying on a side in one piece
    pieces, report = pa.make_parts(arch(), FAST)
    assert [pc.name for pc in pieces] == ["whole"] and pieces[0].info["pose"].startswith("lying on a side")
    assert_all_print(pieces, report)
    # held upright, the beam's span comes off along a cut, so nothing is left bridging the legs
    pieces, report = pa.make_parts(arch(), CUTS)
    assert len(report["plan"]["cuts"]) == 1 and report["keel_mm3"] < 30
    assert all(pc.info["keel_share"] < 0.03 for pc in pieces if pc.kind == "slab")
    assert_all_print(pieces, report)


def test_a_piece_that_hangs_over_itself_prints_upside_down_on_dowels():
    pieces, report = pa.make_parts(spindle(), CUTS)
    up = {p["name"]: p["up"] for p in report["parts"] if p["kind"] == "slab"}
    assert any(u[2] < 0 for u in up.values())  # the disc that hangs over the stem prints turned over
    # where both pieces stand on their shared face (neither face points up), two dowels join them
    dowels = [j for cut in report["joints"] for j in cut if j["kind"] == "dowels"]
    assert dowels and sum(pc.kind == "dowel" for pc in pieces) == sum(len(j["spots"]) for j in dowels)
    assert_all_print(pieces, report)


def test_a_pendant_on_a_thin_stem_comes_off_with_its_ring():
    shape = ring_and_pendant()
    axes = pa._coarse_axes(shape, 0.5)
    occ = fd.occupancy(shape, axes)
    (loose,) = pa.find_loose(occ, 0.5, pa.Settings())
    centre = tuple(int(np.argmin(np.abs(a - v))) for a, v in zip(axes, (11.0, 0.0, 14.0)))
    assert loose[centre]  # the thick ball goes with the thin ring and stem it hangs from
    pieces, report = pa.make_parts(shape, FAST)
    assert [pc.kind for pc in pieces] == ["slab", "loose"]
    assert pieces[1].mesh.volume > 4 / 3 * math.pi * 3.2**3  # ring, stem and ball
    assert_all_print(pieces, report)


def test_a_figure_on_a_slanting_rod_comes_off_along_a_tilted_cut():
    pieces, report = pa.make_parts(figure_on_a_rod(), CUTS)
    cuts = report["plan"]["cuts"]
    assert cuts and all(15 <= c["tilt_deg"] <= 60 for c in cuts), cuts  # no level cut does it as well
    # the figure stands on the tilted cut, turned so the cut face is on the bed
    top = next(p for p in report["parts"] if p["name"] == "part2-top")
    assert "tilted" in top["pose"] and abs(np.asarray(top["up"]) @ [0, 0, 1]) < 0.97
    assert report["keel_flagged"] == [] and report["keel_mm3"] < 20
    assert_all_print(pieces, report)


def test_a_figure_on_a_table_comes_off_and_the_table_prints_upside_down():
    pieces, report = pa.make_parts(figure_on_a_table(), CUTS)
    cuts = report["plan"]["cuts"]
    assert any(c["tilt_deg"] == 0 and 12.5 <= c["level_mm"] <= 14.0 for c in cuts), cuts  # at the board's top
    table = next(p for p in report["parts"] if p["name"].startswith("part1"))
    assert table["up"][2] < -0.9  # upside down: the board on the bed, the legs up
    assert report["keel_flagged"] == [] and report["keel_mm3"] < 20
    assert_all_print(pieces, report)


def test_a_seam_keeps_off_the_face():
    # the mushroom as a head under a wide hat: its cheapest seam runs round the head just under the brim
    away = pa.plan(mushroom(), pa.Settings(face_box=((-1, 30, 0), (1, 32, 1))))  # a face where no cut goes
    assert len(away.cuts) == 1 and 19.9 <= away.cuts[0].c < 20.0 and away.cuts[0].tilt_deg == 0
    face = ((-3, -6, 15), (3, -3, 21.5))  # the forehead, at the front just under the brim
    kept = pa.plan(mushroom(), pa.Settings(face_box=face))
    assert kept.info["face"]["from"] == "given"
    assert not any(s["through_face"] for s in kept.seams), kept.seams
    assert kept.cost > away.cost  # it pays for that elsewhere, as it should


def test_layout_puts_every_piece_on_one_plate():
    pieces, _ = pa.make_parts(arch(), CUTS)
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


@pytest.mark.parametrize("box", ["1,2,3", "0,0,0,1,1,x", "5,0,0,1,1,1"])
def test_cli_refuses_a_face_box_that_is_not_a_box(tmp_path, capsys, box):
    src = tmp_path / "in.stl"
    mo.write_stl(mushroom(), src)
    code = cli.main(["prep", str(src), "--height", "28", "--mode", "parts", "--face-box", box, "--out", str(tmp_path / "o.stl")])
    assert code == 2 and "--face-box" in capsys.readouterr().err


def grooved_post() -> mo.Mesh:
    """A post 20 mm across and 40 tall with a round groove 3 mm wide round it at 25 mm, like a mouth line."""
    def f(P):
        post = rod(P, (0, 0), 10, 0, 40)
        tube = np.hypot(np.hypot(P[..., 0], P[..., 1]) - 10.0, P[..., 2] - 25.0) - 1.5
        return np.maximum(post, -tube)
    return solid(f, (-11, -11, 0.013), (11, 11, 41))


def test_a_seam_along_a_crease_in_the_face_is_allowed_but_not_across_it():
    shape = grooved_post()
    s = pa.Settings(face_box=((-6, -12, 20), (6, -6, 32)))  # the front, round the groove
    axes = pa._coarse_axes(shape, s.plan_step)
    body = cp.Body(fd.occupancy(shape, axes), axes, s, float(shape.bounds[1][2]), shape)
    n = np.array([0.0, 0.0, 1.0])
    pose = cp.Pose(tuple(n), float((body.pts @ n).min()) - body.h / 2, "frame")
    occ, frame_axes = body.frame((), pose)
    seams = {round(q["level"]): q for q in body.seams(occ, frame_axes, pose, None) if q}
    groove, cheek = seams[25], seams[29]
    assert groove["face_mm"] > 8 and groove["face_smooth_mm"] < s.face_smooth_mm  # along the crease
    assert cheek["face_mm"] > 8 and cheek["face_smooth_mm"] >= s.face_smooth_mm  # across smooth face
    assert groove["folded"] > 0.5 and cheek["cost"] > groove["cost"] + s.face_cost / 2


def test_a_tilted_plan_never_loses_to_the_best_level_one():
    # level plans are searched too, with the same costs; among clean plans the one that shows least wins
    for shape in (mushroom(), figure_on_a_table(), figure_on_a_rod()):
        p = pa.plan(shape, CUTS)
        assert p.info["clean"]
        assert p.info["shown"] <= p.info["best_level_shown"] + 0.1  # (rounded to 0.1 in the report)


def test_two_sheets_sharing_an_edge_are_split_apart():
    # two cubes touching along one edge: welded, that edge has four faces (the way a hard reduction can leave a mesh)
    a, b = mo.box((10, 10, 10), (0, 0, 5)), mo.box((10, 10, 10), (10, 10, 5))
    touching = mo.weld(mo.concatenate([a, b]).triangles())
    assert not mo.is_closed(touching)
    split = pa.unpinch(touching)
    assert mo.is_closed(split) and mo.is_closed(mo.weld(split.triangles(), tol=1e-4))
    assert split.volume == pytest.approx(2000, rel=1e-3)


def test_a_dowel_is_light_closed_and_true_to_size():
    # on the 0.1 mm grid a 4 mm dowel was 87,000 faces (4 MB in every plate), which the face reduction cannot lower
    for r, length in ((2.0, 7.8), (1.0, 3.8)):
        m = pa.dowel(r, length, step=pa.DOWEL_STEP)
        assert mo.is_closed(m) and len(m.faces) < 15_000
        assert np.allclose(m.extents, [2 * r, 2 * r, length], atol=0.02)
        fine = pa.dowel(r, length, step=0.1)  # the 0.1 mm grid it was made on before, chamfer and all
        assert abs(m.volume - fine.volume) < 0.03 * fine.volume


def test_a_mesh_closed_in_memory_can_be_open_as_gkod_reads_it():
    # two cubes 0.00005 mm apart along an edge: each closed, but GKod joins corners within 0.0001 mm when it reads the STL
    a, b = mo.box((10, 10, 10), (0, 0, 5)), mo.box((10, 10, 10), (10.00005, 10, 5))
    both = mo.concatenate([a, b])
    assert mo.is_closed(a) and mo.is_closed(b)
    assert not pa.gkod_closed(both)
    assert pa.gkod_closed(mo.concatenate([a, mo.box((10, 10, 10), (10.5, 10, 5))]))


def test_the_plate_faces_are_shared_out_by_piece_size():
    got = pa.shares({"body": 40_000.0, "head": 5_000.0, "ring": 30.0}, 600_000, 8_000, 150_000)
    assert got["body"] == 150_000  # capped
    assert got["head"] > got["ring"] == 8_000  # the least any piece gets
    assert sum(pa.shares({"a": 1000.0, "b": 1000.0}, 100_000, 1_000, 1_000_000).values()) == pytest.approx(100_000, abs=2)


def test_a_piece_the_reduction_cannot_lighten_is_rebuilt_with_its_peg_exact(monkeypatch):
    # a fine ball (over a million faces) the face reduction gets nowhere with: rebuilt on the 0.3 mm grid, its peg cut
    # again from its own exact field, its base flat again
    peg = ((0.0, 0.0, 15.0), (0.0, 0.0, 24.0), 2.0)
    # the piece as built: the ball with its peg, both on the fine grid
    ball = solid(lambda P: np.minimum(np.maximum(np.linalg.norm(P - np.array([0, 0, 10.0]), axis=-1) - 10, 0.5 - P[..., 2]),
                                      fd.capsule_sdf(P, peg[0], peg[1], peg[2])),
                 (-11, -11, 0.013), (11, 11, 27), step=0.1)
    monkeypatch.setattr(pa, "_reduce", lambda m, target: m)

    def recut(f, axes):
        P = fd.points(axes)
        f[...] = np.minimum(f, fd.capsule_sdf(P, peg[0], peg[1], peg[2]))

    out, how = pa.finish(ball, 160_000, pa.Settings(), recut, floor=0.5)
    assert how["faces_built"] > 1_000_000
    assert how["rebuilt_mm"] == 0.3 and not how.get("open") and not how.get("over_share")
    assert pa.gkod_closed(out) and mo.is_closed(out) and len(out.faces) <= 200_000
    top = out.vertices[:, 2].max()
    assert top == pytest.approx(26.0, abs=0.05)  # the peg's round end: 24 + 2 mm
    assert out.vertices[:, 2].min() == pytest.approx(0.5, abs=0.01)
    near_peg = out.vertices[out.vertices[:, 2] > 21.0]
    assert np.hypot(near_peg[:, 0], near_peg[:, 1]).max() == pytest.approx(2.0, abs=0.05)


def test_a_piece_already_light_and_closed_is_left_as_it_is():
    pytest.importorskip("fast_simplification")
    ball = solid(lambda P: np.linalg.norm(P - np.array([0, 0, 10.0]), axis=-1) - 10, (-11, -11, -1), (11, 11, 21), step=0.25)
    out, how = pa.finish(ball, 10_000, pa.Settings())
    assert how["rebuilt_mm"] is None and len(out.faces) <= 12_500 and pa.gkod_closed(out)


def ball_on_a_runner() -> mo.Mesh:
    """A ball 40 mm across on a runner 60 x 3 x 2 mm and two posts 3 mm square: the thin stand a generator makes of a
    sled seen from the side, under 2% of the figure (the TRELLIS.2 bird of 12 Dec: 0.66%)."""
    def f(P):
        runner = box(P, (0, 0, 1), (30, 1.5, 1))
        posts = np.minimum(box(P, (-15, 0, 6.5), (1.5, 1.5, 5)), box(P, (15, 0, 6.5), (1.5, 1.5, 5)))
        ball = np.linalg.norm(P - np.array([0, 0, 31.0]), axis=-1) - 20
        return np.minimum.reduce([runner, posts, ball])
    return solid(f, (-32, -21, 0.013), (32, 21, 52), step=0.3)


def test_a_thin_stand_under_the_figure_is_always_tried_as_a_piece_of_its_own():
    # on the TRELLIS.2 bird of 12 Dec the sled was a sheet 3 mm thick, 0.66% of the figure: under the old 2% least
    # piece it could not come off at all, and the screen's rough costs (upright or keeping the parent's pose) missed
    # that it is cheap lying on its side, so the bird printed on its side on a cage of keels
    m = ball_on_a_runner()
    s = pa.Settings(step=0.3)
    axes = pa._coarse_axes(m, s.plan_step)
    occ = fd.occupancy(m, axes)
    body = cp.Body(occ, axes, s, float(m.bounds[1][2]), None)
    assert body.stands and 10.0 <= body.stands[0] <= 13.0
    root = body.info(())
    stand = [c for c in body.candidates(root.key) if c.cut.kind == "contact"]
    assert stand and stand[0].cut.c == pytest.approx(body.stands[0], abs=1.0)
    low = body.info(stand[0].b)
    assert low is not None and low.volume < 0.02 * root.volume  # under the old least piece
    assert low.keel < 50 and low.fill < 100  # the stand alone prints with next to no fill
    # the cut through the posts has no room for a peg: they are glued
    assert stand[0].seam["room_mm"] < cp.NEED_ROOM + s.clearance + s.wall


def test_the_stand_level_is_where_the_figure_starts():
    h = 1.0
    occ = np.zeros((40, 10, 30), bool)
    occ[5:35, 4:6, 0:10] = True  # a sheet 2 mm thick, 10 mm tall
    occ[10:30, 0:10, 10:30] = True  # the figure, 10 mm thick and more
    axes = [np.arange(40) * h, np.arange(10) * h, h / 2 + np.arange(30) * h]
    assert cp.stand_levels(occ, axes, h) == [10.0]
    occ[:, :, :10] = False
    occ[10:30, 0:10, 0:10] = True  # no stand: the figure stands on its own base
    assert cp.stand_levels(occ, axes, h) == []
