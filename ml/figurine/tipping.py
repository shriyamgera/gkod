"""Does the figure stand on its plinth, or would a nudge tip it over?

  check   the centre of mass of the solid (figure and plinth, uniform material) against the footprint (the faces that
          rest on the bed, as in GKod's bedFaces): how far inside its nearest edge it lies, and the tipping angle, how
          far the figure can lean before its centre of mass passes that edge. It stands when the margin is at least
          3 mm (or 10 % of the footprint's narrowest width, when that is more) and the tipping angle at least 10
          degrees, so a bump on a shelf does not knock a tall figure over
  steady  when the check fails on a figure that stands on the print-ready layer's oval plinth, the plinth is rebuilt
          shifted under the centre of mass and grown as much as needed (at most GROW_CAP times its old length and
          width, and never past the bed); the figure itself is not touched. The report says what changed, and
          whether it now stands

The plinth is found as the faces that lie entirely within its thickness of the bottom (its top, side and bottom);
the figure's loops on its top face are kept, so the new plinth joins the figure as one closed solid, as before."""

from __future__ import annotations

import math

import numpy as np
from scipy.spatial import ConvexHull

from . import printprep as pp
from .meshops import Mesh, chain_loops, compact, flat_faces, is_closed

MARGIN_MM = 3.0
MARGIN_SHARE = 0.10  # of the footprint's narrowest width
MIN_ANGLE_DEG = 10.0  # the least tipping angle: a centre of mass h mm up needs h * tan(10 degrees) of margin
GROW_CAP = 1.6  # the oval may grow to this many times its old length and width
BED_CLEAR_MM = 5.0  # kept clear of the bed's edges
RING = 128  # points round the oval, as the print-ready layer makes it


def _min_width(hull: np.ndarray | None) -> float:
    """The narrowest width of a convex polygon (rotating calipers over its edges)."""
    if hull is None or len(hull) < 3:
        return 0.0
    a, b = hull, np.roll(hull, -1, axis=0)
    e = b - a
    length = np.linalg.norm(e, axis=1)
    ok = length > 1e-12
    n = np.stack([-e[ok, 1], e[ok, 0]], 1) / length[ok, None]
    reach = np.abs(np.einsum("eij,ej->ei", hull[None] - a[ok][:, None], n))  # each corner's distance from each edge
    return float(reach.max(1).min())


def _footprint(mesh: Mesh) -> np.ndarray:
    normals, _ = mesh.face_normals()
    tri = mesh.triangles()
    zmin = float(mesh.vertices[:, 2].min())
    on_bed = (normals[:, 2] < 0) & (tri[:, :, 2].max(1) <= zmin + pp.BED_LAYER_MM)
    pts = tri[on_bed].reshape(-1, 3)[:, :2]
    if len(pts) == 0:
        pts = mesh.vertices[mesh.vertices[:, 2] <= zmin + pp.BED_LAYER_MM][:, :2]
    return pts


def needed_margin(width: float, height: float = 0.0) -> float:
    """The margin a footprint width mm across needs under a centre of mass height mm up: 3 mm, 10 % of the width,
    and enough for a 10-degree tipping angle, whichever is most."""
    return max(MARGIN_MM, MARGIN_SHARE * width, height * math.tan(math.radians(MIN_ANGLE_DEG)))


def check(mesh: Mesh) -> dict:
    """Whether the centre of mass stands far enough inside the footprint, and the tipping angle (degrees; negative:
    it already falls over)."""
    com = mesh.center_mass()
    pts = _footprint(mesh)
    hull = pp._hull2d(pts)
    margin = pp._margin(com[:2], hull, pts)
    width = _min_width(hull)
    height = float(com[2] - mesh.vertices[:, 2].min())
    need = needed_margin(width, height)
    return {
        "stands": bool(margin >= need),
        "margin_mm": round(margin, 2),
        "needed_mm": round(need, 2),
        "tipping_angle_deg": round(math.degrees(math.atan2(margin, max(height, 1e-9))), 1),
        "needed_angle_deg": MIN_ANGLE_DEG,
        "centre_of_mass_mm": [round(float(x), 2) for x in com],
        "footprint_mm2": round(float(ConvexHull(hull).volume), 1) if hull is not None else 0.0,
        "footprint_width_mm": round(width, 1),
    }


