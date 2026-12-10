"""Makes a closed figurine mesh print well on an FDM printer (by default the Anycubic Kobra 2 Neo, PLA).

  load_and_clean   keep the largest piece, weld corners, wind faces outward, say whether it is closed
  reduce_faces     fewer faces with the shape kept (quadric edge collapse), so the file is light enough for the web
                   page's viewer and slicer; undone when the result would not be one closed solid
  stand_up         turn it upright, scale it to a height and give it something flat to stand on:
                   "flat" cuts a thin flat base, "tilt" first turns it onto its steadiest resting face within a
                   limit (say tail curl and crayon tip) and cuts flat feet there, "plinth" joins it to an oval base
  stability        is the centre of mass over the part that rests on the bed, and by how many mm
  overhang_report  faces underneath that lean more than 45 degrees from vertical, by height band
  split_with_peg   cuts it in two at a height (the narrowest neck by default), with a round peg and a small key peg
                   on the lower part and matching sockets, 0.2 mm larger all round, in the upper part

The thresholds come from GKod's own print checks (checks/src/limits.ts): a face is steep as in steepFaces in
checks/src/overhang.ts, and a face rests on the bed as in bedFaces in checks/src/base.ts. No booleans are needed: every
join (cap, plinth, peg, socket) shares its corner points with the loops it closes, so each result is one closed solid."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from scipy.ndimage import distance_transform_edt
from scipy.spatial import ConvexHull, QhullError

from .meshops import (
    Mesh,
    compact,
    concatenate,
    cut,
    edge_report,
    face_components,
    flat_faces,
    is_closed,
    orient_outward,
    read_triangles,
    safe_level,
    section_area,
    section_segments,
    weld,
)

# The owner's printer: Anycubic Kobra 2 Neo build volume, mm.
KOBRA_2_NEO_BED = (220.0, 220.0, 250.0)

# From checks/src/limits.ts, so this layer and GKod's check agree.
OVERHANG_DEG = 45.0  # DEFAULT_OVERHANG_DEG
OVERHANG_TOLERANCE_DEG = 0.01  # OVERHANG_TOLERANCE_DEG
NEAR_BED_MM = 1.0  # NEAR_BED_MM: a face underneath this close to the bed sags onto it harmlessly
BED_LAYER_MM = 0.05  # BED_LAYER_MM: faces this close to the lowest point rest on the bed
MIN_CONTACT_MM2 = 20.0  # MIN_CONTACT_MM2
MIN_CONTACT_SHARE = 0.01  # MIN_CONTACT_SHARE of the footprint


# ---------------------------------------------------------------- 1. load and clean


def load_and_clean(source: str | Path | Mesh) -> tuple[Mesh, dict]:
    """The largest piece of the mesh in a file (STL, OBJ or 3MF) or of a Mesh, welded and wound outward."""
    if isinstance(source, Mesh):
        mesh = weld(source.triangles())
    else:
        mesh = weld(read_triangles(source))
    mesh, turned = orient_outward(mesh)
    labels = face_components(mesh)
    t = mesh.triangles() - mesh.vertices.mean(0)
    vol = np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])) / 6
    piece_vol = np.bincount(labels, weights=vol)
    piece_faces = np.bincount(labels)
    pieces = np.flatnonzero(piece_faces)
    best = int(pieces[np.argmax(np.abs(piece_vol[pieces]))])
    kept = compact(Mesh(mesh.vertices, mesh.faces[labels == best]))
    edges = edge_report(kept)
    report = {
        "pieces": int(len(pieces)),
        "dropped_pieces": int(len(pieces) - 1),
        "faces": int(len(kept.faces)),
        "vertices": int(len(kept.vertices)),
        "turned_faces": turned,
        "watertight": edges["watertight"],
        "winding_consistent": edges["winding_consistent"],
        "open_edges": edges["open_edges"],
        "volume": round(kept.volume, 3),
        "size": [round(float(x), 3) for x in kept.extents],
    }
    return kept, report


# ---------------------------------------------------------------- 1b. lighter

# About a 15 MB STL. An image-to-3D model's raw mesh is often a million faces or more (a 55 MB STL), too heavy for the
# web page's viewer and slicer, and far finer than a 0.4 mm nozzle prints.
FACE_TARGET = 300_000
AGGRESSIVENESS = (7, 5, 3)  # fast-simplification agg values tried in turn, the library default first


def reduce_faces(mesh: Mesh, target: int = FACE_TARGET, max_volume_change: float = 0.01) -> tuple[Mesh, dict]:
    """About target faces, the shape kept: quadric edge collapse by fast-simplification (MIT; a wrapper of Sven
    Forstmann's Fast-Quadric-Mesh-Simplification, MIT). The result must still be one closed solid, read the way an STL
    is read back (corners welded), with its volume within max_volume_change of the original; otherwise the mesh is kept
    as it was and the report's warning says why. target 0 (or a mesh already that light) keeps every face."""
    faces = int(len(mesh.faces))
    info: dict = {"faces_before": faces, "target": int(target), "reduced": False, "faces_after": faces}
    if target <= 0 or faces <= target:
        return mesh, info
    try:
        import fast_simplification
    except ImportError:
        info["warning"] = "fast-simplification is not installed, so every face was kept"
        return mesh, info
    began = time.monotonic()
    problem = None
    # agg is how hard the collapse pushes; the library's default (7) can leave a few bad edges on a heavy mesh,
    # so a gentler pass is tried before giving up (the first real multi-view run needed 5).
    for agg in AGGRESSIVENESS:
        points, tris = fast_simplification.simplify(mesh.vertices, mesh.faces.astype(np.int32),
                                                    target_count=int(target), agg=agg)
        out = weld(np.asarray(points, dtype=np.float64)[np.asarray(tris, dtype=np.int64)])
        change = (out.volume - mesh.volume) / mesh.volume if len(out.faces) and mesh.volume else math.inf
        problem = None
        if not len(out.faces) or not is_closed(out):
            problem = "the result was not closed"
        elif len(np.unique(face_components(out))) != 1:
            problem = "the result fell into pieces"
        elif abs(change) > max_volume_change:
            problem = f"the volume changed by {change:+.1%}"
        if not problem:
            break
    info["seconds"] = round(time.monotonic() - began, 1)
    if problem:
        info["warning"] = f"the face reduction was undone ({problem}), so every face was kept"
        return mesh, info
    info.update(reduced=True, faces_after=int(len(out.faces)), volume_change=round(float(change), 6),
                method="quadric edge collapse (fast-simplification)", agg=agg)
    return out, info


# ---------------------------------------------------------------- helpers


def rotation_between(a, b) -> np.ndarray:
    """The rotation that turns direction a onto direction b."""
    a = np.asarray(a, float) / np.linalg.norm(a)
    b = np.asarray(b, float) / np.linalg.norm(b)
    v = np.cross(a, b)
    c = float(np.dot(a, b))
    if c < -1 + 1e-12:  # opposite: half a turn about any axis square to a
        axis = np.cross(a, [1.0, 0, 0])
        if np.linalg.norm(axis) < 1e-6:
            axis = np.cross(a, [0, 1.0, 0])
        axis /= np.linalg.norm(axis)
        return 2 * np.outer(axis, axis) - np.eye(3)
    vx = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
    return np.eye(3) + vx + vx @ vx / (1 + c)


AXES = {"z": (0, 0, 1), "-z": (0, 0, -1), "y": (0, 1, 0), "-y": (0, -1, 0), "x": (1, 0, 0), "-x": (-1, 0, 0)}


def _hull2d(points: np.ndarray) -> np.ndarray | None:
    """Corners of the convex hull, counter-clockwise; None when the points are a point or a line."""
    pts = np.unique(np.round(points, 9), axis=0)
    if len(pts) < 3:
        return None
    try:
        h = ConvexHull(pts)
    except QhullError:
        return None
    return pts[h.vertices]


def _margin(p: np.ndarray, hull: np.ndarray | None, fallback_pts: np.ndarray | None = None) -> float:
    """Signed distance from p to the edge of a convex polygon: positive inside."""
    if hull is None:
        if fallback_pts is None or len(fallback_pts) == 0:
            return -math.inf
        return -float(np.min(np.linalg.norm(fallback_pts - p, axis=1)))
    a, b = hull, np.roll(hull, -1, axis=0)
    e = b - a
    length = np.linalg.norm(e, axis=1)
    inside = (e[:, 0] * (p[1] - a[:, 1]) - e[:, 1] * (p[0] - a[:, 0])) / length
    if np.all(inside >= 0):
        return float(inside.min())
    t = np.clip(((p - a) * e).sum(1) / length**2, 0, 1)
    nearest = a + t[:, None] * e
    return -float(np.min(np.linalg.norm(nearest - p, axis=1)))


def _resting_margin(mesh: Mesh, band: float) -> tuple[float, float]:
    """How well the mesh would rest on its lowest points (those within band of the bottom): the centre of mass
    margin over their hull, and the smaller footprint size, both in the mesh's units."""
    v = mesh.vertices
    low = v[v[:, 2] <= v[:, 2].min() + band][:, :2]
    com = mesh.center_mass()[:2]
    size = np.ptp(v[:, :2], axis=0)
    return _margin(com, _hull2d(low), low), float(size.min())


def find_up(mesh: Mesh) -> str:
    """The axis that points up. +Z if the model already stands on its -Z side, else +Y (the glTF convention many
    image-to-3D models use), else whichever of the six sides it rests on most steadily."""
    best, best_score = "z", -math.inf
    for name in ("z", "y", "-z", "-y", "x", "-x"):
        m = mesh.transformed(rotation_between(AXES[name], (0, 0, 1)))
        margin, size = _resting_margin(m, 0.02 * m.extents[2])
        score = margin / size if size > 0 else -math.inf
        if name in ("z", "y") and score >= 0.15:
            return name
        if score > best_score:
            best, best_score = name, score
    return best


def tilt_rotation(mesh: Mesh, max_tilt_deg: float = 40.0) -> tuple[np.ndarray, dict]:
    """The rotation (within max_tilt_deg of upright) that sets the mesh on its steadiest support polygon:
    a face of its convex hull with the centre of mass above it, with the widest margin."""
    v = mesh.vertices
    hull = ConvexHull(v)
    com = mesh.center_mass()
    eq = hull.equations  # outward normal (3) and offset
    keys = np.round(eq, 6)
    _, group = np.unique(keys, axis=0, return_inverse=True)
    best = (np.eye(3), {"tilt_deg": 0.0, "margin": _resting_margin(mesh, 1e-6 * mesh.extents[2])[0]})
    best_margin = best[1]["margin"]
    for g in np.unique(group):
        rows = np.flatnonzero(group == g)
        n = eq[rows[0], :3]
        tilt = math.degrees(math.acos(max(-1.0, min(1.0, -n[2]))))
        if tilt > max_tilt_deg:
            continue
        R = rotation_between(n, (0, 0, -1))
        pts = (v[np.unique(hull.simplices[rows])] @ R.T)[:, :2]
        margin = _margin((R @ com)[:2], _hull2d(pts), pts)
        if margin > best_margin + 1e-9:
            best_margin = margin
            best = (R, {"tilt_deg": round(tilt, 2), "margin": margin})
    return best


def _normalised(mesh: Mesh, scale: float) -> Mesh:
    """Scaled about the origin, then moved so the lowest point is at z = 0 and the footprint is centred on x = y = 0."""
    m = mesh.transformed(scale=scale)
    lo, hi = m.bounds
    m.vertices -= np.array([(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, lo[2]])
    return m


def _base_depth(mesh: Mesh, need_steady: bool) -> float:
    """How deep to cut the bottom off (mm) so the flat face is big enough to hold on the bed (GKod's flat-base rule
    with room to spare) and, when need_steady, the centre of mass stands over it."""
    zmin, height = float(mesh.vertices[:, 2].min()), float(mesh.extents[2])
    footprint = float(np.prod(mesh.extents[:2]))
    need = max(1.5 * MIN_CONTACT_MM2, 1.5 * MIN_CONTACT_SHARE * footprint)
    com = mesh.center_mass()[:2]
    best_depth, best_area = 0.6, -1.0
    for depth in (0.4, 0.6, 0.8, 1.0, 1.25, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 8.0):
        if depth > 0.08 * height:
            break
        level = safe_level(mesh, zmin + depth)
        area = section_area(mesh, level)
        steady = True
        if need_steady:
            segs = section_segments(mesh, level).reshape(-1, 2)
            steady = len(segs) > 0 and _margin(com, _hull2d(segs), segs) >= 1.0
        if area >= need and steady:
            return depth
        if area > best_area:
            best_depth, best_area = depth, area
    return best_depth


def _oval(points: np.ndarray, margin: float) -> tuple[np.ndarray, float, float, float]:
    """An ellipse around 2D points: aligned with their smallest bounding rectangle, through the farthest point,
    then grown by margin. Returns centre, semi-axes and angle."""
    hull = _hull2d(points)
    if hull is None:
        hull = points
    best = None
    edges = np.roll(hull, -1, axis=0) - hull
    for e in edges:
        ang = math.atan2(e[1], e[0])
        c, s = math.cos(ang), math.sin(ang)
        uv = hull @ np.array([[c, -s], [s, c]])
        lo, hi = uv.min(0), uv.max(0)
        area = float(np.prod(hi - lo))
        if best is None or area < best[0]:
            best = (area, ang, lo, hi)
    _, ang, lo, hi = best
    c, s = math.cos(ang), math.sin(ang)
    rot = np.array([[c, -s], [s, c]])
    mid_uv = (lo + hi) / 2
    half = np.maximum((hi - lo) / 2, 1e-6)
    uv = hull @ rot - mid_uv
    k = float(np.sqrt(((uv / half) ** 2).sum(1)).max())
    centre = rot @ mid_uv
    return centre, k * half[0] + margin, k * half[1] + margin, ang


def _ring(cx: float, cy: float, rx: float, ry: float, z: float, n: int, ang: float = 0.0) -> np.ndarray:
    t = np.linspace(0, 2 * np.pi, n, endpoint=False)
    c, s = math.cos(ang), math.sin(ang)
    x, y = rx * np.cos(t), ry * np.sin(t)
    return np.stack([cx + c * x - s * y, cy + s * x + c * y, np.full(n, z)], 1)


def _band(lo: np.ndarray, hi: np.ndarray, outward: bool = True) -> np.ndarray:
    """Faces joining two rings of equal length (indices), facing out from the axis (or in)."""
    n = len(lo)
    k = np.arange(n)
    k1 = (k + 1) % n
    if outward:
        f = [np.stack([lo[k], lo[k1], hi[k1]], 1), np.stack([lo[k], hi[k1], hi[k]], 1)]
    else:
        f = [np.stack([lo[k], hi[k1], lo[k1]], 1), np.stack([lo[k], hi[k], hi[k1]], 1)]
    return np.concatenate(f)


def _fan(centre: int, ring: np.ndarray, up: bool) -> np.ndarray:
    n = len(ring)
    k = np.arange(n)
    k1 = (k + 1) % n
    c = np.full(n, centre)
    return np.stack([c, ring[k], ring[k1]], 1) if up else np.stack([c, ring[k1], ring[k]], 1)


# ---------------------------------------------------------------- 2. stand up


@dataclass
class Standing:
    mesh: Mesh
    info: dict = field(default_factory=dict)


def stand_up(
    mesh: Mesh,
    height_mm: float,
    mode: str = "flat",
    up: str = "auto",
    base_mm: float | None = None,
    plinth_mm: float = 3.0,
    plinth_margin_mm: float = 5.0,
    max_tilt_deg: float = 40.0,
    plinth_shape: str = "oval",
    front: str | None = None,
) -> Standing:
    """Upright, height_mm tall in all (the plinth included), lowest face flat at z = 0, footprint centred on x = y = 0.
    front: the input's axis that faces the camera that took the picture; it is turned about the up axis to face -Y,
    the side the front view (and the site's viewer, from the front right) looks at. None leaves the turn as it is."""
    if mode not in ("flat", "tilt", "plinth"):
        raise ValueError(f"mode must be flat, tilt or plinth, not {mode!r}")
    up_axis = find_up(mesh) if up == "auto" else up
    turn = rotation_between(AXES[up_axis], (0, 0, 1))
    info: dict = {"mode": mode, "up": up_axis}
    if front is not None:
        facing = turn @ np.asarray(AXES[front], float)
        if abs(facing[2]) > 0.5:
            raise ValueError(f"the front axis ({front}) must be square to the up axis ({up_axis})")
        a = -math.pi / 2 - math.atan2(facing[1], facing[0])  # about z, from where it faces now to -y
        c, s = math.cos(a), math.sin(a)
        turn = np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]]) @ turn
        info["front"] = front
    m = mesh.transformed(turn)
    if mode == "tilt":
        R, tilt = tilt_rotation(m, max_tilt_deg)
        m = m.transformed(R)
        info["tilt_deg"] = tilt["tilt_deg"]
    lift = plinth_mm if mode == "plinth" else 0.0
    figure = height_mm - lift
    if figure <= 0:
        raise ValueError("the height must be more than the plinth")
    raw = float(m.extents[2])
    depth = base_mm if base_mm is not None else _base_depth(_normalised(m, figure / raw), need_steady=mode != "plinth")
    scaled = _normalised(m, (figure + depth) / raw)
    level = safe_level(scaled, depth)
    part, loops = cut(scaled, level, "above")
    part.vertices[:, 2] -= level
    exact = figure / float(part.vertices[:, 2].max())  # exact height: a change of a few parts per million
    part.vertices *= exact
    info["scale"] = round((figure + depth) / raw * exact, 6)
    info["base_cut_mm"] = round(depth, 3)
    info["base_area_mm2"] = round(section_area(scaled, level), 1)
    if mode == "plinth":
        com = scaled.center_mass()[:2] * exact
        result = _on_plinth(part, loops, plinth_mm, plinth_margin_mm, info, com=com, shape=plinth_shape)
    else:
        cap = flat_faces(part.vertices, [l[::-1] for l in loops], up=False)
        result = Mesh(part.vertices, np.concatenate([part.faces, cap]))
    lo, hi = result.bounds
    result.vertices[:, :2] -= (lo[:2] + hi[:2]) / 2
    info["size_mm"] = [round(float(x), 2) for x in result.extents]
    info["closed"] = is_closed(result)
    return Standing(result, info)


