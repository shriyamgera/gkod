"""Where to cut a figurine for the support-free parts mode, with tilted planes (parts.py builds the pieces).

A plan is a few planes, each splitting one piece in two, and a pose for every piece: the face it stands on in the
print (a cut face, the figure's flat base, or a side shaved flat), so each piece is turned to put that face on the bed.

  Body       the figure with its loose parts taken out, on the plan's 0.5 mm grid (for sampling) and a 1 mm grid
             (for the search); where its face is, and the planes where it sits on a prop
  face box   the front quarter of the head (the part above the neck, or the top 35% when there is no clear neck),
             from a quarter of the head's height up to its top, with the front being the side the picture's camera
             saw (-y once the engine has turned the figure; GKOD_FIGURINE_FRONT); or a box given in the settings
  props      long straight thin parts (a crayon, a board, a runner): voxels on a run at least 35 mm long through the
             parts thinner than 16 mm; a plane is fitted to where the rest of the figure touches them
  fill       for a piece in a pose, the least solid that holds every layer up from the one below at 40 degrees from
             vertical and never thins below a 1.2 mm keel (thickness judged within 1.5 mm of each point, so a thin
             fin of fill off a thick part keeps a keel too); the keel is the part of it that has thinned to that
             width and runs on down to the bed or the piece (support in all but name)
  search     a beam search over the cut sequence. For each piece it splits, every candidate plane (horizontal,
             tilted 15 to 60 degrees towards 8 directions, or fitted to a prop's contact) is screened at every
             offset at once: in the plane's own frame one pass from the top gives the fill of the upper side
             printed on its new cut for every offset, one pass from the bottom the lower side's, and the fill the
             piece had in its own pose, split by the plane, stands in for a side that keeps that pose. The best few
             are then worked out exactly in every pose of both sides. A plan costs its fill, its keels many times
             over, each piece, each seam (half in a crease, a neck or along a prop's contact) and, much more than an
             extra piece, a seam through the face. The best few plans found are worked out again on the 0.5 mm grid,
             which sees thin runners and claws the 1 mm grid blurs, and the cheapest of them wins."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from scipy import ndimage as ndi
from scipy.ndimage import distance_transform_edt as edt

from . import printprep as pp

_EIGHT = np.ones((3, 3), bool)
NEED_ROOM = 1.0  # mm, the smallest peg radius; a seam's region needs this plus clearance and wall
MIN_PIECE_MM3 = 60.0  # a side of a cut smaller than this is not worth a piece
SPECK_MM3 = 20.0  # bits of a piece smaller than this do not count as pieces of their own


def unit(v) -> np.ndarray:
    v = np.asarray(v, float)
    return v / np.linalg.norm(v)


def turn_to(up) -> np.ndarray:
    """The rotation that points `up` along +z: the shortest turn, or half a turn about x for straight down (the way
    an upside-down slab has always been turned)."""
    up = unit(up)
    if up[2] < -1 + 1e-9:
        return np.diag([1.0, -1.0, -1.0])
    return pp.rotation_between(up, (0, 0, 1))


def tilted_normals(tilts=(15, 30, 45, 60), azimuths: int = 8) -> list[np.ndarray]:
    """Straight up, then tilted by each angle towards each of `azimuths` directions."""
    out = [np.array([0.0, 0.0, 1.0])]
    for t in tilts:
        for k in range(azimuths):
            a = 2 * math.pi * k / azimuths
            r = math.radians(t)
            out.append(np.array([math.sin(r) * math.cos(a), math.sin(r) * math.sin(a), math.cos(r)]))
    return out


@dataclass(frozen=True)
class Cut:
    n: tuple  # unit normal in the figure's upright frame
    c: float  # the plane is n . x = c
    kind: str = "level"  # level (horizontal), tilt, contact

    @property
    def normal(self) -> np.ndarray:
        return np.asarray(self.n, float)

    @property
    def key(self) -> tuple:
        return (tuple(round(float(x), 6) for x in self.n), round(float(self.c), 4))

    @property
    def tilt_deg(self) -> float:
        return round(math.degrees(math.acos(min(1.0, abs(self.n[2])))), 1)


@dataclass(frozen=True)
class Pose:
    """How a piece prints: `up` (figure frame) points up, and the bed is the plane up . x = floor."""

    up: tuple
    floor: float
    on: str  # "base", "cut" or "side"
    cut: tuple | None = None  # the cut's key, when it stands on a cut face

    def rotation(self) -> np.ndarray:
        return turn_to(self.up)

    def to_print(self, X: np.ndarray) -> np.ndarray:
        Y = np.asarray(X, float) @ self.rotation().T
        Y[..., 2] -= self.floor
        return Y

    def to_figure(self, Y: np.ndarray) -> np.ndarray:
        Z = np.array(Y, float, copy=True)
        Z[..., 2] += self.floor
        return Z @ self.rotation()


def mask_sdf(mask: np.ndarray, h: float) -> np.ndarray:
    """Signed distance (mm, negative inside) of a voxel mask."""
    return ((edt(~mask) - edt(mask)) * h).astype(np.float32)


def _box(m: np.ndarray, pad: int = 1):
    rows, cols = np.flatnonzero(m.any(1)), np.flatnonzero(m.any(0))
    return (slice(max(0, rows[0] - pad), rows[-1] + 1 + pad), slice(max(0, cols[0] - pad), cols[-1] + 1 + pad))


def inner_edt(m: np.ndarray) -> np.ndarray:
    """edt(m) worked out on m's bounding box only (the same values, much less work for a small region)."""
    out = np.zeros(m.shape, np.float64)
    if m.any():
        b = _box(m)
        out[b] = edt(m[b])
    return out


def inner_sd(occ2: np.ndarray, h: float) -> np.ndarray:
    """A layer's signed distance, exact inside and a token +h/2 outside: all a fill pass looks at, since the fill
    only ever shrinks a region (it never needs to know how far outside a point is)."""
    out = np.full(occ2.shape, 0.5 * h, np.float32)
    if occ2.any():
        b = _box(occ2)
        sub = occ2[b]
        out[b] = np.where(sub, -(edt(sub) - 0.5) * h, 0.5 * h)
    return out


