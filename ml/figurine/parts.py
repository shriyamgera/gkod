"""Support-free parts: cuts an upright figurine into a few pieces that each print with no supports at all, the way the
hand-made Chromi set was planned, but for any figure.

  1. The figure becomes a coarse voxel grid (0.5 mm). Free thin parts that hang (an earring ring, a pendant) are
     found by opening the solid with a 2 mm ball: thin bits that touch the rest only at their top and hang below it
     become loose pieces, printed lying flat and glued back.
  2. Every horizontal level where a seam could go is scored: one section with room for a joint, a short outline (a
     narrow neck) and a crease (the surface sticks out above and below, as at a mouth line) hide a seam best.
  3. For any slab between two levels, the fill it needs is worked out both ways up: upright on its lower face, or
     upside down on its upper cut face (a jaw prints upside down so the chin's underside faces up). The fill is the
     least solid that holds every layer up from the one below at 40 degrees from vertical and never thins below a
     1.2 mm keel, so nothing starts in mid-air. Dynamic programming then picks the levels and the ways up with the
     least fill, counting each extra piece and each seam as a cost.
  4. Each piece is built as a signed distance field on a fine grid (0.25 mm, exact near the surface): cut flat,
     filled where it needs it (the fill's edge set back 1.5 mm under a brim, since GKod's check lets a lip reach 5 mm
     from what holds it), joined to its neighbour by a round peg and a small key sized to the cut face with 0.2 mm
     clearance (or two dowels when both pieces stand on the same face), and re-meshed closed (field.tetra_mesh).
  5. GKod's own check decides. A piece that still sags is rebuilt with a smaller set-back, then none, then wider
     keels and a gentler slope, until it passes or the budget runs out; what still sags is reported.
  6. All pieces are laid out on one 220 x 220 plate.

make_parts() is the whole job; plan() is steps 1-3 alone."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field, replace

import numpy as np
from scipy import ndimage as ndi
from scipy.ndimage import distance_transform_edt as edt

from . import field as fd
from . import gkodcheck
from . import printprep as pp
from .meshops import Mesh, concatenate, face_components, is_closed

_EIGHT = np.ones((3, 3), bool)
# mm a loose part's coarse voxel outline is grown by, so its surface comes from the exact field everywhere but where
# it joined the figure (the glue face); the figure loses the same shell there
LOOSE_GROW = 0.75


@dataclass
class Settings:
    plan_step: float = 0.5  # mm, the coarse grid the plan is made on
    step: float = 0.25  # mm, the fine grid the pieces are built on
    slope: float = 0.85  # a fill shrinks this much per mm going down: 40 degrees from vertical, 5 under GKod's 45
    setback: float = 1.5  # mm the fill's edge stays back from an overhang's edge (GKod's check: a lip may reach 5 mm)
    core: float = 1.2  # mm, the thinnest a fill keel gets, so it carries on down instead of ending in mid-air
    clearance: float = 0.2  # mm all round in every socket
    wall: float = 1.2  # mm of solid kept round a peg or a socket
    max_pieces: int = 4  # slabs of the main body
    fill_face: float = 2.0  # a fill's cost is its volume plus this many mm times its outside area (a thin keel shows)
    piece_cost: float = 600.0  # mm3 of fill one more piece is worth
    seam_cost: float = 6.0  # mm3 of fill one mm of seam is worth (a crease or a neck halves it)
    min_slab: float = 4.0  # mm, the thinnest slab
    cut_every: float = 1.0  # mm between the levels tried
    stray_mm2: float = 2.0  # a level is not cut if it also crosses other bits bigger than this
    thin: float = 2.0  # mm, ball radius that finds thin parts (thinner than 4 mm)
    loose_min_mm3: float = 15.0  # thin hanging parts smaller than this stay on (keels hold them)
    faces: int = 150_000  # each piece is brought down to about this many faces (a 7.5 MB STL)
    view_faces: int = 60_000  # and its copy in the assembled view to this many
    tries: int = 4  # builds per piece at most
    budget_s: float = 1800.0  # seconds for all builds; later pieces get one try once it is spent
    bed: tuple = pp.KOBRA_2_NEO_BED
    use_gkod: bool = True


# ---------------------------------------------------------------- the plan


@dataclass
class Slab:
    lo: float  # mm, the level of its lower face (0 = the bed)
    hi: float  # mm, the level of its upper face (the figure's top for the top slab)
    flip: bool  # printed upside down, on its upper (cut) face
    fill_mm3: float = 0.0  # fill the plan expects
    name: str = ""


@dataclass
class Plan:
    slabs: list[Slab]
    loose: list[np.ndarray]  # boolean masks on the coarse grid, one per loose part
    axes: list[np.ndarray]  # the coarse grid
    occ: np.ndarray  # the body on the coarse grid (loose parts taken out)
    levels: dict  # every level scored: boundary index -> info
    cost: float
    info: dict = field(default_factory=dict)


def _coarse_axes(mesh: Mesh, h: float) -> list[np.ndarray]:
    lo, hi = mesh.bounds
    xs = np.arange(lo[0] - 2 * h, hi[0] + 2 * h, h)
    ys = np.arange(lo[1] - 2 * h, hi[1] + 2 * h, h)
    zs = h / 2 + h * np.arange(int(math.ceil(hi[2] / h)))  # layer k covers k*h to (k+1)*h; level b is b*h
    return [xs, ys, zs]


def _layer_sd(occ2: np.ndarray, h: float) -> np.ndarray:
    if not occ2.any():
        return np.full(occ2.shape, 1e3, np.float32)
    return (np.where(occ2, -(edt(occ2) - 0.5), edt(~occ2) - 0.5) * h).astype(np.float32)


def shrink(D: np.ndarray, amount: float, core: float, exact: bool = False) -> np.ndarray:
    """What the layer below must hold so the region D < 0 is held up: the region shrunk by amount, but no part of it
    thinner than core (a part already thinner keeps its width), so a keel carries on down rather than ending in the air.
    D is a 2D signed distance; so is the result. exact: points outside take their nearest part's amount (smooth
    outlines for meshing), else the full amount (enough for counting)."""
    inside = D < 0
    if not inside.any():
        return D + amount
    lab, n = ndi.label(inside, structure=_EIGHT)
    deepest = ndi.minimum(D, lab, np.arange(1, n + 1))
    per = np.clip(-np.asarray(deepest, np.float32) - core / 2, 0, None).astype(np.float32)
    if exact:
        if n == 1:
            limit = per[0]
        else:
            _, (ii, jj) = edt(~inside, return_indices=True)
            limit = per[lab[ii, jj] - 1]
    else:
        limit = np.full(D.shape, np.inf, np.float32)
        limit[inside] = per[lab[inside] - 1]
    return D + np.minimum(limit, amount)


def _profile(sd: np.ndarray, occ: np.ndarray, start: int, stop: int, way: int, h: float, s: Settings) -> np.ndarray:
    """The fill's cost per layer (mm3: its volume plus s.fill_face times its outside area) for a slab printed with
    layer `start` on top, going `way` (-1 down, +1 up) to `stop`."""
    cost = np.zeros(sd.shape[2])
    D = None
    for k in range(start, stop, way):
        cur = sd[:, :, k]
        D = cur if D is None else np.minimum(cur, shrink(D, s.slope * h, s.core))
        solid = D < 0
        fill = solid & ~occ[:, :, k]
        if fill.any():
            shows = fill & ~ndi.binary_erosion(solid)
            cost[k] = np.count_nonzero(fill) * h**3 + s.fill_face * np.count_nonzero(shows) * h * h
    return cost


def find_loose(occ: np.ndarray, h: float, s: Settings) -> list[np.ndarray]:
    """Thin parts that hang free: thinner than 2 * s.thin, touching the rest only near their own top (a ring through
    an ear lobe, a pendant), hanging at least 4 mm below that, off the bed and small. Lash bars, a brim's edge or a
    necklace lying on the chest stay on: they touch along their side or most of their length."""
    total = occ.sum()
    r = s.thin / h
    core = edt(occ) > r
    opened = (edt(~core) <= r + 1) & occ  # one step of slack, so the skin of a thick part never counts as thin
    thin = occ & ~opened
    lab, n = ndi.label(thin)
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
        thick = opened[pad]
        touch = comp & ndi.binary_dilation(thick)
        edge = comp & ~ndi.binary_erosion(comp)
        if not touch.any() or not edge.any():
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


def _levels(occ: np.ndarray, sd: np.ndarray, h: float, s: Settings) -> dict:
    """Every level a seam could go at: each separate region it crosses has room for a joint, and the bits too small
    for one add up to under s.stray_mm2. With the outline length and the share of it in a crease or neck."""
    nz = occ.shape[2]
    lo_b = int(math.ceil(s.min_slab / h))
    every = max(1, int(round(s.cut_every / h)))
    d = max(1, int(round(2.0 / h)))
    out = {}
    for b in range(lo_b, nz - lo_b + 1, every):
        sec = occ[:, :, b - 1] & occ[:, :, b]
        if not sec.any():
            continue
        lab, big, rest = _big_parts(sec, h, s.stray_mm2)
        if not big or rest > s.stray_mm2:
            continue
        rooms = [float(edt(lab == i).max() * h - h / 2) for i in big]
        if min(rooms) < 1.0 + s.clearance + s.wall:
            continue
        m = np.isin(lab, big)
        rim = m & ~ndi.binary_erosion(m)
        perimeter = float(rim.sum() * h)
        crease = 0.0
        if b - 1 - d >= 0 and b + d < nz:
            crease = float(np.mean((sd[:, :, b - 1 - d][rim] <= -0.5) & (sd[:, :, b + d][rim] <= -0.5)))
        out[b] = {"level_mm": round(b * h, 2), "area_mm2": round(float(m.sum() * h * h), 1),
                  "room_mm": round(min(rooms), 2), "regions": len(big), "seam_mm": round(perimeter, 1),
                  "crease": round(crease, 2), "cost": s.seam_cost * perimeter * (1 - 0.5 * crease)}
    return out


def plan(mesh: Mesh, s: Settings | None = None) -> Plan:
    """Steps 1-3: loose parts, the levels to cut at and which way up each slab prints. The mesh stands upright with
    its flat base at z = 0."""
    s = s or Settings()
    h = s.plan_step
    axes = _coarse_axes(mesh, h)
    occ = fd.occupancy(mesh, axes)
    loose = find_loose(occ, h, s)
    for m in loose:
        occ &= ~m
    nz = occ.shape[2]
    sd = np.stack([_layer_sd(occ[:, :, k], h) for k in range(nz)], axis=2)
    levels = _levels(occ, sd, h, s)
    # separate regions per layer, so a slab through two legs counts as two pieces
    regions = np.array([max(1, len(_big_parts(occ[:, :, k], h, s.stray_mm2)[1])) for k in range(nz)])
    bounds = [0, *sorted(levels), nz]
    nb = len(bounds)
    down = {}
    for j in bounds[1:]:
        down[j] = np.concatenate([[0], np.cumsum(_profile(sd, occ, j - 1, -1, -1, h, s))])
    up = {}
    for i in bounds[:-1]:
        up[i] = np.concatenate([[0], np.cumsum(_profile(sd, occ, i, nz, 1, h, s))])
    min_layers = int(math.ceil(s.min_slab / h))

    def slab_cost(ix, jx):
        i, j = bounds[ix], bounds[jx]
        upright = down[j][j] - down[j][i]
        flipped = up[i][j] - up[i][i] if jx < nb - 1 else math.inf
        # how many pieces it falls into: the fewest separate regions on three layers through it
        count = int(min(regions[min(nz - 1, i + int(q * (j - i)))] for q in (0.25, 0.5, 0.75)))
        return (flipped, True, count) if flipped < upright else (upright, False, count)

    INF = math.inf
    best = [[(INF, None)] * nb for _ in range(s.max_pieces + 1)]
    best[0][0] = (0.0, None)
    for n in range(1, s.max_pieces + 1):
        for jx in range(1, nb):
            for ix in range(0, jx):
                prev = best[n - 1][ix][0]
                if prev == INF or bounds[jx] - bounds[ix] < min_layers:
                    continue
                fill, flip, count = slab_cost(ix, jx)
                c = prev + fill + s.piece_cost * count + (levels[bounds[ix]]["cost"] if ix else 0.0)
                if c < best[n][jx][0]:
                    best[n][jx] = (c, (ix, flip, fill))
    n_best = min(range(1, s.max_pieces + 1), key=lambda n: best[n][nb - 1][0])
    slabs, jx, n = [], nb - 1, n_best
    while jx:
        _, (ix, flip, fill) = best[n][jx]
        slabs.append(Slab(bounds[ix] * h, min(bounds[jx] * h, float(mesh.bounds[1][2])), flip, round(fill, 1)))
        jx, n = ix, n - 1
    slabs.reverse()
    whole_upright = down[nz][nz]
    info = {"levels_tried": len(levels), "pieces_by_count": {n: round(best[n][nb - 1][0], 1) for n in range(1, s.max_pieces + 1)
                                                             if best[n][nb - 1][0] < INF},
            "fill_score_one_piece_upright": round(whole_upright, 1)}
    return Plan(slabs, loose, axes, occ, levels, best[n_best][nb - 1][0], info)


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
        cur = fd.layer_sdf(f[:, :, k], step, up=2)
        D = cur if D is None else np.minimum(cur, shrink(D, slope * step, core, exact=True))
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
        out[:, :, n] = shrink(D, amount, core, exact=True) if setback > 0 else D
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
    the field on layer k (an array works too)."""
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


