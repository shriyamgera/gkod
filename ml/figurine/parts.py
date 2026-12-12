"""Support-free parts: cuts an upright figurine into a few pieces that each print with no supports at all, the way the
hand-made Chromi set was planned, but for any figure.

  1. The figure becomes a coarse voxel grid (0.5 mm). Free parts that hang from a thin stem (an earring's ring, with
     its pendant however thick) come off as loose pieces, printed lying flat and glued back: the test is the stem's
     thickness (thinner than 4 mm), not the part's.
  2. The cuts are planned on a 1 mm grid (cutplan.py): planes that are level, tilted 15 to 60 degrees towards any of 8
     directions, or fitted to where the figure sits on a prop (a crayon, a sled's seat), each splitting one piece in
     two, chosen by a beam search; each piece prints on whichever face needs the least fill (a cut face, the base, or
     a side shaved flat), so it is turned to put that face on the bed. The fill a piece needs is the least solid that
     holds every layer up from the one below at 40 degrees from vertical and never thins below a 1.2 mm keel (judged
     within 1.5 mm of each point, so a thin fin of fill off a thick part keeps its keel too). A plan
     costs its fill, its keels (the part of the fill that has thinned to a keel: support in all but name) ten times
     over, 600 mm3 a piece, 6 mm3 a mm of seam (half that in a crease, a neck or along a prop's contact) and 4,000
     mm3 plus 40 a mm for a seam through the face: the front quarter of the head, by the front the picture's camera
     saw, or a box given. The best few plans are worked out again on the 0.5 mm grid and the cheapest kept; a cut
     that nearly lies on a flat face is moved onto it, so no piece keeps a sliver.
  3. Each piece is built as a signed distance field on a fine grid (0.25 mm, exact near the surface) in its own print
     frame: cut flat on every plane round it, filled where it needs it (the fill's edge set back 1.5 mm under a
     brim, since GKod's check lets a lip reach 5 mm from what holds it), joined to each neighbour by a round peg and a
     small key along the cut's normal, sized to the shared face with 0.2 mm clearance (on the piece whose face points
     up in its print; two dowels when neither does), and re-meshed closed (field.tetra_mesh).
  4. GKod's own check decides. A piece that still sags is rebuilt with the full fill near where it sagged, then the
     full fill everywhere at 35 degrees, then thin keels under what still sags (one per 3 mm), then wider keels, until
     it passes or the budget runs out. Each piece's keel volume is reported, and flagged above 3% of the piece; a
     piece that still sags or is flagged sends the planner back once with what it really cost (make_parts).
  5. All pieces are laid out on one 220 x 220 plate.

make_parts() is the whole job; plan() is steps 1-2 alone."""

from __future__ import annotations

import gc
import math
import time
from dataclasses import dataclass, field

import numpy as np
from scipy import ndimage as ndi
from scipy.ndimage import distance_transform_edt as edt

from . import cutplan as cp
from . import field as fd
from . import gkodcheck
from . import printprep as pp
from .cutplan import shrink  # noqa: F401  (part of this module's interface)
from .meshops import Mesh, concatenate, face_components, is_closed

_EIGHT = np.ones((3, 3), bool)
# mm a loose part's coarse voxel outline is grown by, so its surface comes from the exact field everywhere but where
# it joined the figure (the glue face); the figure loses the same shell there
LOOSE_GROW = 0.75
FACE_UP = 0.8  # a cut face this close to straight up in its piece's print (cos 37 degrees) may carry a peg


@dataclass
class Settings:
    plan_step: float = 0.5  # mm, the grid loose parts and the face are found on
    search_step: float = 1.0  # mm, the grid the cuts are searched on
    step: float = 0.25  # mm, the fine grid the pieces are built on
    slope: float = 0.85  # a fill shrinks this much per mm going down: 40 degrees from vertical, 5 under GKod's 45
    setback: float = 1.5  # mm the fill's edge stays back from an overhang's edge (GKod's check: a lip may reach 5 mm)
    core: float = 1.2  # mm, the thinnest a fill keel gets, so it carries on down instead of ending in mid-air
    clearance: float = 0.2  # mm all round in every socket
    wall: float = 1.2  # mm of solid kept round a peg or a socket
    max_pieces: int = 6  # pieces of the main body
    fill_face: float = 2.0  # a fill's cost is its volume plus this many mm times its outside area (a thin keel shows)
    keel_cost: float = 10.0  # mm3 of fill one mm3 of keel is worth: a few more pieces beat a cage of keels
    piece_cost: float = 600.0  # mm3 of fill one more piece is worth
    seam_cost: float = 6.0  # mm3 of fill one mm of seam is worth
    seam_hide: float = 0.5  # the share of that a seam fully in a crease, a neck or along a prop's contact saves
    clean_seam_cost: float = 30.0  # among clean plans (keel at most keel_flag of each piece, no face seam): a mm of seam
    face_cost: float = 4000.0  # mm3 of fill a seam through the face costs, much more than a piece
    face_mm_cost: float = 40.0  # and each mm of it in the face
    face_smooth_mm: float = 4.0  # a seam is through the face when this much of it crosses the face away from a crease
    mesh_creases: bool = True  # a seam along a crease of the mesh (a mouth line, a lid) counts as hidden, face or not
    front: tuple = (0.0, -1.0, 0.0)  # the side the picture's camera saw: -y once the engine has turned the figure
    face_box: tuple | None = None  # ((x0, y0, z0), (x1, y1, z1)) mm in the upright frame, instead of the estimate
    tilts: tuple = (15, 30, 45, 60)  # degrees from level a cut may tilt, towards each of `azimuths` directions
    azimuths: int = 8
    contact_planes: bool = True  # also try planes fitted to where the figure sits on a prop
    side_poses: bool = True  # a piece may also lie on a side shaved flat
    side_cost: float = 300.0  # mm3 of fill lying on a shaved side is worth
    tippy_cost: float = 1200.0  # mm3 of fill a pose whose centre is not over what rests on the bed is worth
    tilt_cost: float = 200.0  # mm3 of fill a cut tilted square to level is worth (sine of the tilt): level first
    # no piece of the body smaller than this share of it (2% kept a generator's thin sled, 0.7% of a bird on it, from
    # coming off on its own, so the bird printed lying on its side on a cage of keels)
    min_piece_share: float = 0.005
    beam: int = 3  # plans kept at each step of the search
    finalists: int = 6  # best plans worked out again on the plan's finer grid
    branch: int = 4  # ways each piece is split, per plan
    split_tries: int = 2  # pieces of each plan the search tries to split
    shortlist: int = 10  # planes per piece worked out exactly
    worth_splitting: float = 300.0  # a piece whose fill costs less is left whole
    spread_mm: float = 3.0  # shortlisted planes of one direction are at least this far apart
    min_slab: float = 4.0  # mm, the thinnest piece along its cut's normal
    stray_mm2: float = 2.0  # a plane is not cut if it also crosses other bits bigger than this with no room for a joint
    thin: float = 2.0  # mm, ball radius that finds thin parts and stems (thinner than 4 mm)
    loose_min_mm3: float = 15.0  # thin hanging parts smaller than this stay on (keels hold them)
    keel_flag: float = 0.03  # a piece whose keels are more than this share of it is flagged
    faces: int = 150_000  # the most faces any one piece keeps (a 7.5 MB STL)
    view_faces: int = 60_000  # and its copy in the assembled view at most this many
    # the whole plate's faces, shared out by piece size (dowels first), so the plate, the figure put together and the
    # one pulled apart each stay near 30 MB for the page's viewer and slicer
    plate_faces: int = 600_000
    least_share: int = 8_000  # no piece is given fewer faces than this
    # a piece the face reduction cannot bring to its share as one closed solid (as GKod reads the STL) is rebuilt from
    # its own distance field on these grids in turn, its joints cut again exactly, then reduced
    rebuild_pitches: tuple = (0.3, 0.4, 0.5, 0.6)
    rebuild_points: int = 60_000_000  # grid points a rebuild may use at most (memory); a finer pitch that needs more is skipped
    tries: int = 5  # builds per piece at most
    budget_s: float = 1800.0  # seconds for all builds; later pieces get one try once it is spent
    replan: int = 1  # rounds of planning again with what the builds found
    bed: tuple = pp.KOBRA_2_NEO_BED
    use_gkod: bool = True


# ---------------------------------------------------------------- the plan


@dataclass
class PlannedPiece:
    name: str
    sides: tuple  # ((cut index, +1 or -1), ...): where sign * (n . x - c) >= 0 for each
    pose: cp.Pose
    volume_mm3: float
    count: int
    fill_mm3: float
    keel_mm3: float
    cost: float
    poses: dict = field(default_factory=dict)
    key: tuple = ()  # the planner's own name for the piece

    @property
    def upside_down(self) -> bool:
        return self.pose.up[2] < -0.5


@dataclass
class Plan:
    cuts: list[cp.Cut]
    pieces: list[PlannedPiece]
    loose: list[np.ndarray]  # boolean masks on the coarse grid, one per loose part
    axes: list[np.ndarray]  # the coarse grid
    occ: np.ndarray  # the body on the coarse grid (loose parts taken out)
    seams: list[dict]  # one per cut
    face: dict
    contacts: list
    cost: float
    info: dict = field(default_factory=dict)
    body: cp.Body | None = None  # the planner, kept to plan again with what the builds found


def _coarse_axes(mesh: Mesh, h: float) -> list[np.ndarray]:
    lo, hi = mesh.bounds
    xs = np.arange(lo[0] - 2 * h, hi[0] + 2 * h, h)
    ys = np.arange(lo[1] - 2 * h, hi[1] + 2 * h, h)
    zs = h / 2 + h * np.arange(int(math.ceil(hi[2] / h)))  # layer k covers k*h to (k+1)*h; level b is b*h
    return [xs, ys, zs]