def label_min(values: np.ndarray, lab: np.ndarray, n: int, where: np.ndarray) -> np.ndarray:
    """The least value in each of the n labelled regions (np.minimum.at: much faster than ndimage.minimum's sort)."""
    out = np.full(n + 1, np.inf, np.float32)
    np.minimum.at(out, lab[where], values[where])
    return out[1:]


def label_max(values: np.ndarray, lab: np.ndarray, n: int, where: np.ndarray) -> np.ndarray:
    out = np.full(n + 1, -np.inf, np.float32)
    np.maximum.at(out, lab[where], values[where])
    return out[1:]


REACH_MM = 1.5  # how far round a point its region's thickness is judged


def local_depth(D: np.ndarray, step: float, reach: float = REACH_MM) -> np.ndarray:
    """How deep the region D < 0 goes near each point: the deepest point within reach mm (a square window), so a thin
    fin keeps its own small depth even where it hangs off a thick part, as long as it sticks out further than reach."""
    depth = np.where(D < 0, -D, 0.0).astype(np.float32)
    size = 2 * max(1, int(round(reach / step))) + 1
    return ndi.maximum_filter(depth, size=size)


def shrink(D: np.ndarray, amount, core: float, exact: bool = False, step: float | None = None) -> np.ndarray:
    """What the layer below must hold so the region D < 0 is held up: the region shrunk by amount, but no part of it
    thinner than core (a part already thinner keeps its width), so a keel carries on down rather than ending in the air.
    D is a 2D signed distance on a grid step mm apart; so is the result. A part's thickness is judged within 1.5 mm of
    each point (local_depth), so a thin fin of fill off a thick part also keeps a keel; with no step it is judged per
    separate region (its deepest point), which misses such fins. exact: points outside take their nearest part's
    amount (smooth outlines for meshing), else the full amount (enough for counting)."""
    inside = D < 0
    if not inside.any():
        return D + amount
    if step is not None:
        per_point = np.clip(local_depth(D, step) - core / 2, 0, None).astype(np.float32)
        if exact:
            _, (ii, jj) = edt(~inside, return_indices=True)
            limit = per_point[ii, jj]
        else:
            limit = np.where(inside, per_point, np.float32(np.inf))
        return D + np.minimum(limit, amount)
    lab, n = ndi.label(inside, structure=_EIGHT)
    deepest = label_min(D, lab, n, inside)
    per = np.clip(-deepest - core / 2, 0, None).astype(np.float32)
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


def thin_parts(D: np.ndarray, width: float, step: float | None = None) -> np.ndarray:
    """The parts of the region D < 0 no wider than `width` (keels): judged within 1.5 mm of each point when step is
    given (local_depth), else per separate region."""
    inside = D < 0
    if not inside.any():
        return inside
    if step is not None:
        return inside & (local_depth(D, step) <= width / 2)
    lab, n = ndi.label(inside, structure=_EIGHT)
    deepest = label_min(D, lab, n, inside)
    thin = np.flatnonzero(deepest > -width / 2) + 1
    return np.isin(lab, thin) if len(thin) else np.zeros_like(inside)


def fill_profile(occ: np.ndarray, h: float, slope: float, core: float, keep: bool = False, bed: bool = False):
    """The fill a solid (a boolean grid in its print frame, layer 0 on the bed) needs, layer by layer from the top:
    its volume (mm3), its outside area (mm2, where it shows) and its keel volume (mm3), each an array by layer. With
    keep, also the fill's voxels (i, j, k) and which of them are keel or show; with bed, also what rests on the bed
    (solid and fill, a 2D mask)."""
    nz = occ.shape[2]
    fill, area, keel = np.zeros(nz), np.zeros(nz), np.zeros(nz)
    kept = []
    D = None
    width = core + h  # a keel on this grid is one or two voxels wide
    filled = np.flatnonzero(occ.any((0, 1)))
    if not len(filled):
        return (fill, area, keel) + ((np.zeros((0, 3), int), np.zeros(0, bool), np.zeros(0, bool)) if keep else ()) + \
            ((occ[:, :, 0].copy(),) if bed else ())
    rests = None
    for k in range(int(filled.max()), -1, -1):
        layer = occ[:, :, k]
        cur = inner_sd(layer, h)
        D = cur if D is None else np.minimum(cur, shrink(D, slope * h, core, step=h))
        solid = D < 0
        if k == 0:
            rests = solid
        f = solid & ~layer
        if not f.any():
            continue
        shows = f & ~ndi.binary_erosion(solid)
        thin = f & thin_parts(D, width, h)
        fill[k] = np.count_nonzero(f) * h**3
        area[k] = np.count_nonzero(shows) * h * h
        keel[k] = np.count_nonzero(thin) * h**3
        if keep:
            ii, jj = np.nonzero(f)
            kept.append((ii, jj, np.full(len(ii), k), thin[ii, jj], shows[ii, jj]))
    extra = (rests if rests is not None else occ[:, :, 0].copy(),) if bed else ()
    if not keep:
        return (fill, area, keel) + extra
    if kept:
        ijk = np.stack([np.concatenate([q[i] for q in kept]) for i in range(3)], 1)
        return (fill, area, keel, ijk, np.concatenate([q[3] for q in kept]), np.concatenate([q[4] for q in kept])) + extra
    return (fill, area, keel, np.zeros((0, 3), int), np.zeros(0, bool), np.zeros(0, bool)) + extra