def _fibonacci(n: int) -> np.ndarray:
    """n directions spread evenly over the sphere."""
    k = np.arange(n) + 0.5
    phi = np.arccos(1 - 2 * k / n)
    theta = np.pi * (1 + 5**0.5) * k
    return np.stack([np.cos(theta) * np.sin(phi), np.sin(theta) * np.sin(phi), np.cos(phi)], 1)


def steep_area(mesh: Mesh, rotation: np.ndarray | None = None, deg: float = OVERHANG_DEG) -> float:
    """Area seen from below (mm²) of the faces steeper than deg, not counting those within 1 mm of the bed: GKod's face
    rule without its 5 mm held-up allowance, so an upper bound on what `gkod check` reports. Fast, numpy only."""
    normals, areas = mesh.face_normals()
    r = np.eye(3) if rotation is None else np.asarray(rotation)
    z = mesh.vertices @ r[2]
    nz = normals @ r[2]
    resting = z[mesh.faces].max(1) <= z.min() + NEAR_BED_MM
    limit = -math.sin(math.radians(min(90.0, deg + OVERHANG_TOLERANCE_DEG)))
    steep = (nz < limit) & (areas > 0) & ~resting
    return float((areas[steep] * -nz[steep]).sum())


def _steady_base(turned: Mesh, com: np.ndarray, floor_mm: float, max_depth_mm: float) -> tuple[float | None, float]:
    """The shallowest flat-base cut (up to max_depth_mm) that leaves enough flat area on the bed and the centre of mass
    at least floor_mm inside it: (depth, margin), or (None, best margin seen)."""
    zmin = float(turned.vertices[:, 2].min())
    need = max(1.5 * MIN_CONTACT_MM2, 1.5 * MIN_CONTACT_SHARE * float(np.prod(turned.extents[:2])))  # GKod's flat-base rule
    best = -math.inf
    for depth in (0.05, 0.6, 1.0, 1.5, 2.0, 3.0, 4.0, 5.0):  # 0.05: it already has a flat face down (a cut face)
        if depth > max_depth_mm:
            break
        level = safe_level(turned, zmin + depth)
        segs = section_segments(turned, level)
        if len(segs) == 0:
            continue
        area = float(-(segs[:, 0, 0] * segs[:, 1, 1] - segs[:, 1, 0] * segs[:, 0, 1]).sum() / 2)
        pts = segs.reshape(-1, 2)
        margin = _margin(com[:2], _hull2d(pts), pts)
        best = max(best, margin)
        if area >= need and margin >= floor_mm:
            return depth, margin
    return None, best