def _ring_area(a: float, b: float, n: int = RING) -> float:
    return 0.5 * n * a * b * math.sin(2 * math.pi / n)


def _split_plinth(mesh: Mesh, thickness: float):
    """The figure (open at its loops on the plinth's top) and the old oval (centre, length, width, area), or None
    when the bottom of this mesh is not a plinth of that thickness."""
    v, f = mesh.vertices, mesh.faces
    zmin = float(v[:, 2].min())
    low = v[:, 2] <= zmin + thickness + 1e-5
    plinth = low[f].all(1)
    if not plinth.any() or plinth.all():
        return None
    bottom = v[np.unique(f[plinth])]
    bottom = bottom[bottom[:, 2] <= zmin + 1e-6][:, :2]
    if len(bottom) < 8:
        return None
    part = compact(Mesh(v, f[~plinth]))
    d = np.concatenate([part.faces[:, [0, 1]], part.faces[:, [1, 2]], part.faces[:, [2, 0]]])
    n = len(part.vertices)
    key = d[:, 0] * n + d[:, 1]
    back = d[:, 1] * n + d[:, 0]
    edge = d[~np.isin(key, back)]
    try:
        loops = chain_loops(edge[:, 0], edge[:, 1])
    except ValueError:
        return None
    rim = np.concatenate(loops) if loops else np.zeros(0, np.int64)
    if not len(rim) or np.abs(part.vertices[rim, 2] - (zmin + thickness)).max() > 1e-4:
        return None
    centre = bottom.mean(0)
    w, _ = np.linalg.eigh(np.cov((bottom - centre).T))
    half = np.sqrt(2 * np.maximum(w, 0))[::-1]  # an ellipse sampled evenly: variance a^2 / 2 along each axis
    hull = pp._hull2d(bottom)
    area = float(ConvexHull(hull).volume) if hull is not None else math.pi * half[0] * half[1]
    return part, loops, zmin, (centre, 2 * half[0], 2 * half[1], area)


def _with_plinth(part: Mesh, loops: list[np.ndarray], zmin: float, thickness: float, centre, a, b, ang) -> Mesh:
    """The figure on a new oval plinth, joined at its loops as the print-ready layer joins it."""
    nv = len(part.vertices)
    top = pp._ring(centre[0], centre[1], a, b, zmin + thickness, RING, ang)
    bottom = pp._ring(centre[0], centre[1], a, b, zmin, RING, ang)
    verts = np.concatenate([part.vertices, top, bottom])
    top_idx, bot_idx = np.arange(nv, nv + RING), np.arange(nv + RING, nv + 2 * RING)
    top_faces = flat_faces(verts, [top_idx] + [loop[::-1] for loop in loops], up=True)
    k = np.arange(1, RING - 1)
    bottom_faces = np.stack([np.full(RING - 2, bot_idx[0]), bot_idx[k + 1], bot_idx[k]], 1)
    return Mesh(verts, np.concatenate([part.faces, top_faces, pp._band(bot_idx, top_idx), bottom_faces]))