def steady(occ: np.ndarray, rests: np.ndarray) -> bool:
    """Whether a solid in its print frame stands steady: its centre (of the solid alone) over what rests on the bed
    (inside the outline's convex hull, a voxel's slack allowed)."""
    idx = np.argwhere(occ)
    if not len(idx) or not rests.any():
        return False
    c = idx[:, :2].mean(0)
    pts = np.argwhere(rests).astype(float)
    if len(pts) < 3 or np.linalg.matrix_rank(pts - pts.mean(0)) < 2:
        return bool(np.min(np.hypot(*(pts - c).T)) <= 1.0)
    from scipy.spatial import Delaunay, QhullError

    corners = np.concatenate([pts + d for d in ((-0.5, -0.5), (-0.5, 0.5), (0.5, -0.5), (0.5, 0.5))])
    try:
        return bool(Delaunay(corners).find_simplex(c) >= 0)
    except QhullError:
        return bool(np.min(np.hypot(*(pts - c).T)) <= 1.0)


def run_lengths(mask: np.ndarray) -> np.ndarray:
    """For each True voxel, the length (in voxels) of the run of True voxels along axis 0 it lies on."""
    a = mask
    starts = a.copy()
    starts[1:] &= ~a[:-1]
    idx = np.cumsum(starts, axis=0)
    # one label per run: the row (other two axes) and the run's number within the row
    rows = np.arange(a.shape[1] * a.shape[2]).reshape(1, a.shape[1], a.shape[2])
    width = int(idx.max()) + 1
    lab = np.where(a, rows * width + idx, 0)
    counts = np.bincount(lab.ravel())
    counts[0] = 0
    return counts[lab] * a


@dataclass
class PieceInfo:
    key: tuple
    sides: tuple  # ((cut key, +1 or -1), ...): the piece is where sign * (n . x - c) >= 0 (> 0 for -1) for each
    volume: float
    count: int  # separate bits bigger than a speck
    pose: Pose
    fill: float
    area: float
    keel: float
    cost: float  # fill + fill_face * area + keel_cost * keel (+ side_cost when it lies on a shaved side)
    total: float  # cost + piece_cost * count
    poses: dict = field(default_factory=dict)


@dataclass
class Candidate:
    delta: float  # change in the plan's cost
    cut: Cut
    a: tuple  # the piece keys on the + and - sides
    b: tuple
    seam: dict


@dataclass
class Node:
    pieces: tuple  # piece keys
    cuts: tuple  # (Cut, the key of the piece it split), in order
    cost: float

    @property
    def key(self):
        return frozenset(self.pieces)