def _resting_downs(mesh: Mesh, com: np.ndarray, count: int = 30) -> np.ndarray:
    """Down directions of the poses the figure can rest in on its own: faces of its convex hull with the centre of
    mass above them (as tail curl, crayon tip and a foot), the widest margins first."""
    hull = ConvexHull(mesh.vertices)
    _, group = np.unique(np.round(hull.equations, 4), axis=0, return_inverse=True)
    found = []
    for g in np.unique(group):
        rows = np.flatnonzero(group == g)
        n = hull.equations[rows[0], :3]
        R = rotation_between(n, (0, 0, -1))
        pts = (mesh.vertices[np.unique(hull.simplices[rows])] @ R.T)[:, :2]
        margin = _margin((R @ com)[:2], _hull2d(pts), pts)
        if margin > 0:
            found.append((margin, n))
    found.sort(key=lambda t: -t[0])
    return np.array([n for _, n in found[:count]]).reshape(-1, 3)


def best_orientation(mesh: Mesh, directions: int = 40, floor_mm: float = 2.0, shortlist: int = 8,
                     use_gkod: bool = True, max_depth_mm: float = 3.0, resting_poses: bool = True) -> tuple[np.ndarray, dict]:
    """The rotation that leaves the least area to sag, among the mesh as it is, 6 axis turns and `directions` more
    spread over the sphere. Only steady poses count: a flat base cut at most max_depth_mm deep must leave the centre of
    mass at least floor_mm inside it. Every pose is ranked by steep_area; the best few are then measured by GKod's own
    overhang check (with its 5 mm held-up rule) when Node is here, so the numbers match `gkod check`."""
    from . import gkodcheck

    com = mesh.center_mass()
    downs = np.concatenate([[[0, 0, -1.0]], [[0, 0, 1.0], [1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0]], _fibonacci(directions)]
                           + ([_resting_downs(mesh, com)] if resting_poses else []))
    poses = []
    for d in downs:
        R = rotation_between(d, (0, 0, -1))
        depth, margin = _steady_base(mesh.transformed(R), R @ com, floor_mm, max_depth_mm)
        poses.append({"R": R, "down": d, "estimate": steep_area(mesh, R), "margin": margin, "depth": depth})
    steady = sorted([p for p in poses[1:] if p["depth"] is not None], key=lambda p: p["estimate"])
    short = [poses[0]] + steady[:shortlist]
    exact = gkodcheck.check(mesh, [p["R"] for p in short]) if use_gkod else None
    if exact is not None:
        scores, method = [e["sag_area_mm2"] for e in exact], "gkod check (5 mm held-up rule)"
    else:
        scores, method = [p["estimate"] for p in short], "steep faces (GKod's checks not available)"
    allowed = [i for i in range(len(short)) if i > 0 or short[0]["depth"] is not None]
    best = min(allowed, key=lambda i: scores[i]) if allowed else 0
    pick = short[best]
    return pick["R"], {
        "method": method,
        "as_is_mm2": round(scores[0], 1),
        "best_mm2": round(scores[best], 1),
        "turned_deg": round(math.degrees(math.acos(max(-1.0, min(1.0, -float(pick["down"][2]))))), 1),
        "down_was": [round(float(x), 3) for x in pick["down"]],
        "poses_tried": len(poses),
        "steady_poses": len(steady),
        "margin_mm": round(float(pick["margin"]), 2),
        "base_cut_mm": pick["depth"],
    }