def find_loose(occ: np.ndarray, h: float, s: Settings) -> list[np.ndarray]:
    """Parts that hang free from a thin stem: everything the thick body reaches only through parts thinner than
    2 * s.thin (a ring through an ear lobe, with whatever pendant hangs on it, thick or not), touching the body only
    near its own top and hanging at least 4 mm below that, off the bed and small. Lash bars, a brim's edge or a
    necklace lying on the chest stay on: they touch along their side or most of their length."""
    total = occ.sum()
    r = s.thin / h
    core = edt(occ) > r
    opened = (edt(~core) <= r + 1) & occ  # one step of slack, so the skin of a thick part never counts as thin
    thin = occ & ~opened
    # the body: the thick parts that are more than a token share of the figure; a small thick blob (a pendant) that
    # only a thin stem reaches belongs with that stem
    lab_t, n_t = ndi.label(opened)
    body = opened
    if n_t > 1:
        sizes = np.bincount(lab_t.ravel())[1:]
        body = np.isin(lab_t, np.flatnonzero(sizes >= 0.1 * sizes.max()) + 1)
    free = occ & ~body
    lab, n = ndi.label(free)
    out = []
    for i, sl in enumerate(ndi.find_objects(lab), start=1):
        if sl is None:
            continue
        pad = tuple(slice(max(0, a.start - 1), a.stop + 1) for a in sl)
        comp = lab[pad] == i
        vol = comp.sum()
        if vol * h**3 < s.loose_min_mm3 or vol > 0.08 * total:
            continue
        z0 = pad[2].start
        zz = np.nonzero(comp)[2] + z0
        if zz.min() * h < 1.5:  # stands on the bed
            continue
        touch = comp & ndi.binary_dilation(body[pad])
        edge = comp & ~ndi.binary_erosion(comp)
        if not touch.any() or not edge.any():
            continue
        if (touch & ~thin[pad]).sum() > 0.25 * touch.sum():  # it meets the body through a thick part: no stem
            continue
        share = touch.sum() / edge.sum()
        tz = np.nonzero(touch)[2] + z0
        top, bottom = zz.max() * h, zz.min() * h
        attach = tz.mean() * h
        if share <= 0.25 and attach >= bottom + 0.7 * (top - bottom) and attach - bottom >= 4.0:
            out.append(_with_stub(occ, comp, pad, r))
    return out


def _with_stub(occ: np.ndarray, comp: np.ndarray, pad: tuple, r: float) -> np.ndarray:
    """The loose part's mask on the whole grid, with the stub it would leave on the figure: where it joined, the
    opening ball dips into its root, and those bumps would hang under the figure once it is taken off."""
    m = int(math.ceil(r)) + 3
    box = tuple(slice(max(0, a.start - m), min(n, a.stop + m)) for a, n in zip(pad, occ.shape))
    part = np.zeros(occ.shape, bool)
    part[pad] = comp
    local = part[box]
    rest = occ[box] & ~local
    core = edt(rest) > r
    stub = rest & ~(edt(~core) <= r + 1) & ndi.binary_dilation(local, iterations=int(math.ceil(r)) + 1)
    part[box] = local | stub
    return part


def _big_parts(sec: np.ndarray, h: float, stray: float) -> tuple[np.ndarray, list[int], float]:
    """Labels of a section's separate regions, the labels bigger than stray mm², and the area of the rest."""
    lab, n = ndi.label(sec, structure=_EIGHT)
    areas = np.asarray(ndi.sum(sec, lab, np.arange(1, n + 1))) * h * h
    big = [i + 1 for i in range(n) if areas[i] > stray]
    return lab, big, float(areas.sum() - sum(areas[i - 1] for i in big))


def _names(count: int) -> list[str]:
    if count == 1:
        return ["whole"]
    return [f"part{k + 1}-" + ("bottom" if k == 0 else "top" if k == count - 1 else "middle") for k in range(count)]


def plan(mesh: Mesh, s: Settings | None = None, log=None) -> Plan:
    """Steps 1-2: loose parts, the cuts and how each piece prints. The mesh stands upright with its flat base at
    z = 0 and its front (the side the picture's camera saw) facing s.front."""
    s = s or Settings()
    h = s.plan_step
    axes = _coarse_axes(mesh, h)
    occ = fd.occupancy(mesh, axes)
    loose = find_loose(occ, h, s)
    for m in loose:
        occ &= ~m
    body = cp.Body(occ, axes, s, float(mesh.bounds[1][2]), mesh)
    node, info = body.search(log)
    return _plan_from(body, node, info, loose, axes, occ, mesh)


def snap(mesh: Mesh, cut: cp.Cut, reach: float = 0.6, least_mm2: float = 20.0) -> cp.Cut:
    """The cut moved onto a flat face of the mesh lying parallel to it within reach mm (the 1 mm search grid cannot
    see one): just under a face looking down (a cap's flat underside), just over one looking up, so neither piece is
    left a sliver a fraction of a mm thick."""
    n = cut.normal
    fn, area = mesh.face_normals()
    along = fn @ n
    t = mesh.triangles().mean(1) @ n
    flat = (np.abs(along) > 0.995) & (np.abs(t - cut.c) <= reach)
    if area[flat].sum() < least_mm2:
        return cut
    bins = np.round(t[flat] / 0.05).astype(int)
    totals = np.bincount(bins - bins.min(), weights=area[flat])
    k = int(np.argmax(totals))
    if totals[k] < least_mm2:
        return cut
    level = (k + bins.min()) * 0.05
    facing = float(np.sign(along[flat][bins - bins.min() == k].mean()))
    return cp.Cut(cut.n, round(float(level + 0.05 * facing), 4), cut.kind)


def _plan_from(body: cp.Body, node: cp.Node, info: dict, loose, axes, occ, mesh: Mesh) -> Plan:
    """The plan a search found, its cuts in order of height (the height of what each one crosses) and snapped onto
    any flat face they nearly lie on, its pieces named from the lowest up."""
    order = []
    for cut, parent, seam in node.cuts:
        sel = body.points(parent)
        near = body.pts[sel][np.abs(body.pts[sel] @ cut.normal - cut.c) <= body.h]
        order.append((float(near[:, 2].mean()) if len(near) else cut.c, cut, seam))
    order.sort(key=lambda q: q[0])
    snapped = {q[1].key: snap(mesh, q[1]) for q in order}
    cuts = [snapped[q[1].key] for q in order]
    seams = [dict(q[2], tilt_deg=q[1].tilt_deg, kind=q[1].kind, normal=[round(float(x), 4) for x in q[1].n],
                  through_face=q[2]["face_smooth_mm"] >= body.s.face_smooth_mm) for q in order]
    index = {q[1].key: k for k, q in enumerate(order)}
    infos = [body._info[k] for k in node.pieces]
    infos.sort(key=lambda i: float(body.pts[body.points(i.key)][:, 2].mean()))
    pieces = []
    for name, i in zip(_names(len(infos)), infos):
        sides = tuple(sorted((index[ck], sg) for ck, sg in i.sides))
        pose = i.pose
        if pose.on == "cut":
            k = index[pose.cut]
            sg = 1.0 if np.dot(pose.up, cuts[k].normal) > 0 else -1.0
            pose = cp.Pose(pose.up, sg * cuts[k].c, "cut", k)
        pieces.append(PlannedPiece(name, sides, pose, round(i.volume, 1), i.count, round(i.fill, 1), round(i.keel, 1),
                                   round(i.cost, 1), i.poses, i.key))
    info = dict(info, face=body.face, contacts=body.contacts, normals_tried=len(body.normals()))
    return Plan(cuts, pieces, loose, axes, occ, seams, body.face, body.contacts, node.cost, info, body)


# ---------------------------------------------------------------- building pieces


def support_fill(f: np.ndarray, axes, ks: list[int], s: Settings, setback: float, core: float, slope: float,
                 blocked: np.ndarray | None = None, relax=(), radius: float = 6.0, ramp: float = 4.0) -> np.ndarray:
    """The fill's field on layers ks (listed from the print's top down): every layer holds up the one above it at the
    given slope, no keel thinner than core, its edge set back from each overhang's edge by up to setback. The set-back
    suits a brim (GKod lets its lip reach 5 mm from the fill) but not a long gentle slope, whose fill it can take away
    altogether: within radius mm of each relax point (where a build sagged) the full fill is kept, and the set-back
    comes back over the next ramp mm, so the fill has no step at the edge of that zone."""
    step = axes[0][1] - axes[0][0]
    out = np.full(f.shape[:2] + (len(ks),), 1e3, np.float32)
    pts = np.asarray(relax, float).reshape(-1, 3)
    D = None
    for n, k in enumerate(ks):
        g = f[:, :, k]
        cur = fd.layer_sdf(g, step, up=2)
        # near the surface the outline is read from the field itself, between grid points: the outline from the mask
        # moves in eighths of a mm, more than the 0.05 mm a layer that a wall just past 45 degrees overhangs the 40
        # degree fill by, so the fill under such a wall would come and go and GKod's check would find it sagging
        near = np.abs(g) < 1.5 * step
        if near.any():
            gx, gy = np.gradient(g, step)
            cur = np.where(near, g / np.clip(np.hypot(gx, gy), 0.3, 1.0), cur).astype(np.float32)
        D = cur if D is None else np.minimum(cur, shrink(D, slope * step, core, exact=True, step=step))
        if blocked is not None:
            D = np.maximum(D, -blocked[:, :, k])
        amount = setback
        reach = radius + ramp
        near = pts[np.abs(pts[:, 2] - axes[2][k]) < reach] if setback > 0 and len(pts) else ()
        if len(near):
            amount = np.full(D.shape, setback, np.float32)
            for x, y, z in near:
                r = math.sqrt(reach**2 - (z - axes[2][k]) ** 2)
                i0, i1 = np.searchsorted(axes[0], [x - r, x + r])
                j0, j1 = np.searchsorted(axes[1], [y - r, y + r])
                if i1 > i0 and j1 > j0:
                    X, Y = np.meshgrid(axes[0][i0:i1], axes[1][j0:j1], indexing="ij")
                    d = np.sqrt((X - x) ** 2 + (Y - y) ** 2 + (z - axes[2][k]) ** 2)
                    window = amount[i0:i1, j0:j1]
                    np.minimum(window, setback * np.clip((d - radius) / ramp, 0, 1), out=window)
        out[:, :, n] = shrink(D, amount, core, exact=True, step=step) if setback > 0 else D
    return out


