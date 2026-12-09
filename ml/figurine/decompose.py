"""Splits a figure into a few parts that each print without supports, the way a hand-made figurine is planned: the head
off at the neck on a keyed peg, thin hanging bits cut off on a filament pin and laid flat.

decompose() is greedy. Each part is put in its best steady print pose (pegs pointing up); the part with the most area
left to sag is cut along the plane that most lowers the sag of its two halves, each in its own best pose; and so on up to
max_parts. A cut whose section has room gets the round peg, key peg and 0.2 mm-clearance sockets from printprep; a
thinner one gets a 2 mm hole on each side for a piece of 1.75 mm filament. Poses are ranked by the fast steep-face
count; the parts are then measured by GKod's own check. Whatever still sags can get printed breakaway columns
(support_columns), and plate_layout lays every part out on the Kobra 2 Neo's bed."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from scipy.ndimage import distance_transform_edt

from . import printprep as pp
from .meshops import Mesh, concatenate, cut, flat_faces, is_closed, lathe, safe_level, section_area, section_segments

PIN_HOLE_MM = 2.0  # for a piece of 1.75 mm filament
PIN_DEPTH_MM = 6.0


@dataclass
class Part:
    mesh: Mesh  # closed, where it sits in the assembled figure
    pegs: list = field(default_factory=list)  # (base point, axis) of pegs that stick out of it
    name: str = "part"
    pose: tuple | None = None  # (rotation, base cut mm, steep area mm²) or None when no steady pose was found
    final: bool = False


def print_pose(mesh: Mesh, pegs=(), floor_mm: float = 2.0, max_depth_mm: float = 3.0, directions: int = 26,
               tries: int = 40) -> tuple | None:
    """The steady pose with the least steep area: (rotation, base cut mm, steep area mm²). Pegs must point up within
    45 degrees. Poses are ranked by steep area first, and only the best few are tested for steadiness."""
    com = mesh.center_mass()
    downs = np.concatenate([[[0, 0, -1.0], [0, 0, 1.0], [1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0]],
                            pp._fibonacci(directions), pp._resting_downs(mesh, com, 20)])
    ranked = []
    for d in downs:
        R = pp.rotation_between(d, (0, 0, -1))
        if any((R @ np.asarray(axis))[2] < math.cos(math.radians(45)) for _, axis in pegs):
            continue
        ranked.append((pp.steep_area(mesh, R), R))
    ranked.sort(key=lambda t: t[0])
    for est, R in ranked[:tries]:
        depth, _ = pp._steady_base(mesh.transformed(R), R @ com, floor_mm, max_depth_mm)
        if depth is not None:
            return R, depth, est
    return None


def printed(part: Part) -> Mesh:
    """The part turned to its print pose, its base cut flat, on the bed."""
    R, depth, _ = part.pose
    turned = part.mesh.transformed(R)
    turned.vertices[:, 2] -= turned.vertices[:, 2].min()
    return pp._cut_flat(turned, depth)


def _capped(m: Mesh, level: float, keep: str) -> Mesh:
    piece, loops = cut(m, level, keep)
    cap = flat_faces(piece.vertices, [l[::-1] for l in loops], up=keep == "below")
    return Mesh(piece.vertices, np.concatenate([piece.faces, cap]))


def _pin_spot(m: Mesh, level: float, wall: float = 1.0) -> tuple | None:
    """Where a filament pin goes across a cut: the spot with most room above and below. None if under 2 mm hole + wall."""
    segs = section_segments(m, level)
    if len(segs) == 0:
        return None
    pts = segs.reshape(-1, 2)
    lo, hi = pts.min(0) - 1, pts.max(0) + 1
    px = max(0.1, float((hi - lo).max()) / 300)
    xs, ys = np.arange(lo[0], hi[0], px) + px / 2, np.arange(lo[1], hi[1], px) + px / 2
    room = distance_transform_edt(pp._inside(segs, xs, ys)) * px
    for h in (-PIN_DEPTH_MM - wall, -PIN_DEPTH_MM / 2, PIN_DEPTH_MM / 2, PIN_DEPTH_MM + wall):
        room = np.minimum(room, distance_transform_edt(pp._inside(section_segments(m, safe_level(m, level + h)), xs, ys)) * px)
    room -= px / 2
    j, i = np.unravel_index(int(np.argmax(room)), room.shape)
    return (float(xs[i]), float(ys[j])) if room[j, i] >= PIN_HOLE_MM / 2 + wall else None


def _candidates(mesh: Mesh, peg: pp.Peg, steps: int = 20, per_direction: int = 3) -> list[dict]:
    """Cut planes through narrow sections that leave two one-piece halves of at least 1.5% of the volume each."""
    total = mesh.volume
    out = []
    for n in pp._main_directions(mesh, 25.0):
        R = pp.rotation_between(n, (0, 0, 1))
        m = mesh.transformed(R)
        z0, z1 = float(m.vertices[:, 2].min()), float(m.vertices[:, 2].max())
        zs = np.linspace(z0 + 0.1 * (z1 - z0), z1 - 0.1 * (z1 - z0), steps)
        areas = np.array([section_area(m, safe_level(m, z)) for z in zs])
        minima = [k for k in range(1, steps - 1) if areas[k] < areas[k - 1] and areas[k] <= areas[k + 1]]
        for k in sorted(minima, key=lambda k: areas[k])[:per_direction]:
            level = safe_level(m, float(zs[k]))
            lower, upper = _capped(m, level, "below"), _capped(m, level, "above")
            if pp._pieces(lower) != 1 or pp._pieces(upper) != 1:
                continue
            if min(lower.volume, upper.volume) < 0.015 * total:
                continue
            out.append({"n": n, "R": R, "level": level, "area": float(areas[k]), "lower": lower, "upper": upper})
    out.sort(key=lambda c: c["area"])
    return out


def _split_part(part: Part, c: dict, peg: pp.Peg) -> tuple[Part, Part, dict] | None:
    """Cuts a part along a candidate plane with a peg joint (or a filament pin if the section is too small)."""
    level, R = c["level"], c["R"]
    m = part.mesh.transformed(R)
    spots = pp._peg_spots(m, level, peg)
    side = lambda p: float(np.dot(R @ np.asarray(p), [0, 0, 1])) - level  # noqa: E731
    low_pegs = [(p, a) for p, a in part.pegs if side(p) < 0]
    up_pegs = [(p, a) for p, a in part.pegs if side(p) >= 0]
    if spots is not None:
        lower = pp._with_pegs(m, level, spots, peg).transformed(R.T)
        upper = pp._with_sockets(m, level, spots, peg).transformed(R.T)
        base = R.T @ np.array([spots["peg"][0], spots["peg"][1], level])
        low_pegs = low_pegs + [(base, c["n"])]
        joint = {"type": "peg", "peg_mm": peg.diameter, "socket_mm": peg.diameter + 2 * peg.clearance, "key_mm": peg.key_diameter}
    else:
        spot = _pin_spot(m, level)
        if spot is None:
            return None
        hole = [(spot, PIN_HOLE_MM / 2 / math.cos(math.pi / 24), PIN_DEPTH_MM)]
        lower = pp.holes_below(m, level, hole, 24).transformed(R.T)
        upper = pp.holes_above(m, level, hole, 24).transformed(R.T)
        joint = {"type": "pin", "hole_mm": PIN_HOLE_MM, "pin": f"1.75 mm filament, {2 * PIN_DEPTH_MM - 1:g} mm long"}
    joint["plane_normal"] = [round(float(x), 3) for x in c["n"]]
    joint["section_mm2"] = round(c["area"], 1)
    return Part(lower, low_pegs, part.name + "a"), Part(upper, up_pegs, part.name + "b"), joint


def _diverse(cands: list[dict], count: int) -> list[dict]:
    """The narrowest cut of each direction first (so cuts through the body compete with thin bits), then the rest."""
    first, rest, seen = [], [], []
    for c in cands:
        if all(float(np.dot(c["n"], s)) < 0.99 for s in seen):
            first.append(c)
            seen.append(c["n"])
        else:
            rest.append(c)
    return (first + rest)[:count]


def decompose(figure: Mesh, max_parts: int = 4, peg: pp.Peg | None = None, shortlist: int = 12,
              min_gain: float = 0.05, min_gain_mm2: float = 60.0, done_mm2: float = 20.0) -> tuple[list[Part], list[dict]]:
    """Greedy split into at most max_parts parts that each print with as little sag as possible."""
    peg = peg or pp.Peg()
    parts = [Part(figure, [], "1")]
    joints: list[dict] = []
    while True:
        for p in parts:
            if p.pose is None and not p.final:
                p.pose = print_pose(p.mesh, p.pegs)
                if p.pose is None:
                    p.final = True
        open_parts = [p for p in parts if not p.final and p.pose[2] > done_mm2]
        if len(parts) >= max_parts or not open_parts:
            break
        worst = max(open_parts, key=lambda p: p.pose[2])
        best = None
        for c in _diverse(_candidates(worst.mesh, peg), shortlist):
            lo = print_pose(c["lower"], [(p, a) for p, a in worst.pegs] + [(None, c["n"])])
            up = print_pose(c["upper"], [])
            if lo is None or up is None:
                continue
            after = lo[2] + up[2]
            if best is None or after < best[0]:
                best = (after, c)
        # a cut must win at least min_gain of the part's steep area or min_gain_mm2, whichever is less
        if best is None or worst.pose[2] - best[0] < min(min_gain * worst.pose[2], min_gain_mm2):
            worst.final = True
            continue
        made = _split_part(worst, best[1], peg)
        if made is None:
            worst.final = True
            continue
        a, b, joint = made
        joint.update({"cut": worst.name, "steep_before_mm2": round(worst.pose[2], 1), "steep_after_mm2": round(best[0], 1)})
        parts = [p for p in parts if p is not worst] + [a, b]
        joints.append(joint)
    for p in parts:
        if p.pose is None:
            p.pose = print_pose(p.mesh, p.pegs, max_depth_mm=8.0, tries=40) or (np.eye(3), 0.05, pp.steep_area(p.mesh))
    return parts, joints


# ---------------------------------------------------------------- last resort: printed supports


def support_columns(mesh: Mesh, sagging: np.ndarray, spacing: float = 4.0, gap: float = 0.3) -> list[Mesh]:
    """Thin tapered breakaway columns from the bed up to gap mm under the faces that would sag (indices into
    mesh.faces), one per spacing x spacing cell, only where the way down to the bed is clear. Walls lean inward going
    up, so the columns themselves print without overhang."""
    if len(sagging) == 0:
        return []
    tri = mesh.triangles()
    centres = tri[sagging].mean(1)
    cells = {}
    for c in centres:
        key = (int(c[0] // spacing), int(c[1] // spacing))
        if key not in cells or c[2] < cells[key][2]:
            cells[key] = c
    lo_xy, hi_xy = tri[:, :, :2].min(1), tri[:, :, :2].max(1)
    columns = []
    for c in cells.values():
        top = c[2] - gap
        if top < 1.0:
            continue
        near = np.flatnonzero((lo_xy[:, 0] <= c[0]) & (hi_xy[:, 0] >= c[0]) & (lo_xy[:, 1] <= c[1]) & (hi_xy[:, 1] >= c[1]))
        if len(near) and _hits_below(tri[near], c[:2], top):
            continue  # something of the part is in the way
        base = min(spacing / 2 - 0.1, 0.25 + 0.08 * top)
        if _too_close(mesh.vertices, c[:2], base, top, gap):
            continue  # the column would touch the part somewhere on the way down
        col = lathe([base, 0.25], [0.0, top], 12)
        col.vertices[:, :2] += c[:2]
        columns.append(col)
    return columns


def _too_close(vertices: np.ndarray, p: np.ndarray, base: float, top: float, gap: float) -> bool:
    """Whether any vertex of the part comes within gap of a column (radius base at the bed, 0.25 mm at top)."""
    v = vertices[vertices[:, 2] <= top + gap]
    radius = base + (0.25 - base) * np.clip(v[:, 2] / top, 0, 1)
    return bool(np.any(np.hypot(v[:, 0] - p[0], v[:, 1] - p[1]) < radius + gap))


def _hits_below(tri: np.ndarray, p: np.ndarray, top: float) -> bool:
    """Whether any triangle crosses the vertical line through p below height top."""
    a, b, c = tri[:, 0], tri[:, 1], tri[:, 2]
    def cross(u, v):
        return (u[:, 0] - p[0]) * (v[:, 1] - p[1]) - (u[:, 1] - p[1]) * (v[:, 0] - p[0])
    w0, w1, w2 = cross(b, c), cross(c, a), cross(a, b)
    inside = ((w0 >= 0) & (w1 >= 0) & (w2 >= 0)) | ((w0 <= 0) & (w1 <= 0) & (w2 <= 0))
    total = w0 + w1 + w2
    ok = inside & (np.abs(total) > 1e-12)
    z = (w0 * a[:, 2] + w1 * b[:, 2] + w2 * c[:, 2])[ok] / total[ok]
    return bool(np.any(z < top))


# ---------------------------------------------------------------- plates and the assembly picture


def plate_layout(meshes: list[Mesh], bed=pp.KOBRA_2_NEO_BED, gap: float = 6.0) -> list[list[Mesh]]:
    """Shelf packing onto as many beds as needed, each part centred on the bed's own origin as a whole plate."""
    order = sorted(range(len(meshes)), key=lambda i: -meshes[i].extents[1])
    plates: list[list[Mesh]] = [[]]
    x = y = row = 0.0
    for i in order:
        m = meshes[i]
        w, d = float(m.extents[0]), float(m.extents[1])
        if x + w > bed[0] and x > 0:
            x, y, row = 0.0, y + row + gap, 0.0
        if y + d > bed[1] and y > 0:
            plates.append([])
            x = y = row = 0.0
        lo = m.bounds[0]
        q = m.copy()
        q.vertices -= np.array([lo[0] - x, lo[1] - y, lo[2]])
        plates[-1].append(q)
        x += w + gap
        row = max(row, d)
    out = []
    for plate in plates:
        whole = concatenate(plate)
        mid = (whole.bounds[0] + whole.bounds[1]) / 2
        out.append([m.transformed(shift=(-mid[0], -mid[1], 0.0)) for m in plate])
    return out


def exploded(parts: list[Part], spread: float = 0.35) -> Mesh:
    """The assembled figure with each part pushed out from the middle, for a picture of how it goes together."""
    whole = concatenate([p.mesh for p in parts])
    mid = whole.vertices.mean(0)
    size = float(whole.extents.max())
    moved = []
    for p in parts:
        away = p.mesh.vertices.mean(0) - mid
        norm = np.linalg.norm(away)
        shift = away / norm * spread * size if norm > 1e-9 else np.zeros(3)
        moved.append(p.mesh.transformed(shift=shift))
    out = concatenate(moved)
    out.vertices[:, 2] -= out.vertices[:, 2].min()
    return out


def closed_all(meshes: list[Mesh]) -> bool:
    return all(is_closed(m) for m in meshes)