def _cut_flat(mesh: Mesh, depth: float) -> Mesh:
    """Cuts the bottom depth mm off, caps it flat at z = 0 and centres the footprint on x = y = 0."""
    level = safe_level(mesh, float(mesh.vertices[:, 2].min()) + depth)
    part, loops = cut(mesh, level, "above")
    part.vertices[:, 2] -= level
    out = Mesh(part.vertices, np.concatenate([part.faces, flat_faces(part.vertices, [l[::-1] for l in loops], up=False)]))
    lo, hi = out.bounds
    out.vertices[:, :2] -= (lo[:2] + hi[:2]) / 2
    return out


def orient_for_print(mesh: Mesh, floor_mm: float = 2.0, directions: int = 40, use_gkod: bool = True) -> Standing:
    """Turns a closed figure (in mm) to the steady pose with the least area to sag, then cuts a flat base there."""
    R, info = best_orientation(mesh, directions=directions, floor_mm=floor_mm, use_gkod=use_gkod)
    turned = mesh.transformed(R)
    turned.vertices[:, 2] -= turned.vertices[:, 2].min()
    depth = info["base_cut_mm"] or _base_depth(turned, need_steady=True)
    out = _cut_flat(turned, depth)
    info.update({"rotation": np.round(R, 6).tolist(), "base_cut_mm": depth, "size_mm": [round(float(x), 2) for x in out.extents],
                 "closed": is_closed(out)})
    return Standing(out, info)