class Body:
    """The figure to plan on: a boolean grid of it with loose parts taken out (any regular grid whose layer k covers
    k*h to (k+1)*h above the bed), its face box and its prop contacts."""

    def __init__(self, occ: np.ndarray, axes: list[np.ndarray], s, top: float, mesh=None):
        self.s = s
        self.h0 = float(axes[0][1] - axes[0][0])
        self.axes0 = axes
        self.sd0 = mask_sdf(occ, self.h0)
        self.top = top
        h = self.h = float(s.search_step)
        lo = np.array([axes[0][0], axes[1][0]])
        hi = np.array([axes[0][-1], axes[1][-1]])
        self.axes1 = [np.arange(lo[0], hi[0] + 1e-9, h), np.arange(lo[1], hi[1] + 1e-9, h),
                      h / 2 + h * np.arange(int(math.ceil(top / h)))]
        X, Y, Z = np.meshgrid(*self.axes1, indexing="ij")
        self.occ1 = self.sample(np.stack([X, Y, Z], -1)) < 0
        self.idx = np.argwhere(self.occ1)
        self.pts = np.stack([self.axes1[i][self.idx[:, i]] for i in range(3)], 1)
        self.volume = len(self.pts) * h**3
        self.face = face_box(occ, axes, top, s.front) if s.face_box is None else \
            {"lo": [float(x) for x in s.face_box[0]], "hi": [float(x) for x in s.face_box[1]], "from": "given"}
        self.contacts = prop_contacts(self.occ1, self.axes1, h) if s.contact_planes else []
        self.stands = stand_levels(self.occ1, self.axes1, h) if s.contact_planes else []
        # the voxels a crease of the mesh runs through (one voxel of slack): a seam along them is hidden, even in the face
        self.crease1 = np.zeros(self.occ1.shape, bool)
        if mesh is not None and s.mesh_creases:
            C = concave_points(mesh)
            ijk = np.round((C - np.array([a[0] for a in self.axes1])) / h).astype(int)
            ok = np.all((ijk >= 0) & (ijk < np.array(self.occ1.shape)), axis=1)
            self.crease1[tuple(ijk[ok].T)] = True
            self.crease1 = ndi.binary_dilation(self.crease1, iterations=1)
        self._points: dict = {}
        self._info: dict = {}
        self._fine: dict = {}
        self._cands: dict = {}
        self.evaluated = 0  # fill passes run, for the report

    # ------------------------------------------------------------ sampling
    def sample(self, P: np.ndarray) -> np.ndarray:
        """The body's signed distance at points (..., 3), linear between grid points, outside off the grid."""
        shape = P.shape[:-1]
        flat = P.reshape(-1, 3)
        out = np.empty(len(flat), np.float32)
        for s0 in range(0, len(flat), 1_000_000):
            q = flat[s0 : s0 + 1_000_000]
            coords = [(q[:, i] - self.axes0[i][0]) / self.h0 for i in range(3)]
            out[s0 : s0 + 1_000_000] = ndi.map_coordinates(self.sd0, coords, order=1, mode="constant", cval=10.0)
        return out.reshape(shape)

    def inside(self, X: np.ndarray, sides) -> np.ndarray:
        """Which points (figure frame) are on the right side of every cut in sides."""
        ok = np.ones(X.shape[:-1], bool)
        for (n, c), sg in sides:
            d = X @ np.asarray(n, float) - c
            ok &= (d >= 0) if sg > 0 else (d < 0)
        return ok

    def points(self, sides: tuple) -> np.ndarray:
        """Indices into the 1 mm voxels of the piece."""
        key = tuple(sorted(sides))
        if key not in self._points:
            if not key:
                sel = np.arange(len(self.pts))
            else:
                parent = self.points(key[:-1])
                sel = parent[self.inside(self.pts[parent], key[-1:])]
            self._points[key] = sel
        return self._points[key]

    def frame(self, sides: tuple, pose: Pose, h: float | None = None):
        """The piece on the search grid (or one h mm apart) in its print frame (layer 0 on the bed): the grid and its
        axes."""
        h = h or self.h
        sel = self.points(sides)
        Q = pose.to_print(self.pts[sel])
        lo, hi = Q.min(0) - 1.5 * h, Q.max(0) + 1.5 * h
        axes = [np.arange(lo[0], hi[0] + 1e-9, h), np.arange(lo[1], hi[1] + 1e-9, h),
                h / 2 + h * np.arange(max(1, int(math.ceil(hi[2] / h))))]
        X, Y, Z = np.meshgrid(*axes, indexing="ij")
        F = pose.to_figure(np.stack([X, Y, Z], -1))
        occ = (self.sample(F) < 0) & self.inside(F, sides)
        return occ, axes

    # ------------------------------------------------------------ pieces
    def poses(self, sides: tuple) -> list[Pose]:
        sel = self.points(sides)
        P = self.pts[sel]
        out = [Pose((0.0, 0.0, 1.0), 0.0, "base")] if P[:, 2].min() < self.h else []
        out += [Pose(tuple(sg * np.asarray(n)), sg * c, "cut", (n, c)) for (n, c), sg in sides]
        if self.s.side_poses:
            for u in ((1.0, 0, 0), (-1.0, 0, 0), (0, 1.0, 0), (0, -1.0, 0)):
                out.append(Pose(u, float((P @ np.asarray(u)).min()) - self.h / 2, "side"))
        return out

    def info(self, sides: tuple) -> PieceInfo | None:
        key = tuple(sorted(sides))
        if key in self._info:
            return self._info[key]
        s, h = self.s, self.h
        sel = self.points(key)
        if len(sel) * h**3 < max(MIN_PIECE_MM3, s.min_piece_share * self.volume) and key:
            self._info[key] = None
            return None
        m = np.zeros(self.occ1.shape, bool)
        m[tuple(self.idx[sel].T)] = True
        lab, n = ndi.label(m, structure=np.ones((3, 3, 3), bool))
        sizes = np.bincount(lab.ravel())[1:] * h**3
        count = max(1, int((sizes >= SPECK_MM3).sum()))
        out = self._best_pose(key, h, len(sel) * h**3, count)
        self._info[key] = out
        return out

    def refine(self, key: tuple) -> PieceInfo:
        """A piece's cost worked out again on the plan's finer grid (0.5 mm), which sees a sled's runners and a claw
        the search's grid blurs; kept as the piece's cost from then on."""
        if key not in self._fine:
            i = self.info(key)
            self._fine[key] = self._info[key] = self._best_pose(key, self.h0, i.volume, i.count)
        return self._fine[key]

    def _best_pose(self, key: tuple, h: float, volume: float, count: int) -> PieceInfo:
        s = self.s
        best, costs = None, {}
        for pose in self.poses(key):
            occ, _ = self.frame(key, pose, h)
            fill, area, keel, rests = fill_profile(occ, h, s.slope, s.core, bed=True)
            self.evaluated += 1
            c = fill.sum() + s.fill_face * area.sum() + s.keel_cost * keel.sum() + (s.side_cost if pose.on == "side" else 0)
            if not steady(occ, rests):  # it would tip over (or need a brim and luck)
                c += s.tippy_cost
            costs[_pose_label(pose)] = round(float(c), 1)
            c += 1e-3 * (1 - pose.up[2])  # a tie goes to the pose nearest upright
            if best is None or c < best[0] - 1e-9:
                best = (float(c), pose, float(fill.sum()), float(area.sum()), float(keel.sum()))
        c, pose, fill, area, keel = best
        return PieceInfo(key, key, volume, count, pose, fill, area, keel, c, c + s.piece_cost * count, costs)

    # ------------------------------------------------------------ cutting
    def normals(self, level_only: bool = False) -> list[tuple[np.ndarray, str, float | None]]:
        tilts = () if level_only else self.s.tilts
        out = [(n, "level" if n[2] > 1 - 1e-9 else "tilt", None) for n in tilted_normals(tilts, self.s.azimuths)]
        for c in self.contacts:
            n = np.asarray(c["n"], float)
            near = [k for k, q in enumerate(out) if q[0] @ n > math.cos(math.radians(6))]
            if near:  # close to a plane already tried: that one gets the contact's level
                out[near[0]] = (out[near[0]][0], out[near[0]][1], c["c"])
            elif not level_only:
                out.append((n, "contact", c["c"]))
        return out

    def seams(self, occ: np.ndarray, axes, pose: Pose, contact_c: float | None, glue: bool = False) -> list[dict | None]:
        """Each level of a piece's grid in a plane's frame (between layers b-1 and b) as a seam: None where a region it
        crosses has no room for a joint (unless glue: a stand's thin posts are glued to the figure), else its length,
        crease, neck, length through the face and cost."""
        s, h = self.s, self.h
        nz = occ.shape[2]
        areas = occ.sum((0, 1)) * h * h
        sds = [None] * nz
        d = max(1, int(round(2.0 / h)))
        span = max(1, int(round(3.0 / h)))
        need = NEED_ROOM + s.clearance + s.wall
        flo, fhi = np.asarray(self.face["lo"]), np.asarray(self.face["hi"])
        origin, shape = np.array([a[0] for a in self.axes1]), np.array(self.occ1.shape)
        out: list[dict | None] = [None] * (nz + 1)

        def sd(k):
            if sds[k] is None:
                sds[k] = inner_sd(occ[:, :, k], h)
            return sds[k]

        for b in range(1, nz):
            sec = occ[:, :, b - 1] & occ[:, :, b]
            if not sec.any():
                continue
            lab, n = ndi.label(sec, structure=_EIGHT)
            sizes = np.bincount(lab.ravel())[1:] * h * h
            big = np.flatnonzero(sizes > s.stray_mm2) + 1
            if not len(big) or (sizes.sum() - sizes[big - 1].sum() > s.stray_mm2 and not glue):
                continue
            m = np.isin(lab, big)
            room = (inner_edt(m) * h - h / 2).astype(np.float32)
            rooms = label_max(room, lab, n, m)[big - 1]
            if rooms.min() < need - h / 2 and not glue:
                continue
            rim = m & ~ndi.binary_erosion(m)
            length = float(rim.sum() * h)
            crease = 0.0
            if b - 1 - d >= 0 and b + d < nz:
                crease = float(np.mean((sd(b - 1 - d)[rim] <= -0.5) & (sd(b + d)[rim] <= -0.5)))
            below = areas[max(0, b - 1 - span) : b - 1]
            above = areas[b + 1 : b + 1 + span]
            neck = 0.0
            if len(below) and len(above):
                ref = min(below.max(), above.max())
                neck = float(np.clip(1 - areas[b - 1 : b + 1].min() / ref, 0, 1)) if ref > 0 else 0.0
            level = pose.floor + b * h
            on_contact = contact_c is not None and abs(level - contact_c) <= 2.0
            ii, jj = np.nonzero(rim)
            Y = np.stack([axes[0][ii], axes[1][jj], np.full(len(ii), b * h)], 1)
            F = pose.to_figure(Y)
            in_face = np.all((F >= flo - 0.5 * h) & (F <= fhi + 0.5 * h), axis=1)
            vox = np.round((F - origin) / h).astype(int)
            ok = np.all((vox >= 0) & (vox < shape), axis=1)
            on_crease = np.zeros(len(F), bool)
            on_crease[ok] = self.crease1[tuple(vox[ok].T)]
            folded = float(on_crease.mean()) if len(F) else 0.0
            face_mm = float(in_face.sum() * h)
            smooth_face_mm = float((in_face & ~on_crease).sum() * h)  # across a cheek or an eye, not along a crease
            hide = max(crease, neck, folded, 0.8 if on_contact else 0.0)
            tilt = s.tilt_cost * math.sqrt(max(0.0, 1 - pose.up[2] ** 2))
            cost = s.seam_cost * length * (1 - s.seam_hide * hide) + tilt
            if smooth_face_mm >= s.face_smooth_mm:
                cost += s.face_cost + s.face_mm_cost * smooth_face_mm
            out[b] = {"level": float(level), "seam_mm": round(length, 1), "area_mm2": round(float(sizes[big - 1].sum()), 1),
                      "regions": int(len(big)), "room_mm": round(float(rooms.min()), 2), "crease": round(crease, 2),
                      "neck": round(neck, 2), "folded": round(folded, 2), "contact": on_contact,
                      "face_mm": round(face_mm, 1), "face_smooth_mm": round(smooth_face_mm, 1), "tilt_cost": float(tilt),
                      "cost": float(cost)}
        return out

    def screen(self, key: tuple, level_only: bool = False) -> list[tuple]:
        """Every candidate plane through a piece at every offset, scored roughly (see the module's note): the best
        few as (rough change in cost, Cut, seam), at most a few per normal and a few mm apart."""
        s, h = self.s, self.h
        parent = self.info(key)
        sel = self.points(key)
        P = self.pts[sel]
        # the parent's own fill, voxel by voxel, in the figure frame: a side keeping the parent's pose keeps its share
        occ_p, axes_p = self.frame(key, parent.pose)
        _, _, _, ijk, thin, shows = fill_profile(occ_p, h, s.slope, s.core, keep=True)
        self.evaluated += 1
        Fp = parent.pose.to_figure(np.stack([axes_p[i][ijk[:, i]] for i in range(3)], 1)) if len(ijk) else np.zeros((0, 3))
        wp = h**3 * (1 + s.keel_cost * thin) + s.fill_face * h * h * shows
        ij = np.argwhere(occ_p[:, :, 0])
        bed = parent.pose.to_figure(np.stack([axes_p[0][ij[:, 0]], axes_p[1][ij[:, 1]], np.full(len(ij), axes_p[2][0])], 1))
        up = np.asarray(parent.pose.up, float)
        steep = math.sin(math.radians(pp.OVERHANG_DEG))
        found = []
        for n, kind, contact_c in self.normals(level_only):
            t = P @ n
            pose = Pose(tuple(n), float(t.min()) - h / 2, "frame")
            occ, axes = self.frame(key, pose)
            nz = occ.shape[2]
            if nz < 2:
                continue
            cost = lambda f, a, k: f + s.fill_face * a + s.keel_cost * k  # noqa: E731
            down = cost(*fill_profile(occ, h, s.slope, s.core))
            upw = cost(*fill_profile(occ[:, :, ::-1], h, s.slope, s.core))[::-1]
            self.evaluated += 2
            a_cut = np.concatenate([np.cumsum(down[::-1])[::-1], [0.0]])  # a_cut[b]: layers b and up
            b_cut = np.concatenate([[0.0], np.cumsum(upw)])  # b_cut[b]: layers below b
            vol = np.concatenate([[0], np.cumsum(occ.sum((0, 1)))]) * h**3
            seams = self.seams(occ, axes, pose, contact_c)
            tf = Fp @ n
            order = np.argsort(tf)
            tf, cw = tf[order], np.concatenate([[0.0], np.cumsum(wp[order])])
            tb = bed @ n if len(bed) else np.zeros(0)
            n_up = float(n @ up)
            min_layers = max(1, int(math.ceil(s.min_slab / h)))
            for b in range(min_layers, nz - min_layers + 1):
                seam = seams[b]
                least = max(MIN_PIECE_MM3, s.min_piece_share * self.volume)
                if seam is None or vol[b] < least or vol[-1] - vol[b] < least:
                    continue
                c = seam["level"]
                split = int(np.searchsorted(tf, c))
                keep_b, keep_a = cw[split], cw[-1] - cw[split]
                a_opts, b_opts = [a_cut[b]], [b_cut[b]]
                if len(tb) and tb.max() >= c and n_up <= steep:  # + side keeps the parent's bed and its cut is no ledge
                    a_opts.append(keep_a)
                if len(tb) and tb.min() < c and n_up >= -steep:
                    b_opts.append(keep_b)
                rough = min(a_opts) + min(b_opts) + 2 * s.piece_cost + seam["cost"] - parent.total
                found.append((float(rough), kind, tuple(float(x) for x in n), float(c), seam))
        found.sort(key=lambda q: q[0])
        picked, per_normal = [], {}
        for rough, kind, n, c, seam in found:
            near = [q for q in picked if q[2] == n and abs(q[3] - c) < s.spread_mm]
            if near or per_normal.get(n, 0) >= 2:
                continue
            picked.append((rough, kind, n, c, seam))
            per_normal[n] = per_normal.get(n, 0) + 1
            if len(picked) >= s.shortlist:
                break
        return [(rough, Cut(n, c, kind), seam) for rough, kind, n, c, seam in picked]

    def candidates(self, key: tuple, level_only: bool = False) -> list[Candidate]:
        """The shortlisted planes through a piece, worked out exactly (every pose of both sides), best first."""
        if (key, level_only) in self._cands:
            return self._cands[(key, level_only)]
        parent = self.info(key)
        out = []
        listed = self.screen(key, level_only)
        listed += [q for q in self._stand_cuts(key) if not any(q[1].key == r[1].key for r in listed)]
        for _, cut, seam in listed:
            a = self.info(key + ((cut.key, 1),))
            b = self.info(key + ((cut.key, -1),))
            if a is None or b is None:
                continue
            delta = a.total + b.total + seam["cost"] - parent.total
            out.append(Candidate(float(delta), cut, a.key, b.key, seam))
        out.sort(key=lambda q: q.delta)
        self._cands[(key, level_only)] = out
        return out

    def _stand_cuts(self, key: tuple) -> list[tuple]:
        """The level cut where a thin stand meets the figure, for a piece that holds both sides of it, with its seam."""
        h = self.h
        out = []
        P = self.pts[self.points(key)]
        if not len(P):
            return out
        for level in self.stands:
            if not (P[:, 2].min() < level < P[:, 2].max()):
                continue
            n = np.array([0.0, 0.0, 1.0])
            pose = Pose(tuple(n), float(P[:, 2].min()) - h / 2, "frame")
            occ, axes = self.frame(key, pose)
            seams = self.seams(occ, axes, pose, level, glue=True)
            b = int(round((level - (float(P[:, 2].min()) - h / 2)) / h))
            seam = seams[b] if 0 < b < len(seams) else None
            if seam is not None:
                out.append((0.0, Cut(tuple(n), float(seam["level"]), "contact"), seam))
        return out

    def search(self, log=None) -> tuple[Node, dict]:
        """Two beam searches with the same costs, one with level cuts only (v1's kind of plan) and one with every plane;
        the best few plans of each are worked out again on the finer grid and the cheapest of all wins, so a tilted
        plan is only taken when it beats the best level one. Returns that plan and what the searches did."""
        s = self.s
        say = log or (lambda *_: None)
        level_best, level_seen, start = self._beam(True, say)
        best, seen, _ = self._beam(False, say)
        coarse = best.cost
        pool = sorted(seen.values(), key=lambda q: q.cost)[: max(1, s.finalists)]
        pool += [q for q in sorted(level_seen.values(), key=lambda q: q.cost)[:2] if q.key not in {p.key for p in pool}]
        for node in pool:
            node.cost = sum(self.refine(k).total for k in node.pieces) + sum(q[2]["cost"] for q in node.cuts)
        level = min((q for q in pool if all(c[0].tilt_deg < 0.5 for c in q.cuts)), key=lambda q: q.cost)
        # once every piece of a plan is clean (its keel at most s.keel_flag of it, no seam across the face), a keel
        # left counts like fill and the seam that shows counts five times as much: the clean plan that shows least
        # wins (shown). Only with no clean plan does the cost decide.
        clean = [q for q in pool if self.keel_share(q) <= s.keel_flag and not any(self.through_face(c[2]) for c in q.cuts)]
        best = min(clean, key=self.shown) if clean else min(pool, key=lambda q: q.cost)
        say(f"search: finalists on the {self.h0:g} mm grid {[round(q.cost) for q in pool]}, {len(clean)} clean; best "
            f"level plan {level.cost:.0f} (keel share {self.keel_share(level):.4f}, shows {self.shown(level):.0f}); chosen "
            f"{best.cost:.0f} (keel share {self.keel_share(best):.4f}, shows {self.shown(best):.0f}), "
            f"{self.evaluated} fill passes")
        return best, {"start_cost": round(start.cost, 1), "search_cost": round(coarse, 1), "cost": round(best.cost, 1),
                      "clean": bool(clean), "shown": round(self.shown(best), 1),
                      "best_level_cost": round(level.cost, 1), "best_level_shown": round(self.shown(level), 1),
                      "best_level_cuts": [round(c[0].c, 2) for c in level.cuts],
                      "fill_passes": self.evaluated, "finalists": [round(q.cost, 1) for q in pool]}

    def keel_share(self, node: Node) -> float:
        """The largest share of keel in any piece of a plan (on the finer grid)."""
        return max(self._fine[k].keel / max(self._fine[k].volume, 1e-9) for k in node.pieces)

    def through_face(self, seam: dict) -> bool:
        return seam.get("face_smooth_mm", 0.0) >= self.s.face_smooth_mm

    def shown(self, node: Node) -> float:
        """What a clean plan leaves to see: s.piece_cost a piece, its fill (volume plus s.fill_face times its outside
        area) with its keel counted twice (like fill: under s.keel_flag it is no cage), lying on a shaved side, and
        s.clean_seam_cost a mm of seam not hidden in a crease, a neck or along a prop (with the tilt's cost)."""
        s = self.s
        out = 0.0
        for k in node.pieces:
            i = self._fine[k]
            out += s.piece_cost * i.count + i.fill + s.fill_face * i.area + 2 * i.keel
            out += s.side_cost if i.pose.on == "side" else 0.0
        for _, _, seam in node.cuts:
            hide = max(seam["crease"], seam["neck"], seam.get("folded", 0.0), 0.8 if seam["contact"] else 0.0)
            out += s.clean_seam_cost * seam["seam_mm"] * (1 - s.seam_hide * hide) + seam.get("tilt_cost", 0.0)
        return out

    def _beam(self, level_only: bool, say) -> tuple[Node, dict, Node]:
        s = self.s
        root = self.info(())
        start = Node((root.key,), (), root.total)
        beam, best, stale = [start], start, 0
        seen = {start.key: start}
        for depth in range(1, s.max_pieces):
            pool: dict = {}
            for node in beam:
                order = sorted(node.pieces, key=lambda k: -self._info[k].cost)
                for pk in order[: s.split_tries]:
                    if self._info[pk].cost < s.worth_splitting:
                        continue
                    for cand in self.candidates(pk, level_only)[: s.branch]:
                        pieces = tuple(sorted([q for q in node.pieces if q != pk] + [cand.a, cand.b]))
                        child = Node(pieces, node.cuts + ((cand.cut, pk, cand.seam),), node.cost + cand.delta)
                        if child.key not in pool or child.cost < pool[child.key].cost:
                            pool[child.key] = child
            if not pool:
                break
            beam = sorted(pool.values(), key=lambda q: q.cost)[: s.beam]
            seen.update((q.key, q) for q in beam)
            say(f"search ({'level' if level_only else 'all planes'}): {depth} cut(s), best {beam[0].cost:.0f} "
                f"(so far {best.cost:.0f}), {self.evaluated} fill passes")
            if beam[0].cost < best.cost - 1e-6:
                best, stale = beam[0], 0
            else:
                stale += 1
                if stale >= 2:
                    break
        return best, seen, start