def _rooms(layer, axes, level: float, offsets) -> np.ndarray:
    """Room (mm to the surface) at each xy point, the least over the sections at level + each offset. layer(k) gives
    the field on layer k."""
    h = axes[0][1] - axes[0][0]
    room = None
    for dz in offsets:
        k = int(np.clip(np.searchsorted(axes[2], level + dz), 0, len(axes[2]) - 1))
        sec = layer(k) < 0
        r = edt(sec) * h
        room = r if room is None else np.minimum(room, r)
    return room


def joints_at(layer, axes, level: float, kind: str, s: Settings) -> list[dict]:
    """One joint for each separate region the cut at level crosses (bits under s.stray_mm2 are glued). layer(k) gives
    the field on layer k (an array works too). The joint's peg stands on the cut and points up the grid's z."""
    if isinstance(layer, np.ndarray):
        layer = (lambda F: lambda k: F[:, :, k])(layer)
    k = int(np.clip(np.searchsorted(axes[2], level), 0, len(axes[2]) - 1))
    h = axes[0][1] - axes[0][0]
    sec = (layer(k) < 0) & (layer(max(0, k - 1)) < 0)
    lab, big, _ = _big_parts(sec, h, s.stray_mm2)
    return [joint_spots(layer, axes, level, kind, s, ndi.binary_dilation(lab == i, iterations=2)) for i in big] or \
        [{"kind": "glue", "level": level}]


def joint_spots(F, axes, level: float, kind: str, s: Settings, region: np.ndarray | None = None) -> dict:
    """Where a joint goes on the cut at level (within region, a 2D mask) and how big: a peg (radius 1 to 3 mm, twice
    as tall) and a key half its size, or two dowels (radius 1 to 2 mm). Sized to the cut face: the largest that keeps
    s.wall of solid round its socket on both sides."""
    xs, ys = axes[0], axes[1]
    if isinstance(F, np.ndarray):
        F = (lambda G: lambda k: G[:, :, k])(F)
    need = lambda r: r + s.clearance + s.wall  # noqa: E731
    keep = (lambda room: room) if region is None else (lambda room: np.where(region, room, 0.0))  # noqa: E731
    if kind == "dowels":
        for r in (2.0, 1.5, 1.25, 1.0):
            depth = 2 * r + 0.2
            room = keep(_rooms(F, axes, level, (-depth, -depth / 2, -0.3, 0.3, depth / 2, depth)))
            if room.max() >= need(r):
                i, j = np.unravel_index(int(np.argmax(room)), room.shape)
                first = (float(xs[i]), float(ys[j]))
                X, Y = np.meshgrid(xs, ys, indexing="ij")
                far = np.hypot(X - first[0], Y - first[1])
                ok = (room >= need(r)) & (far >= 3 * r + 2 * s.clearance + s.wall)
                spots = [first]
                if ok.any():
                    i2, j2 = np.unravel_index(int(np.argmax(np.where(ok, far, -1))), far.shape)
                    spots.append((float(xs[i2]), float(ys[j2])))
                return {"kind": "dowels", "level": level, "r": r, "depth": depth, "length": round(4 * r - 0.2, 2),
                        "spots": spots}
        return {"kind": "glue", "level": level}
    for r in (3.0, 2.5, 2.0, 1.5, 1.0):
        hgt = 2 * r
        room = keep(_rooms(F, axes, level, (-max(3.0, hgt), -hgt / 2, -0.3, 0.3, hgt / 2, hgt + 0.5)))
        if room.max() < need(r):
            continue
        i, j = np.unravel_index(int(np.argmax(room)), room.shape)
        peg = (float(xs[i]), float(ys[j]))
        kr = max(0.75, r / 2)
        dist = r + kr + 2 * s.clearance + s.wall + 0.5
        key, key_room = None, -1.0
        h = xs[1] - xs[0]
        for ang in np.linspace(0, 2 * math.pi, 72, endpoint=False):
            x, y = peg[0] + dist * math.cos(ang), peg[1] + dist * math.sin(ang)
            ii, jj = int(round((x - xs[0]) / h)), int(round((y - ys[0]) / h))
            if 0 <= ii < room.shape[0] and 0 <= jj < room.shape[1] and room[ii, jj] > key_room:
                key, key_room = (x, y), float(room[ii, jj])
        out = {"kind": kind, "level": level, "r": r, "h": hgt, "peg": peg}
        if key is not None and key_room >= need(kr):
            out.update(key=key, key_r=kr, key_h=kr * 2)
        return out
    return {"kind": "glue", "level": level}


# the grid a dowel is meshed on, in mm
DOWEL_STEP = 0.25


def dowel(r: float, length: float, step: float = 0.1) -> Mesh:
    """A round dowel standing on its end, its top edge chamfered 0.4 mm at 45 degrees."""
    axes = fd.grid((-r - 0.5, -r - 0.5, -0.05 + 0.013), (r + 0.5, r + 0.5, length + 0.5), step)
    P = fd.points(axes)
    rho = np.hypot(P[..., 0], P[..., 1])
    f = np.maximum(rho - r, np.maximum(-P[..., 2], P[..., 2] - length))
    f = np.maximum(f, (rho - r + 0.4) - (length - P[..., 2]))
    m = fd.tetra_mesh(f.astype(np.float32), axes)
    m.vertices[:, 2] -= m.vertices[:, 2].min()
    return m


def _largest(f: np.ndarray, keep_share: float = 0.02) -> tuple[np.ndarray, int]:
    """The field with every piece smaller than keep_share of the largest taken out; how many were taken out."""
    inside = f < 0
    lab, n = ndi.label(inside)
    if n <= 1:
        return f, 0
    sizes = np.asarray(ndi.sum(inside, lab, np.arange(1, n + 1)))
    drop = np.flatnonzero(sizes < keep_share * sizes.max()) + 1
    if not len(drop):
        return f, 0
    out = f.copy()
    m = np.isin(lab, drop)
    out[m] = np.abs(out[m]) + 1e-3
    return out, int(len(drop))


def _one_piece(m: Mesh) -> tuple[Mesh, int]:
    labels = face_components(m)
    if labels.max() == 0:
        return m, 1
    counts = np.bincount(labels)
    keep = labels == int(np.argmax(counts))
    used = np.unique(m.faces[keep])
    remap = np.full(len(m.vertices), -1, np.int64)
    remap[used] = np.arange(len(used))
    return Mesh(m.vertices[used], remap[m.faces[keep]]), int((counts > 0).sum())


def _resample(values: np.ndarray, src_axes, pts: np.ndarray, outside: float) -> np.ndarray:
    """Values of a field on src_axes at arbitrary points (linear), outside where the points leave the grid."""
    h = src_axes[0][1] - src_axes[0][0]
    shape = pts.shape[:-1]
    flat = pts.reshape(-1, 3)
    out = np.empty(len(flat), np.float32)
    for s0 in range(0, len(flat), 2_000_000):
        q = flat[s0 : s0 + 2_000_000]
        coords = [(q[:, i] - src_axes[i][0]) / h for i in range(3)]
        out[s0 : s0 + 2_000_000] = ndi.map_coordinates(values, coords, order=1, mode="constant", cval=outside)
    return out.reshape(shape)


def _hull(mask: np.ndarray) -> np.ndarray:
    """The voxels inside the convex hull of a mask (a ring's hole included)."""
    from scipy.spatial import Delaunay, QhullError

    idx = np.argwhere(mask)
    lo, hi = idx.min(0), idx.max(0) + 1
    out = mask.copy()
    try:
        tri = Delaunay(idx.astype(float))
    except QhullError:
        return out
    box = np.argwhere(np.ones(hi - lo, bool)) + lo
    inside = tri.find_simplex(box.astype(float)) >= 0
    out[tuple(box[inside].T)] = True
    return out


def _mask_sdf(mask: np.ndarray, h: float) -> np.ndarray:
    return ((edt(~mask) - edt(mask)) * h).astype(np.float32)


@dataclass
class Piece:
    name: str
    kind: str  # "slab" (a piece of the body), "loose" or "dowel"
    mesh: Mesh  # as printed: on the bed at z = 0
    assembled: Mesh | None  # where it sits in the figure
    info: dict = field(default_factory=dict)


# GKod's check (Node) needs about 1 GB per million faces; a piece the reduction could not bring under this is reported
# unchecked rather than run past the memory the Mac can spare (a piece whose thin fill skins crowd an edge at every
# reduction stays heavy: the crayon's body at 1.76 million faces)
CHECK_MAX_FACES = 2_500_000