def _plinth_outline(contact: np.ndarray, com: np.ndarray, margin: float, shape: str):
    """An oval (or circle) around the points that touch the plinth and the centre of mass, margin mm clear of all of
    them; grown until the centre of mass is at least margin inside its edge."""
    pts = np.vstack([contact, com[None]])
    for grow in range(20):
        m = margin + 2.0 * grow
        if shape == "round":
            lo, hi = pts.min(0), pts.max(0)
            centre = (lo + hi) / 2
            radius = float(np.linalg.norm(pts - centre, axis=1).max()) + m
            centre, a, b, ang = centre, radius, radius, 0.0
        else:
            centre, a, b, ang = _oval(pts, m)
        ring = _ring(centre[0], centre[1], a, b, 0.0, 128, ang)[:, :2]
        if _margin(com, ring) >= margin:
            break
    return centre, a, b, ang


def _on_plinth(part: Mesh, loops: list[np.ndarray], thickness: float, margin: float, info: dict,
               com: np.ndarray | None = None, shape: str = "oval") -> Mesh:
    """Sets the cut figure on a base sized to the points that touch it (plus margin): the base's top face has the
    figure's cut loops as holes, so the two are one closed solid."""
    part.vertices[:, 2] += thickness
    contact = np.concatenate([part.vertices[l, :2] for l in loops])
    com = contact.mean(0) if com is None else np.asarray(com, float)[:2]
    centre, a, b, ang = _plinth_outline(contact, com, margin, shape)
    n = 128
    nv = len(part.vertices)
    top = _ring(centre[0], centre[1], a, b, thickness, n, ang)
    bottom = _ring(centre[0], centre[1], a, b, 0.0, n, ang)
    verts = np.concatenate([part.vertices, top, bottom])
    top_idx, bot_idx = np.arange(nv, nv + n), np.arange(nv + n, nv + 2 * n)
    top_faces = flat_faces(verts, [top_idx] + [l[::-1] for l in loops], up=True)
    k = np.arange(1, n - 1)
    bottom_faces = np.stack([np.full(n - 2, bot_idx[0]), bot_idx[k + 1], bot_idx[k]], 1)  # the oval is convex: a fan
    faces = np.concatenate([part.faces, top_faces, _band(bot_idx, top_idx), bottom_faces])
    info["plinth_mm"] = {"shape": shape, "length": round(float(2 * a), 1), "width": round(float(2 * b), 1),
                         "thickness": thickness}
    return Mesh(verts, faces)


def add_plinth(mesh: Mesh, thickness: float = 3.0, margin: float = 5.0, shape: str = "oval",
               trim: float = 0.3) -> tuple[Mesh, dict]:
    """Puts a closed part that stands on a flat base onto a plinth sized to its contact points: trims trim mm off the
    base to get its outline, then joins it to the plinth as one solid. Height grows by thickness - trim."""
    level = safe_level(mesh, float(mesh.vertices[:, 2].min()) + trim)
    part, loops = cut(mesh, level, "above")
    part.vertices[:, 2] -= level
    info: dict = {}
    out = _on_plinth(part, loops, thickness, margin, info, com=mesh.center_mass()[:2], shape=shape)
    return out, info["plinth_mm"]


# ---------------------------------------------------------------- 3. stability


def stability(mesh: Mesh) -> dict:
    """Whether the centre of mass stands over the part that rests on the bed, and by how many mm (negative: outside).
    Resting faces as in GKod's bedFaces (checks/src/base.ts): facing down, within 0.05 mm of the lowest point."""
    normals, areas = mesh.face_normals()
    tri = mesh.triangles()
    zmin = float(mesh.vertices[:, 2].min())
    on_bed = (normals[:, 2] < 0) & (tri[:, :, 2].max(1) <= zmin + BED_LAYER_MM)
    contact = float((areas[on_bed] * -normals[on_bed, 2]).sum())
    pts = tri[on_bed].reshape(-1, 3)[:, :2]
    if len(pts) == 0:
        pts = mesh.vertices[mesh.vertices[:, 2] <= zmin + BED_LAYER_MM][:, :2]
    com = mesh.center_mass()
    hull = _hull2d(pts)
    margin = _margin(com[:2], hull, pts)
    hull_area = 0.0 if hull is None else float(ConvexHull(hull).volume)
    return {
        "stable": bool(margin > 0),
        "margin_mm": round(margin, 2),
        "centre_of_mass": [round(float(x), 2) for x in com],
        "contact_mm2": round(contact, 1),
        "base_polygon_mm2": round(hull_area, 1),
    }


# ---------------------------------------------------------------- 4. overhangs


def overhang_report(mesh: Mesh, deg: float = OVERHANG_DEG, band_mm: float = 5.0) -> dict:
    """Faces underneath that lean more than deg from vertical, by height band above the bed.

    Same face rule as steepFaces and restingFaces in checks/src/overhang.ts: steep when the normal's z is below
    -sin(deg + 0.01 degrees); faces whose corners are all within 1 mm of the lowest point are left out (they sag onto
    the bed). GKod's check then lets small areas and areas held up within 5 mm pass (checks/src/support.ts); this
    report does not, so it counts every steep face."""
    normals, areas = mesh.face_normals()
    tri = mesh.triangles()
    zmin = float(mesh.vertices[:, 2].min())
    resting = tri[:, :, 2].max(1) <= zmin + NEAR_BED_MM
    limit = -math.sin(math.radians(min(90.0, deg + OVERHANG_TOLERANCE_DEG)))
    steep = (normals[:, 2] < limit) & (areas > 0) & ~resting
    heights = tri[steep, :, 2].mean(1) - zmin
    band = np.floor(heights / band_mm).astype(int)
    bands = []
    for k in np.unique(band):
        sel = band == k
        bands.append({
            "from_mm": round(float(k * band_mm), 2),
            "to_mm": round(float((k + 1) * band_mm), 2),
            "area_mm2": round(float(areas[steep][sel].sum()), 1),
            "faces": int(sel.sum()),
        })
    total = float(areas[steep].sum())
    return {
        "deg": deg,
        "faces": int(steep.sum()),
        "area_mm2": round(total, 1),
        "share_of_surface": round(total / float(areas.sum()), 4) if areas.sum() else 0.0,
        "bands": bands,
        "worst_band": max(bands, key=lambda b: b["area_mm2"]) if bands else None,
        "steep": steep,
    }