def _joint_field(P: np.ndarray, j: dict, sign: int, grow: float = 0.0, extra: float = 0.0) -> np.ndarray:
    """A peg (and key) standing on the cut at j['level'], pointing up (sign +1) or down (-1): its field, grown by grow
    and longer by extra (a socket is the peg grown by the clearance and 0.3 mm deeper)."""
    z = j["level"]
    out = None
    items = [(j["peg"], j["r"], j["h"])]
    if "key" in j:
        items.append((j["key"], j["key_r"], j["key_h"]))
    for (x, y), r, hgt in items:
        a = (x, y, z - sign * 3.0)
        b = (x, y, z + sign * (hgt - r + extra))
        e = fd.capsule_sdf(P, a, b, r + grow)
        out = e if out is None else np.minimum(out, e)
    return out


def _dowel_holes(P: np.ndarray, j: dict, grow: float) -> np.ndarray:
    z, d = j["level"], j["depth"]
    out = None
    for x, y in j["spots"]:
        e = fd.capsule_sdf(P, (x, y, z - d), (x, y, z + d), j["r"] + grow)
        e = np.maximum(e, np.maximum(z - d - P[..., 2], P[..., 2] - (z + d)))  # flat ends
        out = e if out is None else np.minimum(out, e)
    return out


def _joint_box(axes, j: dict):
    """The part of the grid a joint can touch."""
    spots = [j["peg"]] + ([j["key"]] if "key" in j else []) if "peg" in j else j["spots"]
    xy = np.array(spots, float)
    reach = 4.0 + 2 * j["r"] + 1.0
    lo = (*(xy.min(0) - j["r"] - 1.0), j["level"] - reach)
    hi = (*(xy.max(0) + j["r"] + 1.0), j["level"] + reach)
    return fd.sub_box(axes, lo, hi)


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
    kind: str  # "slab", "loose" or "dowel"
    mesh: Mesh  # as printed: on the bed at z = 0
    assembled: Mesh | None  # where it sits in the figure
    info: dict = field(default_factory=dict)