def _check(m: Mesh, use_gkod: bool) -> dict | None:
    if not use_gkod:
        return None
    if len(m.faces) > CHECK_MAX_FACES:
        return {"closed": is_closed(m), "fits": True, "flat": True, "overhang_ok": False, "sag_area_mm2": None,
                "sag_faces": None, "overhang_detail": f"not checked: {len(m.faces):,} faces is too heavy for the check",
                "_sagging": []}
    found = gkodcheck.check(m, triangles=True)
    if not found:
        return None
    c = found[0]
    out = {k: c[k] for k in ("closed", "fits", "flat", "overhang_ok", "sag_area_mm2", "sag_faces", "overhang_detail")}
    out["_sagging"] = c.get("sag_triangles", [])
    return out


def _public(check: dict | None) -> dict | None:
    return None if check is None else {k: v for k, v in check.items() if not k.startswith("_")}


def _sag_spots(m: Mesh, check: dict | None, dz: float, limit: int = 400) -> list[tuple]:
    """Where the faces GKod's check says would sag are, in the grid the piece was built on (the printed mesh was
    lowered dz onto the bed), one spot per 0.5 mm."""
    if not check or not check.get("_sagging"):
        return []
    c = m.triangles()[np.asarray(check["_sagging"], np.int64)].mean(1)
    c[:, 2] += dz
    c = np.unique(np.round(c / 0.5) * 0.5, axis=0)
    if len(c) > limit:
        c = c[np.linspace(0, len(c) - 1, limit).astype(int)]
    return [tuple(map(float, q)) for q in c]


def _keels(f: np.ndarray, axes, spots, floor: float, r: float) -> np.ndarray:
    """A thin round keel under each spot, straight down to the first solid under it or to the bed at floor; its top
    end sinks 0.6 mm into the solid over the spot."""
    if not spots:
        return f
    h = axes[0][1] - axes[0][0]
    inside = f < 0
    for x, y, z in spots:
        i = int(np.clip(round((x - axes[0][0]) / h), 0, len(axes[0]) - 1))
        j = int(np.clip(round((y - axes[1][0]) / h), 0, len(axes[1]) - 1))
        k = int(np.clip(np.searchsorted(axes[2], z), 0, len(axes[2]) - 1))
        end = floor
        kk = k - 3
        while kk >= 0 and axes[2][kk] > floor:
            if inside[i, j, kk]:
                end = float(axes[2][kk])
                break
            kk -= 1
        a, b = np.array([x, y, z + 0.6]), np.array([x, y, end - 0.3])
        sl = fd.sub_box(axes, np.minimum(a, b) - r - 2 * h, np.maximum(a, b) + r + 2 * h)
        f[sl] = np.minimum(f[sl], fd.capsule_sdf(fd.points(axes, sl), a, b, r))
    return f


def _passes(check: dict | None, m: Mesh | None) -> bool:
    if check is None:
        return m is not None and is_closed(m) and pp.steep_area(m) < 1.0
    return bool(check["closed"] and check["fits"] and check["flat"] and check["overhang_ok"])


def _tries(s: Settings) -> list[dict]:
    """The remedies, in order, for a piece that still sags (the spots that sagged are gathered over the tries): the
    full fill near those spots; then the full fill everywhere at 35 degrees from vertical (a flat wall just past 45
    degrees gets only a sliver of a 40 degree fill, which GKod's check can still find sagging after the mesh is
    lightened; 35 gives it a margin); then also thin keels under the spots that still sag; then wider keels and a
    gentler slope still."""
    seq = [dict(setback=s.setback, core=s.core, slope=s.slope, relax=False, keels=False),
           dict(setback=s.setback, core=s.core, slope=s.slope, relax=True, keels=False),
           dict(setback=0.0, core=s.core, slope=0.7, relax=False, keels=False),
           dict(setback=0.0, core=s.core, slope=0.7, relax=False, keels=True),
           dict(setback=0.0, core=max(2.0, s.core), slope=0.6, relax=False, keels=True)]
    return seq[: max(1, s.tries)]


def _sparse(spots: list[tuple], cell: float = 3.0) -> list[tuple]:
    """One spot per cell mm cube (the lowest in it): a keel holds up what is within GKod's 5 mm reach of it, so one
    every few mm is enough, and a keel per 0.5 mm spot would make a wall."""
    if not spots:
        return []
    P = np.asarray(spots, float)
    order = np.argsort(P[:, 2])
    seen, out = set(), []
    for q in P[order]:
        key = tuple(np.floor(q / cell).astype(int))
        if key not in seen:
            seen.add(key)
            out.append(tuple(map(float, q)))
    return out


def _figure_chunks(axes, pose: cp.Pose, size: int = 12):
    """The grid's points in the figure frame, a few layers at a time: (the layers' slice, their points)."""
    for k0 in range(0, len(axes[2]), size):
        sl = slice(k0, min(len(axes[2]), k0 + size))
        X, Y, Z = np.meshgrid(axes[0], axes[1], axes[2][sl], indexing="ij")
        yield sl, pose.to_figure(np.stack([X, Y, Z], -1))


def _halfspace(P: np.ndarray, n, c: float, sg: int) -> np.ndarray:
    """Signed distance (negative inside) to the half-space sg * (n . x - c) >= 0, at points (..., 3)."""
    return -sg * (P @ np.asarray(n, float) - c)