def support_report(mesh: Mesh, band_mm: float = 5.0, use_gkod: bool = True) -> dict:
    """What is left to hold up, by height band, and a suggested support setting line for Anycubic Slicer Next.
    Uses GKod's own overhang check (its 5 mm held-up rule) when Node is here, else every steep face."""
    from . import gkodcheck

    exact = gkodcheck.check(mesh, band_mm=band_mm) if use_gkod else None
    if exact is not None:
        bands, total, method = exact[0]["bands"], exact[0]["sag_area_mm2"], "gkod check (5 mm held-up rule)"
    else:
        r = overhang_report(mesh, band_mm=band_mm)
        bands = [{k: b[k] for k in ("from_mm", "to_mm", "area_mm2")} for b in r["bands"]]
        total, method = r["area_mm2"], "steep faces (GKod's checks not available)"
    if total <= 0:
        line = "Anycubic Slicer Next: supports off; nothing underneath would sag."
    else:
        interface = 1 if max(b["area_mm2"] for b in bands) >= 500 else 0
        line = (
            "Anycubic Slicer Next, Support: enable support on; type tree(auto); threshold angle 45 deg; "
            f"top Z distance 0.25 mm (0.3 if hard to remove); support/object XY distance 0.7 mm (0.6-0.8); "
            f"top interface layers {interface} (0-1){'; a big flat underside, so 1 gives a cleaner face' if interface else ''}."
        )
    return {"method": method, "total_mm2": round(float(total), 1), "bands": bands, "slicer_settings": line}


def support_text(name: str, report: dict) -> str:
    rows = [f"{name}: {report['total_mm2']:.0f} mm² would sag without supports ({report['method']})"]
    rows += [f"  {b['from_mm']:>5.0f} to {b['to_mm']:>3.0f} mm above the bed: {b['area_mm2']:>7.1f} mm²" for b in report["bands"]]
    rows.append(report["slicer_settings"])
    return "\n".join(rows) + "\n"


# ---------------------------------------------------------------- 5. split with a peg


@dataclass
class Peg:
    diameter: float = 6.0
    clearance: float = 0.2  # all round, so the socket is 6.4 mm across
    length: float = 8.0
    key_diameter: float = 3.0
    key_length: float = 4.0
    wall: float = 1.2  # material kept around a socket
    end_gap: float = 0.4  # socket deeper than the peg is long
    chamfer: float = 0.5
    segments: int = 48


@dataclass
class Split:
    parts: list[Mesh]  # print poses: lower part on its base, upper part on its cut face
    assembled: list[Mesh]  # where the parts sit when put together
    info: dict  # rounded, for reports
    cut_z: float = 0.0  # exact, in the assembled pose
    peg_xy: tuple = (0.0, 0.0)
    key_xy: tuple = (0.0, 0.0)