# GKod's check (Node) needs about 1 GB per million faces; a piece the reduction could not bring under this is reported
# unchecked rather than run past the memory the Mac can spare
CHECK_MAX_FACES = 1_500_000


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


def _sag_spots(m: Mesh, check: dict | None, frame, limit: int = 400) -> list[tuple]:
    """Where the faces GKod's check says would sag are, in the frame the piece was built in, one spot per 0.5 mm."""
    if not check or not check.get("_sagging"):
        return []
    c = m.triangles()[np.asarray(check["_sagging"], np.int64)].mean(1)
    sgn, off = frame
    c = np.stack([c[:, 0], sgn * c[:, 1], sgn * (c[:, 2] - off)], 1)
    c = np.unique(np.round(c / 0.5) * 0.5, axis=0)
    if len(c) > limit:
        c = c[np.linspace(0, len(c) - 1, limit).astype(int)]
    return [tuple(map(float, q)) for q in c]


def _keels(f: np.ndarray, axes, spots, way: int, floor: float, r: float) -> np.ndarray:
    """A thin round keel under each spot, straight down in the print (way -1: towards lower z on this grid, +1 higher)
    to the first solid under it or to the bed at floor; its top end sinks 0.6 mm into the solid over the spot."""
    if not spots:
        return f
    h = axes[0][1] - axes[0][0]
    inside = f < 0
    for x, y, z in spots:
        i = int(np.clip(round((x - axes[0][0]) / h), 0, len(axes[0]) - 1))
        j = int(np.clip(round((y - axes[1][0]) / h), 0, len(axes[1]) - 1))
        k = int(np.clip(np.searchsorted(axes[2], z), 0, len(axes[2]) - 1))
        end = floor
        kk = k + 3 * way
        while 0 <= kk < len(axes[2]) and (axes[2][kk] - floor) * -way > 0:
            if inside[i, j, kk]:
                end = float(axes[2][kk])
                break
            kk += way
        a, b = np.array([x, y, z - way * 0.6]), np.array([x, y, end + way * 0.3])
        sl = fd.sub_box(axes, np.minimum(a, b) - r - 2 * h, np.maximum(a, b) + r + 2 * h)
        f[sl] = np.minimum(f[sl], fd.capsule_sdf(fd.points(axes, sl), a, b, r))
    return f