def _pose_label(p: Pose) -> str:
    if p.on == "base":
        return "base"
    u = np.round(np.asarray(p.up), 3)
    return f"{p.on} up ({u[0]:g}, {u[1]:g}, {u[2]:g}) at {p.floor:.1f}"


# ---------------------------------------------------------------- the face and props


def concave_points(mesh, least: float = 0.2, rings: int = 3) -> np.ndarray:
    """The mesh's corners in a crease (a mouth line, a brow's underside, a lid line): where the surface folds inward.
    Each corner's curvature is read from how far its neighbours' middle sits off its tangent plane, along its normal
    (outward, so a crease is positive), over twice the mean squared edge length: about 1/r for a ball of radius r and
    1/(2r) for a groove of radius r. It is averaged over `rings` rings of neighbours (the generated meshes are noisy
    at the scale of an edge), and corners above `least` per mm (a groove of radius 2.5 mm or tighter) are kept."""
    from scipy.sparse import coo_matrix

    V, F = np.asarray(mesh.vertices, float), np.asarray(mesh.faces)
    n = len(V)
    if not n:
        return np.zeros((0, 3))
    fn, area = mesh.face_normals()
    vn = np.zeros((n, 3))
    for k in range(3):
        np.add.at(vn, F[:, k], fn * area[:, None])
    vn /= np.maximum(np.linalg.norm(vn, axis=1, keepdims=True), 1e-12)
    e = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]])
    adj = coo_matrix((np.ones(2 * len(e)), (np.r_[e[:, 0], e[:, 1]], np.r_[e[:, 1], e[:, 0]])), shape=(n, n)).tocsr()
    adj.data[:] = 1.0
    deg = np.maximum(np.asarray(adj.sum(1)).ravel(), 1)
    middle = (adj @ V) / deg[:, None]
    sq = (V**2).sum(1)
    edge2 = (deg * sq - 2 * (V * (adj @ V)).sum(1) + adj @ sq) / deg  # mean squared length of each corner's edges
    curv = 2 * ((middle - V) * vn).sum(1) / np.maximum(edge2, 1e-12)
    for _ in range(rings):
        curv = 0.5 * curv + 0.5 * (adj @ curv) / deg
    return V[curv > least]