def _inside(segs: np.ndarray, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
    """Which grid points lie inside a cross-section (even-odd rule, row by row)."""
    mask = np.zeros((len(ys), len(xs)), dtype=bool)
    if len(segs) == 0:
        return mask
    x1, y1, x2, y2 = segs[:, 0, 0], segs[:, 0, 1], segs[:, 1, 0], segs[:, 1, 1]
    for j, y in enumerate(ys):
        sel = (y1 > y) != (y2 > y)
        if not sel.any():
            continue
        xi = np.sort(x1[sel] + (y - y1[sel]) * (x2[sel] - x1[sel]) / (y2[sel] - y1[sel]))
        mask[j] = np.searchsorted(xi, xs) % 2 == 1
    return mask


def _peg_spots(mesh: Mesh, level: float, peg: Peg) -> dict | None:
    """Where the peg and the key peg go at a cut level: the spots with the most material around them in every
    cross-section the sockets reach into. None when there is no room."""
    segs = section_segments(mesh, level)
    if len(segs) == 0:
        return None
    pts = segs.reshape(-1, 2)
    lo, hi = pts.min(0) - 1, pts.max(0) + 1
    px = max(0.2, float((hi - lo).max()) / 500)
    xs = np.arange(lo[0], hi[0], px) + px / 2
    ys = np.arange(lo[1], hi[1], px) + px / 2
    base = _inside(segs, xs, ys)

    def clearance(depth: float) -> np.ndarray:
        c = distance_transform_edt(base) * px
        for h in np.linspace(0, depth + peg.wall, 7)[1:]:
            z = safe_level(mesh, level + h)
            c = np.minimum(c, distance_transform_edt(_inside(section_segments(mesh, z), xs, ys)) * px)
        return c - px / 2

    r, rk = peg.diameter / 2, peg.key_diameter / 2
    main = clearance(peg.length + peg.end_gap)
    key = clearance(peg.key_length + peg.end_gap)
    main_ok = np.argwhere(main >= r + peg.clearance + peg.wall)
    key_ok = np.argwhere(key >= rk + peg.clearance + peg.wall)
    if len(main_ok) == 0 or len(key_ok) == 0:
        return None
    apart = r + rk + 2 * peg.clearance + peg.wall  # one wall between the two sockets
    key_xy = np.stack([xs[key_ok[:, 1]], ys[key_ok[:, 0]]], 1)
    key_far = _hull2d(key_xy)
    key_far = key_xy if key_far is None else key_far
    # The peg goes where there is most room and the key still fits beside it.
    for j, i in main_ok[np.argsort(-main[main_ok[:, 0], main_ok[:, 1]], kind="stable")]:
        c = np.array([xs[i], ys[j]])
        if np.linalg.norm(key_far - c, axis=1).max() < apart:
            continue
        dist = np.linalg.norm(key_xy - c, axis=1)
        room = key[key_ok[:, 0], key_ok[:, 1]]
        score = np.where(dist >= apart, room - 0.01 * dist, -np.inf)
        best = int(np.argmax(score))
        return {"peg": (float(c[0]), float(c[1])), "key": (float(key_xy[best, 0]), float(key_xy[best, 1])),
                "room_mm": round(float(main[j, i]), 2)}
    return None


def find_neck(mesh: Mesh, peg: Peg | None = None, lo: float = 0.3, hi: float = 0.85, steps: int = 40) -> tuple[float, dict]:
    """The narrowest cross-section between lo and hi of the height that has room for the peg and its sockets and
    leaves the upper part in one piece. Scans section areas and tries the narrowest spots first."""
    peg = peg or Peg()
    zmin, zmax = float(mesh.vertices[:, 2].min()), float(mesh.vertices[:, 2].max())
    height = zmax - zmin
    top = min(zmin + hi * height, zmax - peg.length - peg.end_gap - peg.wall - 1.0)
    zs = np.linspace(zmin + lo * height, top, steps)
    areas = np.array([section_area(mesh, safe_level(mesh, z)) for z in zs])
    minima = [k for k in range(len(zs)) if (k == 0 or areas[k] <= areas[k - 1]) and (k == len(zs) - 1 or areas[k] <= areas[k + 1])]
    order = sorted(minima, key=lambda k: areas[k]) + sorted(set(range(len(zs))) - set(minima), key=lambda k: areas[k])
    for k in order:
        level = safe_level(mesh, float(zs[k]))
        spots = _peg_spots(mesh, level, peg)
        if spots is None:
            continue
        upper, _ = cut(mesh, level, "above")
        if len(np.unique(face_components(upper))) != 1:
            continue
        spots["area_mm2"] = round(float(areas[k]), 1)
        return level, spots
    raise ValueError("no cut height has room for the peg and leaves the top in one piece")


def _bed_contact(mesh: Mesh, bed: float) -> float:
    """Area (mm²) of the faces that rest on the bed at height bed, as GKod's bedFaces counts them."""
    normals, areas = mesh.face_normals()
    on = (normals[:, 2] < 0) & (mesh.triangles()[:, :, 2].max(1) <= bed + BED_LAYER_MM)
    return float((areas[on] * -normals[on, 2]).sum())


def _pieces(mesh: Mesh) -> int:
    return len(np.unique(face_components(mesh))) if len(mesh.faces) else 0


def _main_directions(mesh: Mesh, tilt_deg: float) -> list[np.ndarray]:
    """Cut-plane normals: both ways along each main axis of the figure and +z, each also tilted by tilt_deg four ways."""
    v = mesh.vertices[:: max(1, len(mesh.vertices) // 20000)]
    _, _, axes = np.linalg.svd(v - v.mean(0), full_matrices=False)
    t = math.radians(tilt_deg)
    out: list[np.ndarray] = []
    for base in [np.array([0, 0, 1.0])] + [s * a for a in axes for s in (1, -1)]:
        others = [a for a in axes if abs(float(np.dot(a, base))) < 0.9][:2]
        if len(others) < 2:
            others = [np.cross(base, [1.0, 0, 0]) if abs(base[0]) < 0.9 else np.cross(base, [0, 1.0, 0])]
            others.append(np.cross(base, others[0]))
        for d in [base] + [math.cos(t) * base + s * math.sin(t) * b for b in others for s in (1, -1)]:
            d = d / np.linalg.norm(d)
            if all(float(np.dot(d, e)) < 0.995 for e in out):
                out.append(d)
    return out


def find_split(mesh: Mesh, peg: Peg | None = None, tilt_deg: float = 25.0, steps: int = 24, lo: float = 0.25,
               hi: float = 0.85, shortlist: int = 6) -> tuple[np.ndarray, float, dict, dict]:
    """The cut plane for a real neck: scans planes square to the figure's main axes (and tilted ones) for narrow
    cross-sections that leave both parts in one piece, then scores each by section area, how compact the upper part
    (the head) is, and the overhang each part has as it prints (lower part as it stands, upper part on its cut face).
    Returns the plane normal, the cut level in the frame where that normal points up, the peg spots, and the scores."""
    peg = peg or Peg()
    total_v, total_a = mesh.volume, mesh.area
    ref = total_v ** (2 / 3)
    bed = float(mesh.vertices[:, 2].min())
    contact = _bed_contact(mesh, bed)
    found = []
    for n in _main_directions(mesh, tilt_deg):
        R = rotation_between(n, (0, 0, 1))
        m = mesh.transformed(R)
        z0, z1 = float(m.vertices[:, 2].min()), float(m.vertices[:, 2].max())
        top = min(z0 + hi * (z1 - z0), z1 - peg.length - peg.end_gap - peg.wall - 1.0)
        if top <= z0 + lo * (z1 - z0):
            continue
        zs = np.linspace(z0 + lo * (z1 - z0), top, steps)
        areas = np.array([section_area(m, safe_level(m, z)) for z in zs])
        minima = [k for k in range(1, len(zs) - 1) if areas[k] < areas[k - 1] and areas[k] <= areas[k + 1]]
        for k in sorted(minima, key=lambda k: areas[k])[:2]:
            level = safe_level(m, float(zs[k]))
            upper, _ = cut(m, level, "above")
            lower, _ = cut(m, level, "below")
            if _pieces(upper) != 1 or _pieces(lower) != 1:
                continue
            if _bed_contact(upper.transformed(R.T), bed) > 0.25 * contact:
                continue  # the lower part keeps (most of) the base it stands on; a crayon tip may touch on the head side
            t = upper.triangles() - np.array([0, 0, level])  # cap lies in the plane, so it adds no volume
            v_up = float(np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])).sum() / 6)
            share = v_up / total_v
            if not 0.03 <= share <= 0.5:
                continue
            compact = 36 * math.pi * v_up**2 / (upper.area + areas[k]) ** 3
            found.append({"n": n, "R": R, "level": level, "area": float(areas[k]), "share": share, "compact": compact,
                          "upper": upper, "lower": lower, "m": m})
    if not found:
        raise ValueError("no cut plane leaves two one-piece parts with room for the peg")
    for f in found:
        f["shape_score"] = f["area"] / ref + (1 - f["compact"])
    best, best_score = None, math.inf
    for f in sorted(found, key=lambda f: f["shape_score"])[:shortlist]:
        spots = _peg_spots(f["m"], f["level"], peg)
        if spots is None:
            continue
        overhang = steep_area(f["lower"].transformed(f["R"].T)) + steep_area(f["upper"])
        peg_tilt = math.degrees(math.acos(max(-1.0, min(1.0, float(f["n"][2])))))
        score = f["shape_score"] + 3 * overhang / total_a + (0.3 if peg_tilt > 50 else 0.0)
        if score < best_score:
            best_score = score
            best = (f, spots, {"section_mm2": round(f["area"], 1), "head_share": round(f["share"], 3),
                               "head_compactness": round(f["compact"], 3), "overhang_mm2": round(overhang, 1),
                               "peg_tilt_deg": round(peg_tilt, 1), "score": round(score, 4),
                               "planes_scanned": len(_main_directions(mesh, tilt_deg)), "candidates": len(found)})
    if best is None:
        raise ValueError("no narrow cross-section has room for the peg and its sockets")
    f, spots, scores = best
    return f["n"], f["level"], spots, scores