class _Builder:
    def __init__(self, mesh: Mesh, p: Plan, s: Settings):
        self.s, self.plan, self.mesh = s, p, mesh
        self.loose_sdf = self.hull_sdf = None
        if p.loose:
            union = np.zeros(p.occ.shape, bool)
            hulls = np.zeros(p.occ.shape, bool)
            for m in p.loose:
                union |= m
                hulls |= _hull(m)
            self.loose_sdf = _mask_sdf(union, s.plan_step)
            # no fill may pass through a loose part's hole either, or a ring could not be put back over it
            self.hull_sdf = _mask_sdf(hulls, s.plan_step)
        self._fields: dict = {}

    def _coarse_points(self, sides) -> np.ndarray:
        """The piece's voxels on the plan's coarse grid, as figure-frame points."""
        idx = np.argwhere(self.plan.occ)
        pa = self.plan.axes
        P = np.stack([pa[i][idx[:, i]] for i in range(3)], 1)
        ok = np.ones(len(P), bool)
        for k, sg in sides:
            cut = self.plan.cuts[k]
            d = P @ cut.normal - cut.c
            ok &= (d >= -0.5) if sg > 0 else (d <= 0.5)
        return P[ok]

    def body(self, piece: PlannedPiece, joints: list[dict]):
        """The piece's field in its print frame (bed at z = 0): cut on every plane round it, loose parts out, specks
        dropped; with its grid and the loose parts' hull field. Kept for the piece's later builds."""
        if piece.name in self._fields:
            return self._fields[piece.name]
        s, pose = self.s, piece.pose
        h = s.step
        Q = pose.to_print(self._coarse_points(piece.sides))
        lo, hi = Q.min(0) - 2.5, Q.max(0) + 2.5
        for j in joints:  # a peg sticks out of the piece
            for a, b, r in _joint_segments(j):
                ab = pose.to_print(np.array([a, b]))
                lo, hi = np.minimum(lo, ab.min(0) - r - 1.0), np.maximum(hi, ab.max(0) + r + 1.0)
        lo[2] = -2 * h + 0.31 * h if pose.on != "side" else math.floor(lo[2] / h) * h - 0.69 * h  # no layer on the bed
        axes = fd.grid(lo, hi, h)
        R = pose.rotation()
        turned = self.mesh.transformed(R, shift=(0.0, 0.0, -pose.floor))
        f = fd.distance_field(turned, axes)
        del turned
        hull = None if self.hull_sdf is None else np.empty(f.shape, np.float32)
        for sl, F in _figure_chunks(axes, pose):
            g = f[:, :, sl]
            if self.loose_sdf is not None:
                g = np.maximum(g, -(_resample(self.loose_sdf, self.plan.axes, F, 1e3) - LOOSE_GROW))
                hull[:, :, sl] = _resample(self.hull_sdf, self.plan.axes, F, 1e3)
            for k, sg in piece.sides:
                cut = self.plan.cuts[k]
                g = np.maximum(g, _halfspace(F, cut.n, cut.c, sg).astype(np.float32))
            f[:, :, sl] = g
        Z = axes[2][None, None, :]
        bed = 0.0
        if pose.on == "side":  # shave the side flat until 35 mm2 rests on the bed
            zmin = float(axes[2][np.flatnonzero((f < 0).any((0, 1)))[0]])
            bed = 1.5
            for depth in (0.4, 0.6, 0.8, 1.0, 1.2, 1.5):
                k = max(0, int(np.searchsorted(axes[2], zmin + depth)) - 1)
                if np.count_nonzero(f[:, :, k] < 0) * h * h >= 35.0:
                    bed = depth
                    break
            bed = zmin + bed
        f = np.maximum(f, (bed - Z).astype(np.float32))
        f, dropped = _largest(f)
        # kept at half precision between builds (a thousandth of a mm near the surface, which is all that counts)
        out = (f.astype(np.float16), axes, None if hull is None else hull.astype(np.float16), bed, dropped)
        self._fields[piece.name] = out
        return out

    def piece(self, piece: PlannedPiece, joints: list[dict], t: dict, relax=(), keels=()):
        s = self.s
        f0, axes, hull, bed, dropped = self.body(piece, joints)
        f = f0.astype(np.float32)
        h = s.step
        Z = axes[2][None, None, :]
        ks = sorted((k for k in range(len(axes[2])) if axes[2][k] > bed), reverse=True)
        blocked = None if hull is None else hull.astype(np.float32) - s.clearance
        before = f < 0
        P = support_fill(f, axes, ks, s, t["setback"], t["core"], t["slope"], blocked, relax)
        del blocked
        keel = np.zeros(f.shape, bool)
        width = t["core"] + 2 * h
        for n, k in enumerate(ks):  # the fill only adds outside the solid: inside, the exact field keeps its faces
            layer = f[:, :, k]
            added = (P[:, :, n] < 0) & ~(layer < 0)
            if added.any():
                keel[:, :, k] = added & cp.thin_parts(P[:, :, n], width, h)
            f[:, :, k] = np.where(layer < 0, layer, np.minimum(layer, P[:, :, n]))
        del P
        filled = f < 0
        f = _keels(f, axes, keels, bed, max(0.6, t["core"] / 2))
        keel |= (f < 0) & ~filled
        del filled
        f = np.maximum(f, (bed - Z).astype(np.float32))
        fill_mm3 = float(np.count_nonzero((f < 0) & ~before) * h**3)
        keel_mm3 = float(np.count_nonzero(keel & (f < 0) & ~before) * h**3)
        del keel
        notes, pegged = self.cut_joints(f, axes, piece, joints)
        # cut again every face no peg stands on: a peg sunk 3 mm into a thin piece must not poke out of its other face
        recut = [(k, sg) for k, sg in piece.sides if k not in pegged]
        if recut:
            for sl, F in _figure_chunks(axes, piece.pose):
                g = f[:, :, sl]
                for k, sg in recut:
                    cut = self.plan.cuts[k]
                    g = np.maximum(g, _halfspace(F, cut.n, cut.c, sg).astype(np.float32))
                f[:, :, sl] = g
        f = np.maximum(f, (bed - Z).astype(np.float32))
        del before
        gc.collect()
        m = fd.tetra_mesh(f, axes)
        del f
        info = {"fill_mm3": round(fill_mm3, 1), "keel_mm3": round(keel_mm3, 1), "joints": notes,
                "bits_dropped": dropped, "keels": len(keels), "_bed": bed}
        return m, info

    def cut_joints(self, f: np.ndarray, axes, piece: PlannedPiece, joints: list[dict]) -> tuple[list[str], set]:
        """Into the piece's field f (its print frame, changed in place): each peg it carries added, each socket and
        dowel hole cut, from their exact distance fields; the joints in words, and the cuts it carries a peg on."""
        s = self.s
        h = float(axes[0][1] - axes[0][0])
        notes, pegged = [], set()
        for j in joints:
            if j["kind"] == "glue":
                continue
            mine = j["kind"] == "peg" and j["carrier"] == piece.name
            for a, b, r in _joint_segments(j, socket=not mine, clearance=s.clearance):
                ab = piece.pose.to_print(np.array([a, b]))
                sl = fd.sub_box(axes, ab.min(0) - r - 2 * h, ab.max(0) + r + 2 * h)
                Pj = fd.points(axes, sl)
                cap = fd.capsule_sdf(Pj, ab[0], ab[1], r)
                if j["kind"] == "dowels":  # flat ends
                    axis = ab[1] - ab[0]
                    length = float(np.linalg.norm(axis))
                    axis /= length
                    mid = (ab[0] + ab[1]) / 2
                    cap = np.maximum(cap, np.abs((Pj - mid) @ axis) - length / 2)
                f[sl] = np.minimum(f[sl], cap) if mine else np.maximum(f[sl], -cap)
                del Pj
            if j["kind"] == "dowels":
                notes.append(f"{len(j['spots'])} dowel hole(s) {2 * (j['r'] + s.clearance):.1f} mm on cut {j['cut'] + 1}")
            elif mine:
                notes.append(f"peg {2 * j['r']:.0f} mm{' + key' if 'key' in j else ''} on cut {j['cut'] + 1}")
                pegged.add(j["cut"])
            else:
                notes.append(f"socket on cut {j['cut'] + 1}")
        return notes, pegged

    def loose(self, mask: np.ndarray, t: dict, relax=(), keels=()) -> tuple[Mesh, Mesh, dict]:
        s, pa = self.s, self.plan.axes
        idx = np.nonzero(mask)
        lo = np.array([pa[i][idx[i].min()] for i in range(3)]) - 2.5
        hi = np.array([pa[i][idx[i].max()] for i in range(3)]) + 2.5
        sub_axes = fd.grid(lo, hi, s.step)
        own = _mask_sdf(mask, s.plan_step) - LOOSE_GROW
        mine = _resample(own, pa, fd.points(sub_axes), 1e3)
        f, _ = _largest(np.maximum(fd.distance_field(self.mesh, sub_axes), mine))
        assembled, _ = _one_piece(fd.tetra_mesh(f, sub_axes))
        # lay it flat: of its three main axes, the thinnest pointing up or down, whichever leaves less hanging
        v = assembled.vertices - assembled.vertices.mean(0)
        _, _, vt = np.linalg.svd(v[:: max(1, len(v) // 20000)], full_matrices=False)
        best = None
        for d in (vt[2], -vt[2], vt[1], -vt[1]):
            R = pp.rotation_between(d, (0, 0, -1))
            turned = assembled.transformed(R)
            zmin = turned.vertices[:, 2].min()
            n, area = turned.face_normals()
            lim = -math.sin(math.radians(pp.OVERHANG_DEG))
            cz = turned.triangles()[:, :, 2].mean(1)
            hang = float(area[(n[:, 2] < lim) & (cz > zmin + 1.2)].sum())
            score = hang + 5.0 * float(turned.extents[2])  # lying low first: a flat back then holds it
            if best is None or score < best[0]:
                best = (score, R)
        R = best[1]
        # the field again, turned, on a grid in the print frame
        turned = assembled.transformed(R)
        tlo, thi = turned.bounds
        h = min(s.step, 0.2)
        paxes = fd.grid(tlo - 1.0, thi + 1.0, h)
        Q = fd.points(paxes)
        back = Q @ R  # print frame -> figure frame (R is a rotation, so R.T maps back; Q @ R == (R.T @ q.T).T)
        g = _resample(f, sub_axes, back, 1e3)
        Zp = paxes[2][None, None, :]
        zmin = float(tlo[2])
        # a small curved piece (a crest's tip) may need more than 1.5 mm off its back to rest on 35 mm2; never more
        # than 45% of how thick it lies
        depths = [d for d in (0.4, 0.6, 0.8, 1.0, 1.2, 1.5, 2.0, 2.5, 3.0) if d <= max(1.5, 0.45 * float(thi[2] - tlo[2]))]
        flat = depths[-1]
        for depth in depths:
            k = max(0, int(np.searchsorted(paxes[2], zmin + depth)) - 1)  # the layer under the cut: what surely rests
            if np.count_nonzero(g[:, :, k] < 0) * h * h >= 35.0:
                flat = depth
                break
        g = np.maximum(g, (zmin + flat) - Zp)
        ks = [k for k in range(len(paxes[2])) if paxes[2][k] > zmin + flat]
        before = g < 0
        P = support_fill(g, paxes, sorted(ks, reverse=True), s, t["setback"], t["core"], t["slope"],
                         relax=relax)
        keel = np.zeros(g.shape, bool)
        for n, k in enumerate(sorted(ks, reverse=True)):
            added = (P[:, :, n] < 0) & ~(g[:, :, k] < 0)
            if added.any():
                keel[:, :, k] = added & cp.thin_parts(P[:, :, n], t["core"] + 2 * h, h)
            g[:, :, k] = np.where(g[:, :, k] < 0, g[:, :, k], np.minimum(g[:, :, k], P[:, :, n]))
        filled = g < 0
        g = _keels(g, paxes, keels, zmin + flat, max(0.6, t["core"] / 2))
        keel |= (g < 0) & ~filled
        g = np.maximum(g, (zmin + flat) - Zp)
        fill_mm3 = float(np.count_nonzero((g < 0) & ~before) * h**3)
        keel_mm3 = float(np.count_nonzero(keel & (g < 0) & ~before) * h**3)
        printed, _ = _one_piece(fd.tetra_mesh(g, paxes))
        dz = float(printed.vertices[:, 2].min())
        printed.vertices[:, 2] -= dz
        return printed, assembled, {"fill_mm3": round(fill_mm3, 1), "keel_mm3": round(keel_mm3, 1), "flat_back_mm": flat,
                                    "keels": len(keels), "joints": ["glue where it met the figure"], "_bed": dz}


def _joint_segments(j: dict, socket: bool = False, clearance: float = 0.2) -> list[tuple]:
    """The capsules (start, end, radius; figure frame) a joint adds to its carrier, or with socket=True cuts from the
    other piece (grown by the clearance, 0.3 mm deeper). A peg is sunk 3 mm into its carrier."""
    if j["kind"] == "glue":
        return []
    axis = np.asarray(j["axis"], float)
    if j["kind"] == "dowels":
        return [(np.asarray(p) - axis * j["depth"], np.asarray(p) + axis * j["depth"], j["r"] + clearance) for p in j["spots"]]
    grow, extra = (clearance, clearance + 0.3) if socket else (0.0, 0.0)
    items = [(j["peg"], j["r"], j["h"])] + ([(j["key"], j["key_r"], j["key_h"])] if "key" in j else [])
    return [(np.asarray(p) - axis * 3.0, np.asarray(p) + axis * (hgt - r + extra), r + grow) for p, r, hgt in items]


def plan_joints(b: _Builder) -> list[list[dict]]:
    """The joints on each cut (a list per cut, in the plan's order): one for each region where two pieces meet on it.
    The peg goes on the piece whose face points up in its print (it stands up off the face); when neither does, two
    dowels join them. Worked out on a fine grid in the cut's own frame, the plane at z = 0."""
    p, s = b.plan, b.s
    out = []
    for k, cut in enumerate(p.cuts):
        n = cut.normal
        found = []
        plus = [pc for pc in p.pieces if (k, 1) in pc.sides]
        minus = [pc for pc in p.pieces if (k, -1) in pc.sides]
        for a in plus:
            for bb in minus:
                face_a = float(-n @ np.asarray(a.pose.up))  # how far a's face (looking along -n) points up in its print
                face_b = float(n @ np.asarray(bb.pose.up))
                if max(face_a, face_b) >= FACE_UP:
                    carrier, receiver, sign = (bb, a, 1) if face_b >= face_a else (a, bb, -1)
                    kind = "peg"
                else:
                    carrier, receiver, sign, kind = None, None, 1, "dowels"
                frame = cp.Pose(tuple(sign * n), sign * cut.c, "joint")
                others_up = [q for q in (receiver or a).sides if q[0] != k]
                others_down = [q for q in (carrier or bb).sides if q[0] != k]
                # the shared face, on the coarse grid: the body within 0.5 mm of the plane and inside both pieces
                Pc = b._coarse_points(())
                near = np.abs(Pc @ n - cut.c) <= 0.75
                ok = near.copy()
                for kk, sg in others_up + others_down:
                    c2 = p.cuts[kk]
                    d = Pc @ c2.normal - c2.c
                    ok &= (d >= -0.5) if sg > 0 else (d <= 0.5)
                if not ok.any():
                    continue
                Q = frame.to_print(Pc[ok])
                lo = np.r_[Q[:, :2].min(0) - 4.0, -8.0]
                hi = np.r_[Q[:, :2].max(0) + 4.0, 8.0]
                lo[2] += 0.31 * s.step  # no grid layer on the plane
                axes = fd.grid(lo, hi, s.step)
                turned = b.mesh.transformed(frame.rotation(), shift=(0.0, 0.0, -frame.floor))
                f = fd.distance_field(turned, axes)
                for sl, F in _figure_chunks(axes, frame):
                    g = f[:, :, sl]
                    if b.loose_sdf is not None:
                        g = np.maximum(g, -(_resample(b.loose_sdf, p.axes, F, 1e3) - LOOSE_GROW))
                    above = (axes[2][sl] > 0)[None, None, :]
                    for chosen, side in ((others_up, above), (others_down, ~above)):
                        for kk, sg in chosen:
                            c2 = p.cuts[kk]
                            g = np.where(side, np.maximum(g, _halfspace(F, c2.n, c2.c, sg)), g)
                    f[:, :, sl] = g
                f = f.astype(np.float32)
                for j in joints_at(f, axes, 0.0, kind, s):
                    j = _to_figure(j, frame)
                    j.update(cut=k, pieces=[a.name, bb.name], carrier=carrier.name if carrier else None,
                             axis=[round(float(x), 6) for x in sign * n], level=round(float(cut.c), 3),
                             tilt_deg=cut.tilt_deg)
                    found.append(j)
        out.append(found or [{"kind": "glue", "cut": k, "level": round(float(cut.c), 3),
                              "pieces": sorted({pc.name for pc in plus + minus})}])
    return out


def _to_figure(j: dict, frame: cp.Pose) -> dict:
    """A joint found in a cut's frame, its spots as figure-frame points."""
    j = dict(j)
    point = lambda q: [round(float(x), 4) for x in frame.to_figure(np.array([q[0], q[1], 0.0]))]  # noqa: E731
    for name in ("peg", "key"):
        if name in j:
            j[name] = point(j[name])
    if "spots" in j:
        j["spots"] = [point(q) for q in j["spots"]]
    return j


def touch_up(m: Mesh, check: dict | None, use_gkod: bool, rounds: int = 3, most_mm2: float = 4.0) -> tuple[Mesh, dict | None, int]:
    """Smooths away the few tiny patches GKod's check still says would sag (a sliver or a dimple from the mesher, a
    hundredth of a mm² with a random slope): each round moves only those faces' corners and the corners round them
    to the middle of their neighbours, the bed face kept flat, and checks again. Bigger sagging areas are left to a
    rebuild. Returns the mesh, its check and the rounds used."""
    from scipy.sparse import coo_matrix

    used = 0
    while check and not check["overhang_ok"] and check.get("_sagging") and used < rounds:
        if check["sag_area_mm2"] > most_mm2:
            break
        faces = m.faces[np.asarray(check["_sagging"], np.int64)]
        n = len(m.vertices)
        e = np.concatenate([m.faces[:, [0, 1]], m.faces[:, [1, 2]], m.faces[:, [2, 0]]])
        adj = coo_matrix((np.ones(2 * len(e)), (np.r_[e[:, 0], e[:, 1]], np.r_[e[:, 1], e[:, 0]])), shape=(n, n)).tocsr()
        adj.data[:] = 1.0
        region = np.zeros(n, bool)
        region[faces.ravel()] = True
        for _ in range(2):
            region |= (adj @ region.astype(float)) > 0
        region &= m.vertices[:, 2] > m.vertices[:, 2].min() + 0.05
        deg = np.asarray(adj.sum(1)).ravel()
        v = m.vertices.copy()
        for _ in range(4):
            avg = (adj @ v) / deg[:, None]
            v[region] = 0.5 * v[region] + 0.5 * avg[region]
        m = Mesh(v, m.faces)
        check = _check(m, use_gkod)
        used += 1
    return m, check, used


def _reduce(m: Mesh, target: int) -> Mesh:
    """About target faces (quadric edge collapse, fast-simplification), still one closed solid of the same volume.
    The mesher's faces are many and small, and a collapse sometimes crowds an edge where two thin walls nearly touch
    or pinches off a speck (then the main solid is kept if it holds all but 1% of the volume), so a few nearby targets
    and strengths are tried before every face is kept."""
    if not target or len(m.faces) <= target:
        return m
    try:
        import fast_simplification
    except ImportError:
        return m
    vol = m.volume
    # gentler (a higher target) the further down the list: a crowded edge is likelier the harder it collapses
    for scale, agg in ((1.0, 5), (1.0, 3), (1.25, 5), (1.5, 3), (2.0, 3), (3.0, 3), (4.0, 3), (6.0, 3), (10.0, 3)):
        if target * scale >= len(m.faces):
            break
        pts, tris = fast_simplification.simplify(m.vertices, m.faces.astype(np.int32),
                                                 target_count=int(target * scale), agg=agg)
        out = fd.merge_close(Mesh(np.asarray(pts, np.float64), np.asarray(tris, np.int64)))
        if len(out.faces) and face_components(out).max() > 0:
            # the collapse pinched off a speck (the tip of a keel, a claw): keep the main solid when it is nearly all
            out, _ = _one_piece(out)
        if len(out.faces) and not is_closed(out):
            # corners at one spot joined first (GKod's check joins them too), then sheets sharing an edge split apart
            out = unpinch(fd.merge_close(out, require_closed=False))
        if len(out.faces) and is_closed(out) and abs(out.volume - vol) <= 0.01 * vol:
            return out
    return m


def unpinch(m: Mesh, eps: float = 0.005) -> Mesh:
    """Where a collapse made two sheets of the surface share an edge (four faces on it), each sheet round the corners
    of that edge gets its own copy of the corner, moved eps mm into its own solid, so the surface is closed again
    (GKod's check joins corners only within 0.0001 mm). Kept as it was if that does not close it."""
    V, F = m.vertices, m.faces
    n = np.int64(len(V))
    e = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]])
    key = np.minimum(e[:, 0], e[:, 1]) * n + np.maximum(e[:, 0], e[:, 1])
    uniq, counts = np.unique(key, return_counts=True)
    crowded = uniq[counts > 2]
    if not len(crowded) or len(crowded) > 500:
        return m
    used = dict(zip(uniq.tolist(), counts.tolist()))
    fn, _ = m.face_normals()
    faces = F.copy()
    extra = []
    for v in np.unique(np.concatenate([crowded // n, crowded % n])):
        around = np.flatnonzero((F == v).any(1))
        parent = {int(f): int(f) for f in around}

        def find(a):
            while parent[a] != a:
                parent[a] = parent[parent[a]]
                a = parent[a]
            return a

        by_corner: dict = {}
        for f in around:
            for w in F[f]:
                if w != v and used[int(min(v, w) * n + max(v, w))] == 2:
                    by_corner.setdefault(int(w), []).append(int(f))
        for pair in by_corner.values():
            if len(pair) == 2:
                parent[find(pair[0])] = find(pair[1])
        groups: dict = {}
        for f in around:
            groups.setdefault(find(int(f)), []).append(int(f))
        for g in list(groups.values())[1:]:
            normal = fn[g].sum(0)
            normal /= max(np.linalg.norm(normal), 1e-12)
            extra.append(V[v] - eps * normal)
            idx = len(V) + len(extra) - 1
            for f in g:
                faces[f][faces[f] == v] = idx
    if not extra:
        return m
    out = Mesh(np.concatenate([V, np.asarray(extra)]), faces)
    return out if is_closed(out) else m


def gkod_closed(m: Mesh) -> bool:
    """Closed as GKod reads the piece's STL: corners rounded to 32-bit floats, then those within 0.0001 mm joined (the
    checks' weld). Two corners that close in a fine mesh crowd an edge there, so a mesh closed in memory can fail."""
    if not len(m.faces):
        return False
    rounded = Mesh(m.vertices.astype(np.float32).astype(np.float64), m.faces)
    return fd.closed_surface(fd.merge_close(rounded, tol=1e-4, require_closed=False))


def _good(m: Mesh, target: int, volume: float, slack: float = 1.25, vol_tol: float = 0.02) -> bool:
    """One closed solid as GKod reads it, near target faces, its volume kept."""
    return (len(m.faces) > 0 and len(m.faces) <= slack * target and face_components(m).max() == 0
            and is_closed(m) and gkod_closed(m) and abs(m.volume - volume) <= vol_tol * abs(volume))


def finish(m: Mesh, target: int, s: Settings, recut=None, floor: float | None = None) -> tuple[Mesh, dict]:
    """A built piece as it is delivered: about target faces and one closed solid as GKod reads it. The face reduction
    first; when it cannot get there (a mesher's million faces with thin keels pinch, or corners crowd an edge once
    the STL is read), the piece is rebuilt from its own distance field on a coarser grid (s.rebuild_pitches), its
    joints cut again exactly by recut(field, axes) and its base flattened again at floor, re-meshed and reduced.
    Returns the mesh and what was done: rebuilt_mm (the grid it was rebuilt on, or None), and over_share or open
    when even that could not make it right (the best try is returned)."""
    volume = m.volume
    light = fd.merge_close(_reduce(m, target))
    info: dict = {"faces_built": int(len(m.faces)), "share": int(target), "rebuilt_mm": None}
    if _good(light, target, volume):
        return light, info
    best = light
    lo, hi = m.vertices.min(0), m.vertices.max(0)
    for pitch in s.rebuild_pitches:
        if np.prod(np.ceil((hi - lo) / pitch) + 6) > s.rebuild_points:
            continue
        axes = fd.grid(lo - 2 * pitch - 0.31 * pitch, hi + 2 * pitch, pitch)
        f = fd.distance_field(m, axes)
        if recut is not None:
            recut(f, axes)
        if floor is not None:
            f = np.maximum(f, (floor - axes[2][None, None, :]).astype(np.float32))
        f, _ = _largest(f)
        rebuilt = fd.merge_close(fd.tetra_mesh(f, axes))
        del f
        rebuilt, _ = _one_piece(rebuilt)
        light = fd.merge_close(_reduce(rebuilt, target))
        info["rebuilt_mm"] = pitch
        if _good(light, target, volume, vol_tol=0.03):
            return light, info
        if gkod_closed(light) and (not gkod_closed(best) or len(light.faces) < len(best.faces)):
            best = light
    if not gkod_closed(best):
        info["open"] = True
    if len(best.faces) > 1.25 * target:
        info["over_share"] = True
    return best, info


def shares(sizes: dict, budget: int, least: int, most: int) -> dict:
    """Faces for each piece out of budget, by its size (volume to the 2/3 power, as surface goes), at least least and
    at most most each."""
    weight = {k: max(v, 1.0) ** (2 / 3) for k, v in sizes.items()}
    total = sum(weight.values()) or 1.0
    return {k: int(min(most, max(least, budget * w / total))) for k, w in weight.items()}


def _split(m: Mesh, min_mm3: float = 1.0) -> list[Mesh]:
    """The separate solids of a piece (a piece through two legs is two pieces), largest first, specks left out."""
    labels = face_components(m)
    if labels.max() == 0:
        return [m] if m.volume >= min_mm3 else []
    out = []
    for k in np.unique(labels):
        keep = labels == k
        used = np.unique(m.faces[keep])
        remap = np.full(len(m.vertices), -1, np.int64)
        remap[used] = np.arange(len(used))
        a = Mesh(m.vertices[used], remap[m.faces[keep]])
        if a.volume >= min_mm3:
            out.append(a)
    out.sort(key=lambda a: -a.volume)
    return out


def _pose_text(pc: PlannedPiece, cuts: list[cp.Cut]) -> str:
    pose = pc.pose
    if pose.on == "base":
        return "upright on its base"
    if pose.on == "side":
        u = np.asarray(pose.up)
        k = int(np.argmax(np.abs(u)))
        return f"lying on a side shaved flat ({'-' if u[k] < 0 else '+'}{'xyz'[k]} up)"
    cut = cuts[pose.cut]
    up = np.asarray(pose.up)
    how = "upside down" if up[2] < -0.5 else "upright" if up[2] > 0.5 else "on its side"
    tilt = f", tilted {cut.tilt_deg:g} degrees" if cut.tilt_deg > 0.5 else ""
    return f"{how} on cut {pose.cut + 1}{tilt}"


def make_parts(figure: Mesh, s: Settings | None = None, log=None) -> tuple[list[Piece], dict]:
    """Steps 1-5 on an upright figure (flat base at z = 0). Returns the pieces (each as printed and as assembled)
    and a report: the plan, each piece's checks, keels and what still sags.

    The plan's 1 mm fill can miss what GKod's check finds on the 0.25 mm piece (a claw, a lash). When a piece still
    sags or needs more keel than s.keel_flag of it, the planner is told what that piece really cost and searches again
    (s.replan rounds, while half the budget is left); the new plan is built and the better of the two kept (all
    passing first, then the fewest flagged pieces, then the least keel)."""
    s = s or Settings()
    say = log or (lambda *_: None)
    began = time.monotonic()
    p = plan(figure, s, log=say)
    pieces, report = _build(figure, p, s, say, began)
    history = [_outcome(report)]
    for _ in range(s.replan):
        learned = _learn(p, report, s)
        if not learned or time.monotonic() - began > s.budget_s / 2:
            break
        for key, cost in learned.items():
            i = p.body._info[key]
            i.total += cost - i.cost
            i.cost = cost
        p.body._cands.clear()
        node, info = p.body.search(say)
        if set(node.pieces) == {pc.key for pc in p.pieces}:
            say("replan: the same plan is still the best")
            break
        p2 = _plan_from(p.body, node, info, p.loose, p.axes, p.occ, figure)
        say(f"replan: {len(p2.pieces)} pieces, cuts {[(round(c.c, 1), c.tilt_deg) for c in p2.cuts]}")
        pieces2, report2 = _build(figure, p2, s, say, began)
        history.append(_outcome(report2))
        if _rank(report2) < _rank(report):
            p, pieces, report = p2, pieces2, report2
    report["plans_built"] = history
    report["seconds"] = round(time.monotonic() - began, 1)
    return pieces, report


def _rank(report: dict) -> tuple:
    return (not report["all_pass"], len(report["keel_flagged"]), report["keel_mm3"])


def _outcome(report: dict) -> dict:
    return {"cuts": len(report["plan"]["cuts"]), "pieces": len(report["parts"]), "all_pass": report["all_pass"],
            "keel_mm3": report["keel_mm3"], "keel_flagged": report["keel_flagged"]}


def _learn(p: Plan, report: dict, s: Settings) -> dict:
    """What each planned piece that still sags or is flagged for keels really cost (its built fill and keels, and a
    piece's worth more for each mm2 left sagging), by the planner's key; nothing when every piece is fine."""
    out = {}
    for pc in p.pieces:
        built = [e for e in report["parts"] if e["kind"] == "slab" and (e["name"] == pc.name or
                                                                         e["name"].startswith(pc.name + "-"))]
        if not built:
            continue
        sag = sum(((e.get("check") or {}).get("sag_area_mm2") or 0.0) for e in built)
        failed = not all(_passes(e.get("check"), None) if e.get("check") else True for e in built)
        if not failed and not any(e.get("keel_flag") for e in built):
            continue
        cost = sum(e.get("fill_mm3", 0.0) + s.keel_cost * e.get("keel_mm3", 0.0) for e in built)
        cost += (s.piece_cost + 100.0 * sag) if failed else 0.0
        out[pc.key] = max(cost, pc.cost)
    return out


def _build(figure: Mesh, p: Plan, s: Settings, say, began: float) -> tuple[list[Piece], dict]:
    """Steps 3-5 for a plan: every piece built, checked and rebuilt until it passes; the report."""
    say(f"plan: {len(p.pieces)} pieces, cuts {[(round(c.c, 1), c.tilt_deg) for c in p.cuts]} (level, tilt), "
        f"{len(p.loose)} loose, {time.monotonic() - began:.0f} s")
    b = _Builder(figure, p, s)
    joints = plan_joints(b)
    say(f"joints: {[[j['kind'] for j in cut] for cut in joints]}, {time.monotonic() - began:.0f} s")
    flat_joints = [j for cut in joints for j in cut]
    pieces: list[Piece] = []
    jobs = [("slab", k) for k in range(len(p.pieces))] + [("loose", k) for k in range(len(p.loose))]
    # the plate's faces: the dowels first (small and fixed), the rest shared out by each piece's size
    dowels = [dowel(j["r"], j["length"], step=DOWEL_STEP) for j in flat_joints if j["kind"] == "dowels" for _ in j["spots"]]
    sizes = {("slab", k): pc.volume_mm3 for k, pc in enumerate(p.pieces)}
    sizes.update({("loose", k): float(m.sum()) * s.plan_step**3 for k, m in enumerate(p.loose)})
    face_share = shares(sizes, max(s.plate_faces - sum(len(d.faces) for d in dowels), s.least_share * len(sizes)),
                        s.least_share, s.faces)
    for kind, k in jobs:
        # spots that sagged: all of them get the full fill on the next tries; keels go only under those that still
        # sagged with it
        tried, best, spots, keel_spots = [], None, [], []
        for t in _tries(s):
            if tried and time.monotonic() - began > s.budget_s:
                break
            relax = spots if t["relax"] else []
            keels = _sparse(keel_spots) if t["keels"] else []
            last = tried[-1] if tried else None
            if last and all(last[x] == t[x] for x in ("setback", "core", "slope")) and \
                    len(relax) == last["relax_spots"] and len(keels) == last["keels"]:
                continue  # nothing new to try: the same build again
            if t["keels"] and not keels:
                continue  # nothing still sagging to put a keel under
            if kind == "slab":
                pc = p.pieces[k]
                mine = [j for j in flat_joints if pc.name in j.get("pieces", ())]
                built, info = b.piece(pc, mine, t, relax, keels)
                base = pc.name
                info.update(pose=_pose_text(pc, p.cuts), up=[round(float(x), 4) for x in pc.pose.up],
                            cuts=[k2 + 1 for k2, _ in pc.sides], plan_fill_mm3=pc.fill_mm3, plan_keel_mm3=pc.keel_mm3)
                solids = _split(built)
                del built
            else:
                printed, view, info = b.loose(p.loose[k], t, relax, keels)
                base = f"loose{k + 1}"
                info.update(pose="laid flat on a flattened back")
                solids = [printed]
            bed = info.pop("_bed")
            done, fresh = [], []
            whole_volume = sum(float(m.volume) for m in solids) or 1.0
            for n_solid in range(len(solids)):
                solid = solids[n_solid]
                target = max(s.least_share, int(face_share[(kind, k)] * float(solid.volume) / whole_volume))
                recut = (lambda f, ax, pc=p.pieces[k], mine=mine: b.cut_joints(f, ax, pc, mine)) if kind == "slab" else None
                light, how = finish(solid, target, s, recut, float(solid.vertices[:, 2].min()))
                solids[n_solid] = None  # let the heavy mesh go
                del solid
                if kind == "slab":
                    dz = float(light.vertices[:, 2].min())
                    q = Mesh(light.vertices - np.array([0.0, 0.0, dz]), light.faces)
                else:
                    q, dz = light, bed
                q.vertices[:, 2] = np.maximum(q.vertices[:, 2], 0.0)  # the reduction may nudge a base corner under the bed
                check = _check(q, s.use_gkod)
                q, check, smoothed = touch_up(q, check, s.use_gkod)
                info["touch_up_rounds"] = info.get("touch_up_rounds", 0) + smoothed
                a = Mesh(p.pieces[k].pose.to_figure(q.vertices + np.array([0.0, 0.0, dz])), q.faces.copy()) \
                    if kind == "slab" else view
                fresh += _sag_spots(q, check, dz)
                done.append((q, a, check, _passes(check, q) and not how.get("open"), dz, how))
            spots += [x for x in fresh if x not in spots]
            if not t["setback"] or t["keels"]:  # what still sags with the full fill gets keels
                keel_spots += [x for x in fresh if x not in keel_spots]
            ok = all(d[3] for d in done)
            sag = round(sum((d[2] or {}).get("sag_area_mm2") or 0.0 for d in done), 1) if s.use_gkod else None
            tried.append({**t, "relax_spots": len(relax), "keels": len(keels), "sag_mm2": sag, "ok": ok})
            say(f"{base}: try {len(tried)} {t} -> ok {ok}, sag {sag} mm2, keel {info.get('keel_mm3')} mm3, "
                f"{time.monotonic() - began:.0f} s")
            rank = (not ok, sag or 0.0)
            if best is None or rank < best[0]:
                best = (rank, done, info)
            if ok:
                break
        _, done, info = best
        if kind == "slab":
            b._fields.pop(p.pieces[k].name, None)
        whole = sum(float(d[0].volume) for d in done) or 1.0
        for n, (q, a, check, _, dz, how) in enumerate(done):
            name = base if len(done) == 1 else f"{base}-{'abcdefghij'[n] if n < 10 else n}"
            share = float(q.volume) / whole
            keel_mm3 = round(info.get("keel_mm3", 0.0) * share, 1)
            entry = dict(info, tries=tried, check=_public(check), size_mm=[round(float(x), 1) for x in q.extents],
                         closed=is_closed(q) and gkod_closed(q), faces=int(len(q.faces)), finish=how,
                         volume_mm3=round(float(q.volume), 1),
                         keel_mm3=keel_mm3, fill_mm3=round(info.get("fill_mm3", 0.0) * share, 1),
                         keel_share=round(keel_mm3 / max(float(q.volume), 1e-9), 4))
            entry["keel_flag"] = entry["keel_share"] > s.keel_flag
            if kind == "slab":
                pc = p.pieces[k]
                # how the printed piece goes back into the figure: figure = (printed + (0, 0, lift)) @ rotation
                entry["to_figure"] = {"rotation": np.round(pc.pose.rotation(), 6).tolist(),
                                      "lift": round(float(pc.pose.floor + dz), 4)}
            pieces.append(Piece(name, kind, q, _reduce(a, min(s.view_faces, len(q.faces))), entry))
    for m in dowels:
        check = _check(m, s.use_gkod)
        pieces.append(Piece(f"dowel{sum(pc.kind == 'dowel' for pc in pieces) + 1}", "dowel", m, None,
                            {"pose": "standing on its end", "check": _public(check), "closed": is_closed(m) and gkod_closed(m),
                             "size_mm": [round(float(x), 1) for x in m.extents], "faces": int(len(m.faces)),
                             "keel_mm3": 0.0, "keel_share": 0.0, "keel_flag": False}))
    body_parts = [pc for pc in pieces if pc.kind != "dowel"]
    report = {
        "mode": "parts",
        "plan": {"cuts": [{"cut": k + 1, "level_mm": round(c.c, 2), "normal": [round(float(x), 4) for x in c.n],
                           "tilt_deg": c.tilt_deg, "kind": c.kind, **{q: p.seams[k][q] for q in
                           ("seam_mm", "area_mm2", "regions", "room_mm", "crease", "neck", "folded", "contact",
                            "face_mm", "face_smooth_mm", "through_face")}} for k, c in enumerate(p.cuts)],
                 "cuts_mm": [round(c.c, 2) for c in p.cuts],
                 "upside_down": [pc.name for pc in p.pieces if pc.upside_down],
                 "pieces": [{"name": pc.name, "pose": _pose_text(pc, p.cuts), "volume_mm3": pc.volume_mm3,
                             "fill_mm3": pc.fill_mm3, "keel_mm3": pc.keel_mm3, "cost": pc.cost} for pc in p.pieces],
                 "loose_parts": len(p.loose), "cost": round(p.cost, 1), "face": p.face, "contacts": p.contacts,
                 "seams_through_face": sum(bool(sm["through_face"]) for sm in p.seams),
                 **{q: p.info[q] for q in ("start_cost", "best_level_cost", "best_level_cuts", "fill_passes",
                                           "normals_tried") if q in p.info}},
        "joints": joints,
        "settings": {k: getattr(s, k) for k in ("step", "plan_step", "search_step", "slope", "setback", "core",
                                                 "clearance", "piece_cost", "seam_cost", "keel_cost", "face_cost",
                                                 "max_pieces", "tilts")},
        "parts": [{"name": pc.name, "kind": pc.kind, **pc.info} for pc in pieces],
        "keel_mm3": round(sum(pc.info.get("keel_mm3", 0.0) for pc in body_parts), 1),
        "keel_flagged": [pc.name for pc in body_parts if pc.info.get("keel_flag")],
    }
    left = [pc for pc in pieces if not _passes(pc.info.get("check"), pc.mesh)]
    report["still_sagging"] = [{"name": pc.name, "sag_area_mm2": (pc.info.get("check") or {}).get("sag_area_mm2"),
                                "detail": (pc.info.get("check") or {}).get("overhang_detail")} for pc in left]
    # the plate's weight, and any piece that could not be made one closed solid at its share of the faces
    report["plate_faces"] = int(sum(len(pc.mesh.faces) for pc in pieces))
    report["shares"] = {_job_name(p, key): int(n) for key, n in face_share.items()}
    report["rebuilt"] = {pc.name: pc.info["finish"]["rebuilt_mm"] for pc in pieces
                         if (pc.info.get("finish") or {}).get("rebuilt_mm")}
    report["over_share"] = [pc.name for pc in pieces if (pc.info.get("finish") or {}).get("over_share")]
    report["open"] = [pc.name for pc in pieces if not pc.info.get("closed")]
    report["all_pass"] = not left and not report["open"]
    return pieces, report


def _job_name(p: Plan, key: tuple) -> str:
    kind, k = key
    return p.pieces[k].name if kind == "slab" else f"loose{k + 1}"


def layout(pieces: list[Piece], s: Settings | None = None, gap: float = 6.0,
           margin: float = 5.0) -> tuple[list[list[Mesh]], list[list[str]]]:
    """All pieces on as few beds as fit (one, for any figure the default height makes), shelf by shelf, keeping
    margin mm clear of the bed's edges."""
    from .decompose import plate_layout

    s = s or Settings()
    meshes = [pc.mesh for pc in pieces]
    usable = (s.bed[0] - 2 * margin, s.bed[1] - 2 * margin, s.bed[2])
    plates = plate_layout(meshes, bed=usable, gap=gap)
    # plate_layout keeps no names: match them back by face count and size
    names, pool = [], list(range(len(pieces)))
    for plate in plates:
        row = []
        for m in plate:
            k = next(i for i in pool if len(pieces[i].mesh.faces) == len(m.faces)
                     and np.allclose(pieces[i].mesh.extents, m.extents, atol=1e-6))
            pool.remove(k)
            row.append(pieces[k].name)
        names.append(row)
    return plates, names


def exploded(pieces: list[Piece], gap: float = 12.0) -> Mesh:
    """The figure put together with each piece moved gap mm straight out from the figure's middle (loose parts out
    sideways), to see the seams."""
    moved = []
    whole = concatenate([pc.assembled for pc in pieces if pc.assembled is not None])
    mid = whole.vertices.mean(0)
    for pc in pieces:
        if pc.assembled is None:
            continue
        away = pc.assembled.vertices.mean(0) - mid
        if pc.kind != "slab":
            away[2] = 0.0
        norm = np.linalg.norm(away)
        moved.append(pc.assembled.transformed(shift=away / norm * gap if norm > 1e-9 else (gap, 0, 0)))
    return concatenate(moved)