def face_box(occ: np.ndarray, axes, top: float, front=(0.0, -1.0, 0.0)) -> dict:
    """The face region: the front quarter of the head, from a quarter of the head's height up. The head is what is
    above the neck, the narrowest level between 40% and 85% of the height when it is clearly narrower than the head
    above it (three quarters of its widest level or less; the highest such level when several are as narrow), else the
    top 35%."""
    h = float(axes[0][1] - axes[0][0])
    zs = axes[2]
    area = occ.sum((0, 1)).astype(float) * h * h
    smooth = ndi.uniform_filter1d(area, size=max(1, int(round(3.0 / h))))
    lo_k = int(np.searchsorted(zs, 0.4 * top))
    hi_k = max(lo_k + 1, int(np.searchsorted(zs, 0.85 * top)))
    k = lo_k + int(np.argmin(smooth[lo_k:hi_k]))
    clear = smooth[k] <= 0.75 * smooth[k:].max()
    if clear:  # the highest level as narrow as the narrowest (unsmoothed), so the head starts where it widens
        raw = area[lo_k:hi_k]
        k = lo_k + int(np.flatnonzero(raw <= max(raw.min(), smooth[k]) * 1.05 + 1e-9).max())
    neck = float(zs[k]) + h / 2 if clear else 0.65 * top
    found = "neck" if clear else "top 35%"
    head = occ & (zs >= neck)[None, None, :]
    idx = np.argwhere(head)
    if not len(idx):
        return {"lo": [0.0, 0.0, top], "hi": [0.0, 0.0, top], "from": "no head found", "neck_mm": round(neck, 1)}
    P = np.stack([axes[i][idx[:, i]] for i in range(3)], 1)
    f = unit(front)
    p = P @ f
    z0 = neck + 0.25 * (top - neck)
    sel = (p >= p.max() - 0.25 * (p.max() - p.min())) & (P[:, 2] >= z0)
    Q = P[sel] if sel.any() else P
    return {"lo": [round(float(x), 2) for x in Q.min(0) - h / 2], "hi": [round(float(x), 2) for x in Q.max(0) + h / 2],
            "from": f"front quarter of the head above the {found}", "neck_mm": round(neck, 1),
            "front": [float(x) for x in f]}