def split_with_peg(mesh: Mesh, z: float | str = "auto", peg: Peg | None = None, gap_mm: float = 8.0,
                   plane: str = "level") -> Split:
    """Cuts a closed mesh into a lower part that carries a round peg and a key peg and an upper part with matching
    sockets. plane="level": a level cut at height z (or the narrowest level neck with z="auto"); plane="search": the
    best cut plane from find_split, tilted or not. The lower part prints as it stands on its base; the upper part on
    its flat cut face with the sockets opening at the bed."""
    peg = peg or Peg()
    normal = np.array([0, 0, 1.0])
    scores: dict = {}
    if plane == "search":
        normal, level, spots, scores = find_split(mesh, peg)
    elif z == "auto":
        level, spots = find_neck(mesh, peg)
    else:
        level = safe_level(mesh, float(z))
        spots = _peg_spots(mesh, level, peg)
        if spots is None:
            raise ValueError(f"no room for a {peg.diameter:g} mm peg at z = {float(z):g}")
    R = rotation_between(normal, (0, 0, 1))
    framed = mesh.transformed(R)
    lower = _with_pegs(framed, level, spots, peg).transformed(R.T)
    upper_framed = _with_sockets(framed, level, spots, peg)
    upper = upper_framed.transformed(R.T)
    upper_print = upper_framed.copy()
    upper_print.vertices[:, 2] -= level  # in the cut's own frame its cut face is its lowest face
    lower_print = lower.copy()
    lower_print.vertices[:, 2] -= lower_print.vertices[:, 2].min()
    parts = _side_by_side([lower_print, upper_print], gap_mm)
    pieces = [_pieces(p) for p in (lower, upper)]
    info = {
        "plane_normal": [round(float(x), 3) for x in normal],
        **scores,
        "cut_z_mm": round(level, 3),
        "peg_xy": [round(v, 2) for v in spots["peg"]],
        "key_xy": [round(v, 2) for v in spots["key"]],
        "room_mm": spots["room_mm"],
        "peg": {"diameter": peg.diameter, "socket_diameter": peg.diameter + 2 * peg.clearance, "length": peg.length,
                "key_diameter": peg.key_diameter, "key_length": peg.key_length},
        "closed": [is_closed(lower), is_closed(upper)],
        "pieces": pieces,
    }
    return Split(parts, [lower, upper], info, cut_z=level, peg_xy=spots["peg"], key_xy=spots["key"])


def _side_by_side(parts: list[Mesh], gap: float, bed=KOBRA_2_NEO_BED) -> list[Mesh]:
    """Lays the parts out in a row along x or along y, whichever fits the bed (else whichever is smaller)."""
    layouts = []
    for axis in (0, 1):
        other = 1 - axis
        sizes = [float(p.extents[axis]) for p in parts]
        pos = -(sum(sizes) + gap * (len(parts) - 1)) / 2
        out = []
        for p, s in zip(parts, sizes):
            lo, hi = p.bounds
            shift = np.zeros(3)
            shift[axis] = lo[axis] - pos
            shift[other] = (lo[other] + hi[other]) / 2
            q = p.copy()
            q.vertices -= shift
            out.append(q)
            pos += s + gap
        size = concatenate(out).extents
        layouts.append((not fits(concatenate(out), bed), float(size[:2].max()), out))
    return min(layouts, key=lambda t: (t[0], t[1]))[2]


def _with_pegs(mesh: Mesh, level: float, spots: dict, peg: Peg) -> Mesh:
    part, loops = cut(mesh, level, "below")
    verts = [part.vertices]
    nv = len(part.vertices)
    faces = [part.faces]
    holes = []
    n = peg.segments
    for (cx, cy), r, length in ((spots["peg"], peg.diameter / 2, peg.length), (spots["key"], peg.key_diameter / 2, peg.key_length)):
        ch = min(peg.chamfer, r / 3, length / 3)
        rings = [_ring(cx, cy, r, r, level, n), _ring(cx, cy, r, r, level + length - ch, n), _ring(cx, cy, r - ch, r - ch, level + length, n)]
        idx = [np.arange(nv + k * n, nv + (k + 1) * n) for k in range(3)]
        centre = nv + 3 * n
        verts += rings + [np.array([[cx, cy, level + length]])]
        faces += [_band(idx[0], idx[1]), _band(idx[1], idx[2]), _fan(centre, idx[2], up=True)]
        holes.append(idx[0][::-1])
        nv = centre + 1
    v = np.concatenate(verts)
    cap = flat_faces(v, [l[::-1] for l in loops] + holes, up=True)
    return Mesh(v, np.concatenate(faces + [cap]))


def _with_sockets(mesh: Mesh, level: float, spots: dict, peg: Peg) -> Mesh:
    widen = 1 / math.cos(math.pi / peg.segments)  # corners further out, so even the flats keep the full clearance
    holes = [(spots["peg"], (peg.diameter / 2 + peg.clearance) * widen, peg.length + peg.end_gap),
             (spots["key"], (peg.key_diameter / 2 + peg.clearance) * widen, peg.key_length + peg.end_gap)]
    return holes_above(mesh, level, holes, peg.segments)


def holes_above(mesh: Mesh, level: float, holes: list, n: int = 48) -> Mesh:
    """The part of a closed mesh above the level, capped flat, with blind round holes ((cx, cy), corner radius, depth)
    going up into it from the cut face."""
    part, loops = cut(mesh, level, "above")
    verts = [part.vertices]
    nv = len(part.vertices)
    faces = [part.faces]
    mouths = []
    for (cx, cy), rs, depth in holes:
        rings = [_ring(cx, cy, rs, rs, level, n), _ring(cx, cy, rs, rs, level + depth, n)]
        idx = [np.arange(nv, nv + n), np.arange(nv + n, nv + 2 * n)]
        centre = nv + 2 * n
        verts += rings + [np.array([[cx, cy, level + depth]])]
        faces += [_band(idx[0], idx[1], outward=False), _fan(centre, idx[1], up=False)]
        mouths.append(idx[0])
        nv = centre + 1
    v = np.concatenate(verts)
    cap = flat_faces(v, [l[::-1] for l in loops] + mouths, up=False)
    return Mesh(v, np.concatenate(faces + [cap]))


def holes_below(mesh: Mesh, level: float, holes: list, n: int = 48) -> Mesh:
    """The part below the level with blind holes going down into it from the cut face (holes_above, mirrored)."""
    flip = np.diag([1.0, -1.0, -1.0])
    mirrored = [((cx, -cy), rs, depth) for (cx, cy), rs, depth in holes]
    return holes_above(mesh.transformed(flip), -level, mirrored, n).transformed(flip)


# ---------------------------------------------------------------- the whole job


def fits(mesh: Mesh, bed=KOBRA_2_NEO_BED) -> bool:
    return bool(np.all(mesh.extents <= np.asarray(bed) + 0.01))


def plate(parts: list[Mesh]) -> Mesh:
    return concatenate(parts)