def steady(mesh: Mesh, thickness: float = 3.0, margin_mm: float = 5.0, bed=pp.KOBRA_2_NEO_BED) -> tuple[Mesh, dict]:
    """The figure on a plinth it does not tip off: unchanged when check() passes; else the oval shifted under the
    centre of mass and grown as needed, within GROW_CAP and the bed. Returns the mesh and the report."""
    before = check(mesh)
    report: dict = {**before, "changed": False}
    if before["stands"]:
        return mesh, report
    found = _split_plinth(mesh, thickness)
    if found is None:
        report["note"] = "its bottom is not an oval plinth this step can rebuild"
        return mesh, report
    part, loops, zmin, (old_centre, old_len, old_wid, old_area) = found
    total_v, total_c = mesh.volume, mesh.center_mass()
    plinth_v = old_area * thickness
    fig_v = total_v - plinth_v
    fig_c = (total_v * total_c - plinth_v * np.array([*old_centre, zmin + thickness / 2])) / fig_v
    contact = np.concatenate([part.vertices[loop, :2] for loop in loops])
    # the cap: GROW_CAP times the old oval, or the figure's own shadow plus the margin when that is more (a plinth
    # under the whole shadow always reaches the centre of mass), and never past the bed
    shadow = np.sort(np.ptp(part.vertices[:, :2], axis=0))[::-1]
    room = min(bed[:2]) - 2 * BED_CLEAR_MM
    cap_len = min(max(GROW_CAP * old_len, shadow[0] + 2 * margin_mm), room)
    cap_wid = min(max(GROW_CAP * old_wid, shadow[1] + 2 * margin_mm), room)
    circle = np.stack([np.cos(np.linspace(0, 2 * np.pi, 32, endpoint=False)),
                       np.sin(np.linspace(0, 2 * np.pi, 32, endpoint=False))], 1)

    def outline(target, rho):
        pts = np.vstack([contact, target + rho * circle])
        return pp._oval(pts, margin_mm)

    def assess(centre, a, b, ang):
        v_new = _ring_area(a, b) * thickness
        com = (fig_v * fig_c + v_new * np.array([*centre, zmin + thickness / 2])) / (fig_v + v_new)
        ring = pp._ring(centre[0], centre[1], a, b, 0.0, RING, ang)[:, :2]
        return pp._margin(com[:2], ring) - needed_margin(2 * min(a, b), com[2] - zmin), com

    def fits(a, b):
        return max(a, b) * 2 <= cap_len + 1e-9 and min(a, b) * 2 <= cap_wid + 1e-9

    def largest(make, hi):
        """make(x) for the largest x in [0, hi] whose outline is within the cap (it grows with x)."""
        lo = 0.0
        for _ in range(24):
            mid = (lo + hi) / 2
            if fits(*make(mid)[1:3]):
                lo = mid
            else:
                hi = mid
        return make(lo)

    # the oval round the contact and the centre of mass (as the print-ready layer would have made it, knowing where
    # the centre of mass of the whole is), then grown round a wider circle about it until the margin is met
    target, rho, best = total_c[:2], 0.0, None
    for _ in range(20):
        found_outline = outline(target, rho)
        if not fits(*found_outline[1:3]):
            if best is None:  # even the smallest is too big: moved as far towards the centre of mass as the cap lets
                middle = contact.mean(0)
                best = largest(lambda x: pp._oval(np.vstack([contact, middle + x * (target - middle)]), margin_mm), 1.0)
            else:
                best = largest(lambda x: outline(target, x), rho)
            break
        best = found_outline
        shortfall, com = assess(*best)
        if shortfall >= 0:
            break
        rho += -shortfall + 0.5
        target = com[:2]
    centre, a, b, ang = best
    out = _with_plinth(part, loops, zmin, thickness, centre, a, b, ang)
    lo_xy, hi_xy = out.bounds[:, :2]
    out.vertices[:, :2] -= (lo_xy + hi_xy) / 2
    if not is_closed(out):
        report["note"] = "the rebuilt plinth did not make a closed solid, so the old one was kept"
        return mesh, report
    after = check(out)
    report.update(after)
    report.update({
        "changed": True,
        "before": before,
        "plinth_mm": {"length": round(float(2 * max(a, b)), 1), "width": round(float(2 * min(a, b)), 1),
                      "thickness": thickness},
        "old_plinth_mm": {"length": round(float(old_len), 1), "width": round(float(old_wid), 1)},
        "moved_mm": round(float(np.linalg.norm(np.asarray(centre) - old_centre)), 1),
        "at_cap": bool(not after["stands"]),
    })
    return out, report