def _passes(check: dict | None, m: Mesh) -> bool:
    if check is None:
        return is_closed(m) and pp.steep_area(m) < 1.0
    return bool(check["closed"] and check["fits"] and check["flat"] and check["overhang_ok"])


def _tries(s: Settings) -> list[dict]:
    """The remedies, in order, for a piece that still sags (the spots that sagged are gathered over the tries): the
    full fill near those spots, then also thin keels under them, then no set-back anywhere with wider keels and a
    gentler slope."""
    seq = [dict(setback=s.setback, core=s.core, slope=s.slope, relax=False, keels=False),
           dict(setback=s.setback, core=s.core, slope=s.slope, relax=True, keels=False),
           dict(setback=s.setback, core=s.core, slope=s.slope, relax=True, keels=True),
           dict(setback=0.0, core=max(2.0, s.core), slope=0.7, relax=False, keels=True)]
    return seq[: max(1, s.tries)]


class _Builder:
    def __init__(self, mesh: Mesh, p: Plan, s: Settings):
        self.s, self.plan, self.mesh = s, p, mesh
        h = s.step
        lo, hi = mesh.bounds
        margin = 3 * h + 1.0
        lo_g = lo - margin
        lo_g[2] = -2 * h + 0.31 * h  # no grid layer lies on a cut level (they are whole multiples of the plan step)
        self.axes = fd.grid(lo_g, hi + margin, h)
        self.F = fd.distance_field(mesh, self.axes)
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

    def _sub(self, lo, hi):
        return fd.sub_box(self.axes, lo, hi)

    def _loose_here(self, sl, which=None) -> np.ndarray | None:
        """The loose parts' field (or their hulls') on a box of the fine grid, a few layers at a time (None if there
        are none)."""
        src = self.loose_sdf if which is None else which
        if src is None:
            return None
        zs = range(sl[2].start, sl[2].stop)
        out = np.empty((sl[0].stop - sl[0].start, sl[1].stop - sl[1].start, len(zs)), np.float32)
        for k0 in range(0, len(zs), 16):
            part = (sl[0], sl[1], slice(sl[2].start + k0, min(sl[2].stop, sl[2].start + k0 + 16)))
            out[:, :, k0 : k0 + 16] = _resample(src, self.plan.axes, fd.points(self.axes, part), 1e3)
        return out

    def body_layer(self, k: int) -> np.ndarray:
        """One layer of the fine field with the loose parts taken out."""
        layer = self.F[:, :, k]
        if self.loose_sdf is None:
            return layer
        sl = (slice(0, layer.shape[0]), slice(0, layer.shape[1]), slice(k, k + 1))
        return np.maximum(layer, LOOSE_GROW - self._loose_here(sl)[:, :, 0])

    def slab(self, slab: Slab, below: list[dict], above: list[dict], t: dict, relax=(), keels=()) -> tuple[Mesh, Mesh, dict]:
        s, ax = self.s, self.axes
        bb = self.plan.occ[:, :, int(slab.lo / s.plan_step) : int(math.ceil(slab.hi / s.plan_step))]
        cols = np.nonzero(bb.any(2))
        pa = self.plan.axes
        x0, x1 = pa[0][cols[0].min()] - 2.5, pa[0][cols[0].max()] + 2.5
        y0, y1 = pa[1][cols[1].min()] - 2.5, pa[1][cols[1].max()] + 2.5
        pad_lo = 7.0 if any(j["kind"] == "peg-down" for j in below) else 1.0
        pad_hi = 7.0 if any(j["kind"] == "peg" for j in above) else 1.0
        sl = self._sub((x0, y0, slab.lo - pad_lo), (x1, y1, slab.hi + pad_hi))
        sub_axes = [ax[i][sl[i]] for i in range(3)]
        f = self.F[sl].copy()
        Z = sub_axes[2][None, None, :]
        top = slab.hi >= float(self.mesh.bounds[1][2]) - 1e-6

        def planes(g):
            g = np.maximum(g, slab.lo - Z)
            return g if top else np.maximum(g, Z - slab.hi)

        f = planes(f)
        loose = self._loose_here(sl)
        if loose is not None:
            loose -= LOOSE_GROW
            f = np.maximum(f, -loose)
        f, dropped = _largest(f)
        # the layers inside the slab, the print's top first: its highest layer upright, its lowest upside down
        ks = sorted((k for k in range(len(sub_axes[2])) if slab.lo < sub_axes[2][k] < slab.hi), reverse=not slab.flip)
        blocked = None if loose is None else self._loose_here(sl, self.hull_sdf) - s.clearance
        before = f.copy()
        P = support_fill(f, sub_axes, ks, s, t["setback"], t["core"], t["slope"], blocked, relax)
        for n, k in enumerate(ks):  # the fill only adds outside the solid: inside, the exact field keeps its faces
            f[:, :, k] = np.where(f[:, :, k] < 0, f[:, :, k], np.minimum(f[:, :, k], P[:, :, n]))
        f = _keels(f, sub_axes, keels, 1 if slab.flip else -1, slab.hi if slab.flip else slab.lo, max(0.6, t["core"] / 2))
        f = planes(f)
        fill_mm3 = float(np.count_nonzero((f < 0) & ~(before < 0)) * s.step**3)
        del before, P
        joints = []
        for j, side in [(j, "below") for j in below] + [(j, "above") for j in above]:
            if j["kind"] == "glue":
                continue
            mine = (j["kind"] == "peg" and side == "above") or (j["kind"] == "peg-down" and side == "below")
            sign = 1 if j["kind"] == "peg" else -1
            jl = _joint_box(sub_axes, j)  # only the grid round the joint, to keep memory small
            Pj = fd.points(sub_axes, jl)
            if j["kind"] == "dowels":
                f[jl] = np.maximum(f[jl], -_dowel_holes(Pj, j, s.clearance))
                joints.append(f"{len(j['spots'])} dowel hole(s) {2 * (j['r'] + s.clearance):.1f} mm at {j['level']:g} mm")
            elif mine:
                f[jl] = np.minimum(f[jl], _joint_field(Pj, j, sign))
                joints.append(f"peg {2 * j['r']:.0f} mm{' + key' if 'key' in j else ''} at {j['level']:g} mm")
            else:
                f[jl] = np.maximum(f[jl], -_joint_field(Pj, j, sign, s.clearance, s.clearance + 0.3))
                joints.append(f"socket at {j['level']:g} mm")
            del Pj
        # cut again every face no peg stands on: a peg sunk 3 mm into a thin slab must not poke out of its other face
        if not any(j["kind"] == "peg-down" for j in below):
            f = np.maximum(f, slab.lo - Z)
        if not top and not any(j["kind"] == "peg" for j in above):
            f = np.maximum(f, Z - slab.hi)
        m = fd.tetra_mesh(f, sub_axes)
        del f
        # as printed: upside down is a half turn about x (y and z change sign), which keeps the winding; the mesh is
        # turned only once it is light (make_parts), so a multi-million-face copy is never held twice
        sgn = -1.0 if slab.flip else 1.0
        off = slab.hi if slab.flip else -slab.lo
        info = {"fill_mm3": round(fill_mm3, 1), "joints": joints, "bits_dropped": dropped, "keels": len(keels),
                "_frame": (sgn, off)}
        return m, info

    def loose(self, mask: np.ndarray, t: dict, relax=(), keels=()) -> tuple[Mesh, Mesh, dict]:
        s, ax, pa = self.s, self.axes, self.plan.axes
        idx = np.nonzero(mask)
        lo = np.array([pa[i][idx[i].min()] for i in range(3)]) - 2.5
        hi = np.array([pa[i][idx[i].max()] for i in range(3)]) + 2.5
        sl = self._sub(lo, hi)
        sub_axes = [ax[i][sl[i]] for i in range(3)]
        own = _mask_sdf(mask, s.plan_step) - LOOSE_GROW
        mine = _resample(own, pa, fd.points(ax, sl), 1e3)
        f, _ = _largest(np.maximum(self.F[sl], mine))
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
        flat = 1.5
        for depth in (0.4, 0.6, 0.8, 1.0, 1.2, 1.5):
            k = max(0, int(np.searchsorted(paxes[2], zmin + depth)) - 1)  # the layer under the cut: what surely rests
            if np.count_nonzero(g[:, :, k] < 0) * h * h >= 35.0:
                flat = depth
                break
        g = np.maximum(g, (zmin + flat) - Zp)
        ks = [k for k in range(len(paxes[2])) if paxes[2][k] > zmin + flat]
        before = g < 0
        P = support_fill(g, paxes, sorted(ks, reverse=True), s, t["setback"], t["core"], t["slope"],
                         relax=relax)
        for n, k in enumerate(sorted(ks, reverse=True)):
            g[:, :, k] = np.where(g[:, :, k] < 0, g[:, :, k], np.minimum(g[:, :, k], P[:, :, n]))
        g = _keels(g, paxes, keels, -1, zmin + flat, max(0.6, t["core"] / 2))
        g = np.maximum(g, (zmin + flat) - Zp)
        fill_mm3 = float(np.count_nonzero((g < 0) & ~before) * h**3)
        printed, _ = _one_piece(fd.tetra_mesh(g, paxes))
        dz = float(printed.vertices[:, 2].min())
        printed.vertices[:, 2] -= dz
        return printed, assembled, {"fill_mm3": round(fill_mm3, 1), "flat_back_mm": flat, "keels": len(keels),
                                    "joints": ["glue where it met the figure"], "_frame": (1.0, -dz)}