def stand_levels(occ: np.ndarray, axes, h: float, thin: float = 4.0, jump: float = 2.0, figure: float = 5.0,
                 least: float = 4.0) -> list[float]:
    """Where a thin stand under the figure (a sled's runners and posts, a sheet a generator made from a side view, a
    rod) meets the figure: the level just under the first layer from the bed that is much thicker than everything
    below it. Layers are thin when no point is deeper than `thin` mm inside them (parts at most twice that thick); the
    figure starts at the first layer at least `figure` mm deep and `jump` times deeper than the deepest below, and
    the stand must be at least `least` mm tall. A cut there takes the stand off on its own, and the screen's rough
    costs can miss it (a thin stand is cheap only lying on a side), so it is always worked out exactly."""
    below = 0.0
    for k in range(occ.shape[2]):
        lay = occ[:, :, k]
        if not lay.any():
            continue
        d = float(inner_edt(lay).max()) * h
        if d >= max(figure, jump * below):
            level = float(axes[2][k]) - h / 2
            return [level] if below > 0 and level >= least else []
        if d > thin:
            return []
        below = max(below, d)
    return []


def prop_contacts(occ: np.ndarray, axes, h: float, radius: float = 8.0, length: float = 35.0) -> list[dict]:
    """Long straight thin parts (props: a crayon, a board, a runner) and the plane fitted to where the rest of the
    figure touches them: thin is what a ball of `radius` mm cannot reach into (opening), long is on a straight run of
    at least `length` mm along one of 12 directions (8 level, 4 tilted 30 degrees)."""
    r = radius / h
    core = edt(occ) > r
    if not core.any():
        thin = occ.copy()
    else:
        thin = occ & ~((edt(~core) <= r + 1) & occ)  # one step of slack: a thick part's skin is not thin
    if thin.sum() * h**3 < 200:
        return []
    need = length / h
    prop = np.zeros_like(occ)
    idx = np.argwhere(thin)
    P = np.stack([axes[i][idx[:, i]] for i in range(3)], 1)
    dirs = [(math.cos(a), math.sin(a), 0.0) for a in np.linspace(0, math.pi, 8, endpoint=False)]
    dirs += [(math.cos(a) * math.cos(math.radians(30)), math.sin(a) * math.cos(math.radians(30)), math.sin(math.radians(30)))
             for a in np.linspace(0, 2 * math.pi, 4, endpoint=False)]
    for d in dirs:
        R = pp.rotation_between(d, (1.0, 0, 0))
        Q = P @ R.T
        lo = Q.min(0)
        ijk = np.floor((Q - lo) / h + 0.5).astype(int)
        shape = ijk.max(0) + 1
        g = np.zeros(shape, bool)
        g[tuple(ijk.T)] = True
        g = ndi.binary_closing(g, iterations=1) | g  # rotated voxels leave pinholes
        runs = run_lengths(g)
        on = runs[tuple(ijk.T)] >= need
        prop[tuple(idx[on].T)] = True
    if prop.sum() * h**3 < 300:
        return []
    prop = ndi.binary_dilation(prop, iterations=1) & thin
    lab, n = ndi.label(prop)
    sizes = np.bincount(lab.ravel())[1:] * h**3
    keep = np.flatnonzero(sizes >= 300) + 1
    if not len(keep):
        return []
    prop = np.isin(lab, keep)
    if prop.sum() < 0.03 * occ.sum():  # a token: the thin rim of a base, a toe
        return []
    # the figure is the biggest piece of what is left; the bits the prop alone holds (a sled's posts, its curl) go
    # with the prop
    lab, n = ndi.label(occ & ~prop)
    if not n:
        return []
    sizes = np.bincount(lab.ravel())[1:]
    rest = lab == int(np.argmax(sizes)) + 1
    prop = occ & ~rest
    if rest.sum() < 0.3 * occ.sum():
        return []
    touch = rest & ndi.binary_dilation(prop)
    if touch.sum() < 8:
        return []
    # the plane that best keeps the figure near the contact on one side and the prop near it on the other: of the
    # planner's own normals, the contact's best-fitting plane and the line from the prop's part of the contact zone to
    # the figure's, the one that misplaces the fewest voxels at its best offset (the nearest level on a tie)
    zone = ndi.binary_dilation(touch, iterations=int(round(5.0 / h)))
    F = np.stack([axes[i][np.argwhere(zone & rest)[:, i]] for i in range(3)], 1)
    Pp = np.stack([axes[i][np.argwhere(zone & prop)[:, i]] for i in range(3)], 1)
    if len(F) < 8 or len(Pp) < 8:
        return []
    T = np.stack([axes[i][np.argwhere(touch)[:, i]] for i in range(3)], 1)
    fit = np.linalg.svd(T - T.mean(0), full_matrices=False)[2][2]
    tries = tilted_normals() + [fit if fit[2] >= 0 else -fit, unit(F.mean(0) - Pp.mean(0))]
    best = None
    for nrm in tries:
        nrm = unit(nrm)
        if nrm[2] < 0.05:  # the planner's planes face up; a contact square to that would print as a wall
            continue
        tf, tp = np.sort(F @ nrm), np.sort(Pp @ nrm)
        levels = np.arange(tp.min(), tf.max() + h, h / 2)
        if not len(levels):
            continue
        wrong = np.searchsorted(tf, levels) + (len(tp) - np.searchsorted(tp, levels))
        k = int(np.argmin(wrong))
        score = (float(wrong[k]) / (len(tf) + len(tp)), -float(nrm[2]))
        if best is None or score < best[0]:
            best = (score, nrm, float(levels[k]))
    if best is None:
        return []
    (miss, _), nrm, c = best
    return [{"n": [float(x) for x in nrm], "c": c, "prop_mm3": round(float(prop.sum() * h**3), 1),
             "contact_mm2": round(float(touch.sum() * h * h), 1), "misplaced": round(miss, 3),
             "tilt_deg": round(math.degrees(math.acos(min(1.0, nrm[2]))), 1)}]