def _joint_kinds(slabs: list[Slab]) -> list[str]:
    """For each cut (between slab k and k+1): the lower piece carries the peg if it prints upright (its top face up),
    else the upper piece if it prints upside down; if both stand on that face, two dowels join them."""
    kinds = []
    for a, b in zip(slabs, slabs[1:]):
        if not a.flip:
            kinds.append("peg")
        elif b.flip:
            kinds.append("peg-down")
        else:
            kinds.append("dowels")
    return kinds


def touch_up(m: Mesh, check: dict | None, use_gkod: bool, rounds: int = 3, most_mm2: float = 2.0) -> tuple[Mesh, dict | None, int]:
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
    The mesher's faces are many and small, and a collapse sometimes crowds an edge where two thin walls nearly touch,
    so a few nearby targets and strengths are tried before every face is kept."""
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
        if (len(out.faces) and is_closed(out) and abs(out.volume - vol) <= 0.01 * vol
                and face_components(out).max() == 0):
            return out
    return m


def _split(m: Mesh, min_mm3: float = 1.0) -> list[Mesh]:
    """The separate solids of a piece (a slab through two legs is two pieces), largest first, specks left out."""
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


def _to_print(m: Mesh, sgn: float, off: float) -> tuple[Mesh, float]:
    """The mesh in its print pose (a half turn about x when sgn is -1), lowered onto the bed; and how far it was
    lowered."""
    q = Mesh(m.vertices * np.array([1.0, sgn, sgn]) + np.array([0.0, 0.0, off]), m.faces.copy())
    dz = float(q.vertices[:, 2].min())
    q.vertices[:, 2] -= dz
    return q, dz


def _from_print(q: Mesh, sgn: float, off: float) -> Mesh:
    v = q.vertices.copy()
    v[:, 2] -= off
    return Mesh(v * np.array([1.0, sgn, sgn]), q.faces.copy())


def make_parts(figure: Mesh, s: Settings | None = None, log=None) -> tuple[list[Piece], dict]:
    """Steps 1-6 on an upright figure (flat base at z = 0). Returns the pieces (each as printed and as assembled)
    and a report: the plan, each piece's checks and what still sags."""
    s = s or Settings()
    say = log or (lambda *_: None)
    began = time.monotonic()
    p = plan(figure, s)
    say(f"plan: {len(p.slabs)} slabs at {[round(x.hi, 2) for x in p.slabs[:-1]]} mm, flipped "
        f"{[x.flip for x in p.slabs]}, {len(p.loose)} loose, {time.monotonic() - began:.0f} s")
    names = (["whole"] if len(p.slabs) == 1 else
             [f"part{k + 1}-" + ("bottom" if k == 0 else "top" if k == len(p.slabs) - 1 else "middle")
              for k in range(len(p.slabs))])
    for sl_, n in zip(p.slabs, names):
        sl_.name = n
    b = _Builder(figure, p, s)
    say(f"fine field {b.F.shape}, {time.monotonic() - began:.0f} s")
    kinds = _joint_kinds(p.slabs)
    joints = [joints_at(b.body_layer, b.axes, p.slabs[k].hi, kinds[k], s) for k in range(len(kinds))]
    pieces: list[Piece] = []
    jobs = [("slab", k) for k in range(len(p.slabs))] + [("loose", k) for k in range(len(p.loose))]
    for kind, k in jobs:
        # spots that sagged: all of them get the full fill on the next tries; keels go only under those that still
        # sagged with it
        tried, best, spots, keel_spots = [], None, [], []
        for t in _tries(s):
            if tried and time.monotonic() - began > s.budget_s:
                break
            relax = spots if t["relax"] else []
            keels = keel_spots if t["keels"] else []
            last = tried[-1] if tried else None
            if last and all(last[x] == t[x] for x in ("setback", "core", "slope")) and \
                    len(relax) == last["relax_spots"] and len(keels) == last["keels"]:
                continue  # nothing new to try: the same build again
            if kind == "slab":
                slab = p.slabs[k]
                built, info = b.slab(slab, joints[k - 1] if k > 0 else [],
                                     joints[k] if k < len(joints) else [], t, relax, keels)
                base = slab.name
                pose = ("upside down on its upper cut" if slab.flip else
                        "upright on its base" if k == 0 else "upright on its lower cut")
                info.update(level_mm=[round(slab.lo, 2), round(slab.hi, 2)], pose=pose, plan_fill_mm3=slab.fill_mm3)
                solids = _split(built)
                del built
                sgn, off = info.pop("_frame")
            else:
                printed, view, info = b.loose(p.loose[k], t, relax, keels)
                base = f"loose{k + 1}"
                info.update(pose="laid flat on a flattened back")
                solids = [printed]
                sgn, off = info.pop("_frame")
            done, fresh = [], []
            for n_solid in range(len(solids)):
                light = fd.merge_close(_reduce(solids[n_solid], s.faces))
                solids[n_solid] = None  # let the heavy mesh go
                if kind == "slab":
                    q, dz = _to_print(light, sgn, off)
                else:
                    q, dz = light, 0.0
                q.vertices[:, 2] = np.maximum(q.vertices[:, 2], 0.0)  # the reduction may nudge a base corner under the bed
                check = _check(q, s.use_gkod)
                q, check, smoothed = touch_up(q, check, s.use_gkod)
                info["touch_up_rounds"] = info.get("touch_up_rounds", 0) + smoothed
                a = _from_print(q, sgn, off - dz) if kind == "slab" else view
                done.append((q, a, check, _passes(check, q)))
                fresh += _sag_spots(q, check, (sgn, off - dz))
            spots += [x for x in fresh if x not in spots]
            if t["relax"] or t["keels"]:
                keel_spots += [x for x in fresh if x not in keel_spots]
            ok = all(d[3] for d in done)
            sag = round(sum((d[2] or {}).get("sag_area_mm2") or 0.0 for d in done), 1) if s.use_gkod else None
            tried.append({**t, "relax_spots": len(relax), "keels": len(keels), "sag_mm2": sag, "ok": ok})
            say(f"{base}: try {len(tried)} {t} -> ok {ok}, sag {sag} mm2, {time.monotonic() - began:.0f} s")
            rank = (not ok, sag or 0.0)
            if best is None or rank < best[0]:
                best = (rank, done, info)
            if ok:
                break
        _, done, info = best
        for n, (q, a, check, _) in enumerate(done):
            name = base if len(done) == 1 else f"{base}-{'abcdefghij'[n] if n < 10 else n}"
            entry = dict(info, tries=tried, check=_public(check), size_mm=[round(float(x), 1) for x in q.extents],
                         closed=is_closed(q), faces=int(len(q.faces)))
            pieces.append(Piece(name, kind, q, _reduce(a, s.view_faces), entry))
    for k, cut in enumerate(joints):
        for j in cut:
            if j["kind"] != "dowels":
                continue
            for d in range(len(j["spots"])):
                m = dowel(j["r"], j["length"])
                check = _check(m, s.use_gkod)
                pieces.append(Piece(f"dowel{sum(pc.kind == 'dowel' for pc in pieces) + 1}", "dowel", m, None,
                                    {"pose": "standing on its end", "check": _public(check), "closed": is_closed(m),
                                     "size_mm": [round(float(x), 1) for x in m.extents], "faces": int(len(m.faces))}))
    cut_bounds = [int(round(x.hi / s.plan_step)) for x in p.slabs[:-1]]
    report = {
        "mode": "parts",
        "plan": {"cuts_mm": [round(x.hi, 2) for x in p.slabs[:-1]], "flipped": [x.name for x in p.slabs if x.flip],
                 "loose_parts": len(p.loose), "cost": round(p.cost, 1), **p.info,
                 "cut_levels": [p.levels[c] for c in cut_bounds if c in p.levels]},
        "joints": joints,
        "settings": {k: getattr(s, k) for k in ("step", "plan_step", "slope", "setback", "core", "clearance",
                                                 "piece_cost", "seam_cost", "max_pieces")},
        "parts": [{"name": pc.name, "kind": pc.kind, **pc.info} for pc in pieces],
    }
    left = [pc for pc in pieces if not _passes(pc.info.get("check"), pc.mesh)]
    report["still_sagging"] = [{"name": pc.name, "sag_area_mm2": (pc.info.get("check") or {}).get("sag_area_mm2"),
                                "detail": (pc.info.get("check") or {}).get("overhang_detail")} for pc in left]
    report["all_pass"] = not left
    report["seconds"] = round(time.monotonic() - began, 1)
    return pieces, report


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
    """The figure put together with each cut opened by gap mm and loose parts pushed outward, to see the seams."""
    moved, k = [], 0
    whole = concatenate([pc.assembled for pc in pieces if pc.assembled is not None])
    mid = whole.vertices.mean(0)
    for pc in pieces:
        if pc.assembled is None:
            continue
        if pc.kind == "slab":
            moved.append(pc.assembled.transformed(shift=(0, 0, k * gap)))
            k += 1
        else:
            c = pc.assembled.vertices.mean(0)
            away = np.array([c[0] - mid[0], c[1] - mid[1], 0.0])
            norm = np.linalg.norm(away)
            moved.append(pc.assembled.transformed(shift=away / norm * gap if norm > 1e-9 else (gap, 0, 0)))
    return concatenate(moved)
