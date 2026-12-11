"""Painted lines carved into the mesh, so a single-colour print shows them (GKOD_FIGURINE_INK=engrave, opt-in).

An image-to-3D model leaves painted eyes as plain bumps: the picture's black lid lines, pupils and mouth line are paint,
and one colour of plastic cannot show paint. engrave() finds that ink in the picture the mesh was made from and presses
it 0.4 mm into the surface, with a hole 2 mm across in each pupil, so the lines show by shadow. Only vertices move and
faces near the ink are split, so the mesh stays one closed solid.

  1. scale   the mesh to millimetres at the figure's print height (depths and walls are in mm)
  2. camera  the generator made the mesh from the picture, so the picture's camera is found by rendering the mesh from
             its front (GKOD_FIGURINE_FRONT, GKOD_FIGURINE_UP) and fitting its outline to the picture's: a coarse
             search of turns about the front, then rotation, scale and shift polished on outline overlap (IoU)
  3. ink     dark marks narrower than ~8 fu (1 fu = 1/100 of the framed picture) and darker than the subject around
             them; each dark region is paint if it is very dark with a clear edge, or small with a crisp edge. Every
             threshold is relative to the picture (luminance as a share of the subject's median), so clay renders and
             cartoons need no tuning. Only the head (top 45 % of the outline) by default: face paint
  4. align   the picture is fitted to a render of the mesh in the head: a similarity (shift, turn, scale) on edge maps,
             then a small optical flow (coarse-to-fine Lucas-Kanade, capped at about 1 mm), so a lid line lands on
             the mesh's lid and not beside it; ink on a surface just behind a nearer one (a lash, a lid rim) is dropped
  5. carve   faces near ink are split to edges of 0.12 mm (no T-junctions; new points on the smooth surface), each
             visible vertex facing the camera takes its ink weight from the picture, and moves in by 0.4 mm x weight,
             smoothed, never leaving less than a 1.6 mm wall, never within 0.6 mm of the lowest point; corners of a
             face that would fold slide sideways first (raw meshes have slivers), and the depth is halved only where a
             face still folds or crosses another, until none does

The method is the lab's paint_relief.py (--mode engrave --pupil-hole 1.0 --region head), ported to numpy, scipy and
Pillow only: a numpy rasteriser instead of numba, distance-transform and filter-sequence morphology instead of
scikit-image, a Lucas-Kanade flow instead of TV-L1, and the camera found here instead of by bench3d.
engrave() never raises for a picture it cannot use: it returns the mesh unchanged with the reason in its report."""

from __future__ import annotations

import math
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage, optimize
from scipy.spatial import cKDTree

from .meshops import Mesh, face_components, is_closed
from . import printprep as pp


@dataclass
class Settings:
    """The lab's tested settings. Picture sizes in fu (1/100 of the framed picture, ~1.1 mm on a 95 mm figure),
    picture luminance as a share of the subject's median; print sizes in mm."""

    depth: float = 0.4  # mm, groove depth
    soft: float = 0.2  # mm, sigma of the stroke edge
    depth_smooth: int = 8  # passes of 1-ring smoothing of the depth
    normal_mm: float = 0.6  # the directions the surface moves along are smoothed over about this distance
    edge: float = 0.12  # mm, longest edge near ink after splitting
    spacing: float = 0.1  # mm, surface samples for the wall test
    res: int = 2048  # px, the framed picture
    tophat_fu: float = 4.0  # dark marks narrower than ~2x this count (pupils too)
    edge_band_fu: float = 0.9  # ink this close to the outline is ignored (cartoon outlines)
    min_area_fu: float = 0.6  # dark regions smaller than this (fu2) are dropped
    paint_rel: float = 0.44  # paint: region median luminance <= this x subject median...
    sharp: float = 0.7  # ...and an edge of at least this (luminance per fu)
    sharp_thin: float = 1.35  # or a small region with an edge of at least this...
    thin_area: float = 4.5  # ...no bigger than this (fu2)...
    thin_rel: float = 0.6  # ...and median luminance <= this x subject median
    contrast_lo: float = 0.17  # black top-hat ramp, x subject median
    contrast_hi: float = 0.37
    dark_lo: float = 0.50  # darkness ramp, x subject median
    dark_hi: float = 0.80
    bridge_fu: float = 0.2  # gaps in painted strokes up to ~2x this are closed
    pupil_min_fu: float = 1.15  # a pupil holds a disc of at least this radius
    align: str = "flow"  # none, similarity or flow
    flow_smooth_fu: float = 0.35
    flow_max_fu: float = 1.05
    facing: float = 0.2  # least cos between the surface normal and the view
    region: str = "head"  # head (face paint) or all
    occluder_mm: float = 1.0  # ink on a surface this far behind a nearer one within occluder_r is dropped
    occluder_r: float = 0.6
    min_width: float = 0.3  # mm, thinner strokes are widened to this
    min_wall: float = 1.6  # mm left behind a groove
    keep_base: float = 0.6  # mm above the lowest point left alone
    pupil_hole: float = 1.0  # mm radius of the hole in each pupil (0: none)
    pupil_depth: float = 1.0  # mm
    min_iou: float = 0.8  # the mesh's outline must overlap the picture's at least this well


def smoothstep(x, a, b):
    t = np.clip((x - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


# ---------------------------------------------------------------- rasteriser


def raster(px, py, pz, faces, W: int, H: int, window=None, depth: bool = True, chunk: int = 1 << 20):
    """Draws triangles on a W x H grid; pixel (i, j) has its centre at (i + 0.5, j + 0.5) and the larger pz is nearer.
    depth: returns the nearest face per pixel (-1: none), its barycentric weights b0, b1 and its pz (-inf: none);
    otherwise only the covered pixels. window (x0, y0, x1, y1) limits the pixels drawn. numpy only: each triangle's
    pixel box is enumerated in chunks of about chunk pixels and the nearest one per pixel kept."""
    x0w, y0w, x1w, y1w = window if window is not None else (0, 0, W, H)
    faces = np.asarray(faces, np.int64)
    X, Y = px[faces], py[faces]
    area = (X[:, 1] - X[:, 0]) * (Y[:, 2] - Y[:, 0]) - (X[:, 2] - X[:, 0]) * (Y[:, 1] - Y[:, 0])
    ix0 = np.maximum(np.ceil(X.min(1) - 0.5), x0w)
    ix1 = np.minimum(np.floor(X.max(1) - 0.5), x1w - 1)
    iy0 = np.maximum(np.ceil(Y.min(1) - 0.5), y0w)
    iy1 = np.minimum(np.floor(Y.max(1) - 0.5), y1w - 1)
    sel = np.flatnonzero((np.abs(area) > 1e-12) & (ix1 >= ix0) & (iy1 >= iy0))
    ix0, iy0 = ix0[sel].astype(np.int64), iy0[sel].astype(np.int64)
    w = ix1[sel].astype(np.int64) - ix0 + 1
    n = w * (iy1[sel].astype(np.int64) - iy0 + 1)
    X, Y, area = X[sel], Y[sel], area[sel]
    if depth:
        Z = pz[faces[sel]]
        zbuf = np.full(H * W, -np.inf, np.float32)
        fid = np.full(H * W, -1, np.int32)
        b0 = np.zeros(H * W, np.float32)
        b1 = np.zeros(H * W, np.float32)
    else:
        cover = np.zeros(H * W, bool)
    ends = np.cumsum(n)
    start = 0
    while start < len(sel):
        base = int(ends[start - 1]) if start else 0
        stop = max(int(np.searchsorted(ends, base + chunk, side="right")), start + 1)
        k = np.arange(start, stop)
        nn = n[k]
        rep = np.repeat(k, nn)
        local = np.arange(int(nn.sum())) - np.repeat(np.cumsum(nn) - nn, nn)
        cx = ix0[rep] + local % w[rep]
        cy = iy0[rep] + local // w[rep]
        qx, qy = cx + 0.5, cy + 0.5
        x, y, a = X[rep], Y[rep], area[rep]
        w0 = ((x[:, 1] - qx) * (y[:, 2] - qy) - (x[:, 2] - qx) * (y[:, 1] - qy)) / a
        w1 = ((x[:, 2] - qx) * (y[:, 0] - qy) - (x[:, 0] - qx) * (y[:, 2] - qy)) / a
        inside = (w0 >= 0) & (w1 >= 0) & (w0 + w1 <= 1)
        pix = (cy * W + cx)[inside]
        if depth:
            w0, w1, rep = w0[inside], w1[inside], rep[inside]
            z = Z[rep]
            zz = w0 * z[:, 0] + w1 * z[:, 1] + (1 - w0 - w1) * z[:, 2]
            order = np.lexsort((zz, pix))
            ps = pix[order]
            win = order[np.r_[ps[1:] != ps[:-1], True]] if len(ps) else order
            upd = win[zz[win] > zbuf[pix[win]]]
            zbuf[pix[upd]] = zz[upd]
            fid[pix[upd]] = sel[rep[upd]]
            b0[pix[upd]] = w0[upd]
            b1[pix[upd]] = w1[upd]
        else:
            cover[pix] = True
        start = stop
    if not depth:
        return cover.reshape(H, W)
    return fid.reshape(H, W), b0.reshape(H, W), b1.reshape(H, W), zbuf.reshape(H, W)


# ---------------------------------------------------------------- camera


class Camera:
    """Orthographic, as bench3d's matched camera: the mesh normalised by its bounding-box centre c and bounding-sphere
    radius r, turned by R (rows: image right, image up, towards the camera), then x = p0 * s * res + t0 * res,
    y = -p1 * s * res + t1 * res on the framed picture."""

    def __init__(self, R, s, t, c, r) -> None:
        self.R, self.s, self.t = np.asarray(R, float), float(s), np.asarray(t, float)
        self.c, self.r = np.asarray(c, float), float(r)

    def project(self, v: np.ndarray, res: int) -> np.ndarray:
        p = ((v - self.c) / self.r) @ self.R.T
        return np.stack([p[:, 0] * self.s * res + self.t[0] * res, -p[:, 1] * self.s * res + self.t[1] * res, p[:, 2]], 1)

    def px_per_mm(self, res: int) -> float:
        return self.s * res / self.r

    def view_dir(self) -> np.ndarray:
        """Unit vector from the object towards the camera."""
        return self.R[2]


def _rot(axis: int, deg: float) -> np.ndarray:
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    i, j = [k for k in range(3) if k != axis]
    R = np.eye(3)
    R[i, i], R[i, j], R[j, i], R[j, j] = c, -s, s, c
    return R


def _axis_angle(w: np.ndarray) -> np.ndarray:
    th = float(np.linalg.norm(w))
    if th < 1e-12:
        return np.eye(3)
    k = w / th
    K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    return np.eye(3) + math.sin(th) * K + (1 - math.cos(th)) * K @ K


def _rot_dist(A: np.ndarray, B: np.ndarray) -> float:
    return math.degrees(math.acos(max(-1.0, min(1.0, (np.trace(A @ B.T) - 1) / 2))))


def view_axes(mesh: Mesh, up: str = "auto", front: str | None = None) -> tuple[str, np.ndarray, np.ndarray]:
    """The up axis and the direction towards the picture's camera, as the print-ready layer stands the figure:
    up as GKOD_FIGURINE_UP says (auto: found from the shape); front as GKOD_FIGURINE_FRONT says, or, when kept, the
    side that ends up facing the front view (-y) once up is turned to +z."""
    up_axis = pp.find_up(mesh) if up == "auto" else up
    u = np.asarray(pp.AXES[up_axis], float)
    if front is None or front == "keep":
        d = pp.rotation_between(u, (0, 0, 1)).T @ np.array([0.0, -1.0, 0.0])
    else:
        d = np.asarray(pp.AXES[front], float)
        if abs(float(d @ u)) > 0.5:
            raise ValueError(f"the front axis ({front}) must be square to the up axis ({up_axis})")
    return up_axis, u, d


def frame_picture(path: str | Path, res: int) -> tuple[np.ndarray, np.ndarray]:
    """A cut-out as (rgb 0..1 on white, alpha 0..1), res x res, framed as the engine's cut-out step and bench3d frame
    it: a square of 1.15 times the subject's larger side around the middle of its outline."""
    im = Image.open(path).convert("RGBA")
    a = np.asarray(im)[:, :, 3]
    ys, xs = np.nonzero(a > 127)
    if len(xs) == 0 or a.min() > 127:
        raise ValueError("the picture has no clear background to find the subject's outline by")
    cx, cy = (xs.min() + xs.max()) / 2, (ys.min() + ys.max()) / 2
    side = max(xs.max() - xs.min(), ys.max() - ys.min()) * 1.15
    box = (int(cx - side / 2), int(cy - side / 2), int(cx + side / 2), int(cy + side / 2))
    arr = np.asarray(im.crop(box).resize((res, res), Image.LANCZOS)).astype(np.float32) / 255
    al = arr[:, :, 3:4]
    return arr[:, :, :3] * al + (1 - al), al[:, :, 0]


def _decimated(mesh: Mesh, faces: int) -> tuple[np.ndarray, np.ndarray]:
    """A lighter copy for outline renders (fast-simplification when it is there; the outline barely changes)."""
    if len(mesh.faces) <= faces:
        return mesh.vertices, mesh.faces
    try:
        import fast_simplification
    except ImportError:
        return mesh.vertices, mesh.faces
    v, f = fast_simplification.simplify(mesh.vertices, mesh.faces.astype(np.int32), target_count=int(faces))
    return np.asarray(v, float), np.asarray(f, np.int64)


def _iou(a: np.ndarray, b: np.ndarray) -> float:
    u = np.logical_or(a, b).sum()
    return float(np.logical_and(a, b).sum() / u) if u else 0.0


GIVE_UP_IOU = 0.6  # the coarse search's best overlap below which the camera is not polished


def fit_camera(mesh: Mesh, alpha: np.ndarray, up: np.ndarray, front: np.ndarray) -> tuple[Camera, dict]:
    """The camera that took the picture: the mesh seen from front (up: image up), turned by up to 45 degrees about
    its up axis and 30 about the image's right axis (a coarse grid at 64 px), then rotation, scale and shift polished
    by Nelder-Mead on outline overlap at 128 and 256 px, as bench3d's matched view does."""
    began = time.monotonic()
    v = mesh.vertices
    lo, hi = v.min(0), v.max(0)
    c = (lo + hi) / 2
    r = float(np.linalg.norm(v - c, axis=1).max())
    R0 = np.stack([np.cross(up, front), up, front])
    norm = Mesh((v - c) / r, mesh.faces)
    # one light copy for every outline render: a 3,000-face copy of a million-face mesh loses thin parts (a sled's
    # runners) and sent the search to the wrong side
    coarse = _decimated(norm, 12000)
    pic = Image.fromarray((alpha * 255).astype(np.uint8))
    targets = {res: np.asarray(pic.resize((res, res), Image.BOX)) > 127 for res in (64, 128, 256)}

    def silhouette(R, s, t, res, mesh_vf):
        p = mesh_vf[0] @ R.T
        return raster(p[:, 0] * s + t[0], -p[:, 1] * s + t[1], None, mesh_vf[1], res, res, depth=False)

    def moment(R, res, mesh_vf):
        target = targets[res]
        s0, t0 = res * 0.45, np.array([res / 2, res / 2])
        m = silhouette(R, s0, t0, res, mesh_vf)
        if m.sum() < 4:
            return s0, t0, 0.0
        ys, xs = np.nonzero(m)
        ty, tx = np.nonzero(target)
        k = math.sqrt(len(tx) / len(xs))
        s = s0 * k
        t = (t0 - np.array([xs.mean() + 0.5, ys.mean() + 0.5])) * k + np.array([tx.mean() + 0.5, ty.mean() + 0.5])
        return s, t, _iou(silhouette(R, s, t, res, mesh_vf), target)

    cands = []
    for yaw in np.arange(-45, 45.1, 7.5):
        for pitch in np.arange(-30, 30.1, 7.5):
            R = _rot(0, pitch) @ _rot(1, yaw) @ R0
            cands.append((moment(R, 64, coarse)[2], R))
    cands.sort(key=lambda x: -x[0])
    if cands[0][0] < GIVE_UP_IOU:  # nothing like the picture from any side near the front: not worth polishing
        R = cands[0][1]
        s, t, score = moment(R, 64, coarse)
        return Camera(R, s / 64, t / 64, c, r), {"iou": round(score, 4), "coarse_only": True,
                                                  "seconds": round(time.monotonic() - began, 1)}
    picked = []
    for score, R in cands:
        if all(_rot_dist(R, P) > 15 for _, P in picked):
            picked.append((score, R))
        if len(picked) >= 3:
            break
    best = None
    for _, R_start in picked:
        R, (s, t) = R_start, moment(R_start, 128, coarse)[:2]
        for res, steps, evals in ((128, [.12, .12, .12, .06, 3, 3], 260), (256, [.03, .03, .03, .02, 1.5, 1.5], 150)):
            if res == 256:
                s, t = s * 2, t * 2
            target = targets[res]
            R_in, s_in, t_in = R, s, t

            def loss(x):
                return -_iou(silhouette(_axis_angle(x[:3]) @ R_in, s_in * math.exp(x[3]), t_in + x[4:6], res, coarse), target)

            simplex = np.array([np.zeros(6)] + [np.eye(6)[i] * st for i, st in enumerate(steps)])
            found = optimize.minimize(loss, np.zeros(6), method="Nelder-Mead",
                                      options=dict(initial_simplex=simplex, maxfev=evals, xatol=1e-3, fatol=1e-4))
            x = found.x
            R, s, t = _axis_angle(x[:3]) @ R_in, s_in * math.exp(x[3]), t_in + x[4:6]
            score = -found.fun
        if best is None or score > best[0]:
            best = (score, R, s, t)
    score, R, s, t = best
    # how far the picture's camera is from the mesh's front: towards the front view's right (yaw), from above
    # (pitch), and how far the mesh's up axis leans to the picture's right (roll)
    dv = R0 @ R[2]
    yaw = math.degrees(math.atan2(dv[0], dv[2]))
    pitch = math.degrees(math.asin(max(-1.0, min(1.0, float(dv[1])))))
    roll = math.degrees(math.atan2(float(R[0] @ up), float(R[1] @ up)))
    cam = Camera(R, s / 256, t / 256, c, r)
    info = {"iou": round(score, 4), "view_from_front_deg": {"yaw": round(yaw, 1), "pitch": round(pitch, 1),
                                                           "roll": round(roll, 1)},
            "scale": round(s / 256, 4), "shift": [round(float(x), 4) for x in t / 256],
            "seconds": round(time.monotonic() - began, 1)}
    return cam, info


# ---------------------------------------------------------------- morphology without scikit-image


def _disc(r: int) -> np.ndarray:
    y, x = np.ogrid[-r:r + 1, -r:r + 1]
    return x * x + y * y <= r * r


_CROSS = ndimage.generate_binary_structure(2, 1)


def grey_disc(img: np.ndarray, r: float, op: str) -> np.ndarray:
    """Grey dilation or erosion by a disc of radius r px: exact for small r, else a square then crosses, whose
    Minkowski sum is an octagon reaching r both along the axes and the diagonals."""
    r = int(round(r))
    if r <= 0:
        return img
    big = op == "dilate"
    if r <= 6:
        return (ndimage.grey_dilation if big else ndimage.grey_erosion)(img, footprint=_disc(r))
    f = ndimage.maximum_filter if big else ndimage.minimum_filter
    squares = int(round(r * (math.sqrt(2) - 1)))
    out = f(img, size=2 * squares + 1)
    for _ in range(r - squares):
        out = f(out, footprint=_CROSS)
    return out


def grey_closing(img: np.ndarray, r: float) -> np.ndarray:
    return grey_disc(grey_disc(img, r, "dilate"), r, "erode")


def _dilate(m: np.ndarray, r: float) -> np.ndarray:
    return ndimage.distance_transform_edt(~m) <= r


def _erode(m: np.ndarray, r: float) -> np.ndarray:
    return ndimage.distance_transform_edt(m) > r


def bin_opening(m: np.ndarray, r: float) -> np.ndarray:
    """Binary opening by an exact disc of radius r (distance transforms)."""
    return _dilate(_erode(m, r), r)


def bin_closing(m: np.ndarray, r: float) -> np.ndarray:
    return _erode(_dilate(m, r), r)


# ---------------------------------------------------------------- ink in the picture


def luma(rgb: np.ndarray) -> np.ndarray:
    return rgb[..., 0] * 0.2126 + rgb[..., 1] * 0.7152 + rgb[..., 2] * 0.0722


def ink_from_picture(rgb: np.ndarray, alpha: np.ndarray, s: Settings):
    """Ink strength 0..1 per pixel, the kept-paint mask, the luminance, a table of the biggest dark regions and the
    subject's median luminance. A dark region is paint if it is very dark (median <= paint_rel x the subject's) with
    an edge of at least sharp luminance per fu, or small (<= thin_area fu2) with a crisp edge (>= sharp_thin) and
    median <= thin_rel x the subject's; soft-edged or mid-grey regions are shading."""
    res = rgb.shape[0]
    fu = res / 100.0
    L = ndimage.gaussian_filter(luma(rgb), 0.6)
    subject = alpha > 0.5
    subj = float(np.median(L[subject]))
    top = grey_closing(L, max(2, round(s.tophat_fu * fu))) - L
    ink = smoothstep(top, s.contrast_lo * subj, s.contrast_hi * subj) * (1 - smoothstep(L, s.dark_lo * subj, s.dark_hi * subj))
    ink = ink * ndimage.binary_erosion(subject, iterations=max(2, int(round(s.edge_band_fu * fu))))
    G = ndimage.gaussian_gradient_magnitude(L, 1.0) * fu  # luminance change per fu
    core = ink > 0.5
    lab, n = ndimage.label(core)
    keep = np.zeros(n + 1, bool)
    table = []
    if n:
        ids = np.arange(1, n + 1)
        rim = core & ~ndimage.binary_erosion(core)
        area = np.asarray(ndimage.sum(core, lab, ids), float) / fu ** 2
        sharp = np.nan_to_num(np.asarray(ndimage.mean(G, lab * rim, ids), float))
        rel = np.asarray(ndimage.median(L, lab, ids), float) / subj
        ok = (area >= s.min_area_fu) & (((rel <= s.paint_rel) & (sharp >= s.sharp)) |
                                         ((sharp >= s.sharp_thin) & (area <= s.thin_area) & (rel <= s.thin_rel)))
        keep[1:] = ok
        centres = ndimage.center_of_mass(core, lab, ids)
        for i in np.argsort(-area)[:12]:
            table.append({"area_fu2": round(float(area[i]), 2), "edge": round(float(sharp[i]), 2),
                          "rel_lum": round(float(rel[i]), 2), "at_px": [int(centres[i][1]), int(centres[i][0])],
                          "kept": bool(ok[i])})
    kept = keep[lab]
    rb = int(round(s.bridge_fu * fu))
    if rb > 0 and kept.any():  # small gaps inside strokes (dotted lines)
        closed = bin_closing(kept, rb)
        ink = np.where(closed & ~kept, np.maximum(ink, 0.6), ink)
        kept = closed
    ink = ink * ndimage.binary_dilation(kept, iterations=2)
    return ink.astype(np.float32), kept, L.astype(np.float32), table, subj


def find_pupils(kept: np.ndarray, s: Settings) -> list[tuple[float, float, float]]:
    """Pupils: the paint left after an opening with a disc of 0.85 x the largest disc that fits in any mark (lid lines
    and lashes vanish, the widest mark stays), if that disc is at least pupil_min_fu. [(x px, y px, area fu2)]."""
    fu = kept.shape[0] / 100.0
    if not kept.any():
        return []
    rmax = float(ndimage.distance_transform_edt(kept).max()) / fu
    if 0.85 * rmax < s.pupil_min_fu:
        return []
    opened = bin_opening(kept, round(0.85 * rmax * fu))
    lab, n = ndimage.label(opened)
    pupils = []
    for k in range(1, n + 1):
        area = float((lab == k).sum()) / fu ** 2
        if area >= 0.8:
            cy, cx = ndimage.center_of_mass(lab == k)
            pupils.append((float(cx) + 0.5, float(cy) + 0.5, round(area, 2)))
    return pupils


def head_box(alpha: np.ndarray) -> np.ndarray:
    """A square box (px) around the top 45 % of the subject's outline, 10 % margin."""
    ys, xs = np.nonzero(alpha > 0.5)
    y0, y1 = ys.min(), ys.min() + 0.45 * (ys.max() - ys.min())
    band = (ys >= y0) & (ys <= y1)
    x0, x1 = xs[band].min(), xs[band].max()
    side = max(x1 - x0, y1 - y0) * 1.1
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    return np.clip(np.array([cx - side / 2, cy - side / 2, cx + side / 2, cy + side / 2]), 0, alpha.shape[0]).astype(int)


def _box_weight(box: np.ndarray, res: int, share: float) -> np.ndarray:
    """1 inside the box, fading to 0 over its outer share, 0 outside."""
    H, W = box[3] - box[1], box[2] - box[0]
    ramp = max(1, int(share * min(H, W)))
    wy = np.clip(np.minimum(np.arange(H), np.arange(H)[::-1]) / ramp, 0, 1)
    wx = np.clip(np.minimum(np.arange(W), np.arange(W)[::-1]) / ramp, 0, 1)
    out = np.zeros((res, res), np.float32)
    out[box[1]:box[3], box[0]:box[2]] = np.outer(wy, wx)
    return out


# ---------------------------------------------------------------- alignment


def lucas_kanade(ref: np.ndarray, mov: np.ndarray, levels: int = 4, warps: int = 4, window: float = 4.0,
                 reg: float = 4.0):
    """Dense flow (u, v) such that mov(y + v, x + u) matches ref(y, x): coarse-to-fine Lucas-Kanade with a Gaussian
    window, re-warping at every step (a small stand-in for TV-L1; the flow is smoothed and capped afterwards)."""
    pyramid = [(ref.astype(np.float32), mov.astype(np.float32))]
    while len(pyramid) < levels and min(pyramid[-1][0].shape) >= 48:
        a, b = pyramid[-1]
        pyramid.append(tuple(ndimage.zoom(ndimage.gaussian_filter(x, 1.0), 0.5, order=1) for x in (a, b)))
    u = v = None
    for a, b in reversed(pyramid):
        if u is None:
            u, v = np.zeros_like(a), np.zeros_like(a)
        else:
            zoom = (a.shape[0] / u.shape[0], a.shape[1] / u.shape[1])
            u = ndimage.zoom(u, zoom, order=1)[:a.shape[0], :a.shape[1]] * 2
            v = ndimage.zoom(v, zoom, order=1)[:a.shape[0], :a.shape[1]] * 2
            u = np.pad(u, ((0, a.shape[0] - u.shape[0]), (0, a.shape[1] - u.shape[1])), mode="edge")
            v = np.pad(v, ((0, a.shape[0] - v.shape[0]), (0, a.shape[1] - v.shape[1])), mode="edge")
        yy, xx = np.mgrid[0:a.shape[0], 0:a.shape[1]].astype(np.float32)
        for _ in range(warps):
            bw = ndimage.map_coordinates(b, [yy + v, xx + u], order=1, mode="nearest")
            gy, gx = np.gradient(bw)
            it = a - bw
            A = ndimage.gaussian_filter(gx * gx, window)
            B = ndimage.gaussian_filter(gx * gy, window)
            C = ndimage.gaussian_filter(gy * gy, window)
            bx = ndimage.gaussian_filter(gx * it, window)
            by = ndimage.gaussian_filter(gy * it, window)
            eps = reg * float((A + C).mean()) + 1e-9
            det = (A + eps) * (C + eps) - B * B
            u = u + ((C + eps) * bx - B * by) / det
            v = v + ((A + eps) * by - B * bx) / det
            u, v = ndimage.median_filter(u, 3), ndimage.median_filter(v, 3)
    return u, v


def align_picture(L: np.ndarray, alpha: np.ndarray, shade: np.ndarray, render_mask: np.ndarray, s: Settings):
    """Fits the picture to the mesh render in the head box, so painted lines land on the matching geometry: a
    similarity maximising the correlation of edge maps (picture luminance + outline against render shading +
    silhouette), coarse to fine, then a Lucas-Kanade flow between local-contrast edge maps, smoothed and capped at
    flow_max_fu. Done at half resolution. Returns per-pixel offsets (render pixel x -> picture pixel x + d), faded to
    nothing at the head box's edge, and a report."""
    res = L.shape[0]
    fu = res / 100.0
    hb = head_box(alpha)
    half = lambda img: ndimage.zoom(img.astype(np.float32), 0.5, order=1)  # noqa: E731
    Lh, sp, sr, sh = half(L), half(alpha > 0.5), half(render_mask), half(shade)
    hh = Lh.shape[0]
    fuh = hh / 100.0
    b = hb // 2
    sl = (slice(b[1], b[3]), slice(b[0], b[2]))
    yy, xx = np.mgrid[b[1]:b[3], b[0]:b[2]].astype(np.float32)
    c = np.array([(b[0] + b[2]) / 2, (b[1] + b[3]) / 2])

    def sim(q):
        tx, ty, th, ls = q
        k, ct, st = math.exp(ls), math.cos(th), math.sin(th)
        return (c[0] + k * (ct * (xx - c[0]) - st * (yy - c[1])) + tx,
                c[1] + k * (st * (xx - c[0]) + ct * (yy - c[1])) + ty)

    def edges(img, sig):
        return ndimage.gaussian_filter(ndimage.gaussian_gradient_magnitude(img, 0.75), sig)

    wmask = ndimage.binary_dilation((sp > 0.5) | (sr > 0.5), iterations=max(1, int(fuh)))[sl]
    q = np.zeros(4)
    info: dict = {}
    if s.align in ("similarity", "flow") and wmask.any():
        for sig in (3.0, 1.5):
            A = edges(Lh, sig) + 0.5 * edges(sp, sig)
            Bm = (edges(sh, sig) + 0.5 * edges(sr, sig))[sl][wmask]
            Bm = Bm - Bm.mean()

            def loss(qq):
                X, Y = sim(qq)
                av = ndimage.map_coordinates(A, [Y, X], order=1, mode="nearest")[wmask]
                av = av - av.mean()
                return -float((av * Bm).sum() / (np.sqrt((av * av).sum() * (Bm * Bm).sum()) + 1e-12))

            steps = [0.3 * fuh, 0.3 * fuh, 0.02, 0.02]
            found = optimize.minimize(loss, q, method="Nelder-Mead", options=dict(
                initial_simplex=np.array([q] + [q + np.eye(4)[i] * steps[i] for i in range(4)]),
                maxfev=150, xatol=0.05, fatol=1e-5))
            info.setdefault("ncc", [round(-loss(np.zeros(4)), 4)])
            info["ncc"].append(round(-found.fun, 4))
            q = found.x
        info["similarity"] = {"shift_fu": [round(q[0] / fuh, 3), round(q[1] / fuh, 3)],
                              "rot_deg": round(math.degrees(q[2]), 3), "scale": round(math.exp(q[3]), 4)}
    X, Y = sim(q)
    if s.align == "flow" and wmask.any():
        def contrast(img):
            g = ndimage.gaussian_gradient_magnitude(img, 0.75)
            g = g / (ndimage.gaussian_filter(g, 6) + 0.02)
            pos = g[g > 0]
            return np.clip(g / max(float(np.percentile(pos, 99)) if len(pos) else 1.0, 1e-6), 0, 1)

        moving = ndimage.map_coordinates(contrast(Lh), [Y, X], order=1, mode="nearest")
        fx, fy = lucas_kanade(contrast(sh)[sl], moving)
        sg = s.flow_smooth_fu * fuh
        fx, fy = ndimage.gaussian_filter(fx, sg), ndimage.gaussian_filter(fy, sg)
        mag = np.hypot(fx, fy)
        k = np.minimum(1, s.flow_max_fu * fuh / np.maximum(mag, 1e-9))
        fx, fy = fx * k, fy * k
        info["flow_fu_p50_p95_max"] = [round(float(x) / fuh, 3) for x in np.percentile(np.hypot(fx, fy), [50, 95, 100])]
        X2 = ndimage.map_coordinates(X, [yy - b[1] + fy, xx - b[0] + fx], order=1, mode="nearest")
        Y2 = ndimage.map_coordinates(Y, [yy - b[1] + fy, xx - b[0] + fx], order=1, mode="nearest")
        X, Y = X2, Y2
    # back to full resolution: offsets in full-resolution pixels over the head box
    dxh, dyh = np.zeros((hh, hh), np.float32), np.zeros((hh, hh), np.float32)
    dxh[sl], dyh[sl] = X - xx, Y - yy
    dx = ndimage.zoom(dxh, res / hh, order=1)[:res, :res] * (res / hh)
    dy = ndimage.zoom(dyh, res / hh, order=1)[:res, :res] * (res / hh)
    fade = _box_weight(hb, res, 0.12)
    info["head_box_px"] = hb.tolist()
    return dx * fade, dy * fade, info


# ---------------------------------------------------------------- mesh helpers


def _unique_edges(f: np.ndarray, nv: int) -> np.ndarray:
    e = np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]])
    key = np.unique(np.minimum(e[:, 0], e[:, 1]) * nv + np.maximum(e[:, 0], e[:, 1]))
    return np.stack([key // nv, key % nv], 1)


def vertex_normals(v: np.ndarray, f: np.ndarray) -> np.ndarray:
    n = np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]])  # area-weighted
    out = np.zeros_like(v)
    for k in range(3):
        np.add.at(out, f[:, k], n)
    return out / (np.linalg.norm(out, axis=1, keepdims=True) + 1e-12)


def smooth_normals(v: np.ndarray, f: np.ndarray, iters: int = 2) -> np.ndarray:
    n = vertex_normals(v, f)
    e = _unique_edges(f, len(v))
    for _ in range(iters):
        acc = n.copy()
        np.add.at(acc, e[:, 0], n[e[:, 1]])
        np.add.at(acc, e[:, 1], n[e[:, 0]])
        n = acc / (np.linalg.norm(acc, axis=1, keepdims=True) + 1e-12)
    return n


def _roll(A: np.ndarray, r: np.ndarray) -> np.ndarray:
    i = (np.arange(3)[None, :] + r[:, None]) % 3
    return np.take_along_axis(A, i, axis=1)


def refine(v, f, nrm, need_fn, h: float, up: np.ndarray, floor: float | None = None, max_pass: int = 6):
    """Splits every edge longer than h on a face with a corner need_fn(v) flags; faces with 1, 2 or 3 split edges are
    re-triangulated, so neighbours stay conforming and the mesh stays closed. New points follow Phong tessellation
    (alpha 0.75) where the two corner normals agree within 30 degrees, so grooves do not show the coarse facets;
    never below floor along up (a flat base stays flat)."""
    for _ in range(max_pass):
        need = need_fn(v)
        fmask = need[f].any(1)
        nf, nv = len(f), len(v)
        e = np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]])
        key = np.minimum(e[:, 0], e[:, 1]) * nv + np.maximum(e[:, 0], e[:, 1])
        uk, inv = np.unique(key, return_inverse=True)
        ua, ub = uk // nv, uk % nv
        length = np.linalg.norm(v[ua] - v[ub], axis=1)
        inreg = np.zeros(len(uk), bool)
        inreg[inv[np.tile(fmask, 3)]] = True
        mark = inreg & (length > h)
        if not mark.any():
            break
        mid = np.full(len(uk), -1, np.int64)
        mid[mark] = nv + np.arange(mark.sum())
        pa, pb, na, nb = v[ua[mark]], v[ub[mark]], nrm[ua[mark]], nrm[ub[mark]]
        m0 = (pa + pb) / 2
        ph = 0.5 * ((m0 - np.einsum("ij,ij->i", m0 - pa, na)[:, None] * na) +
                    (m0 - np.einsum("ij,ij->i", m0 - pb, nb)[:, None] * nb))
        smooth_ok = np.einsum("ij,ij->i", na, nb) > 0.866
        if floor is not None:
            smooth_ok &= np.minimum(pa @ up, pb @ up) > floor
        v = np.vstack([v, np.where(smooth_ok[:, None], 0.25 * m0 + 0.75 * ph, m0)])
        nm = na + nb
        nrm = np.vstack([nrm, nm / (np.linalg.norm(nm, axis=1, keepdims=True) + 1e-12)])
        M = mid[inv].reshape(3, nf).T  # mid-points of edges (0,1) (1,2) (2,0), -1 when not split
        k = (M >= 0).sum(1)
        out = [f[k == 0]]
        sel = np.flatnonzero(k == 1)
        if len(sel):  # one split edge: rolled to be edge (0,1)
            r = np.argmax(M[sel] >= 0, axis=1)
            F1, M1 = _roll(f[sel], r), _roll(M[sel], r)
            a, b, c, m = F1[:, 0], F1[:, 1], F1[:, 2], M1[:, 0]
            out += [np.stack([a, m, c], 1), np.stack([m, b, c], 1)]
        sel = np.flatnonzero(k == 2)
        if len(sel):  # two: rolled so the unsplit one is edge (2,0)
            r = (np.argmin(M[sel] >= 0, axis=1) + 1) % 3
            F2, M2 = _roll(f[sel], r), _roll(M[sel], r)
            a, b, c, mab, mbc = F2[:, 0], F2[:, 1], F2[:, 2], M2[:, 0], M2[:, 1]
            use1 = np.linalg.norm(v[a] - v[mbc], axis=1) <= np.linalg.norm(v[mab] - v[c], axis=1)
            out.append(np.stack([mab, b, mbc], 1))
            out += [np.stack([a, mab, mbc], 1)[use1], np.stack([a, mbc, c], 1)[use1]]
            out += [np.stack([a, mab, c], 1)[~use1], np.stack([mab, mbc, c], 1)[~use1]]
        sel = np.flatnonzero(k == 3)
        if len(sel):
            a, b, c = f[sel, 0], f[sel, 1], f[sel, 2]
            mab, mbc, mca = M[sel, 0], M[sel, 1], M[sel, 2]
            out += [np.stack([a, mab, mca], 1), np.stack([mab, b, mbc], 1), np.stack([mca, mbc, c], 1),
                    np.stack([mab, mbc, mca], 1)]
        f = np.concatenate(out).astype(np.int64)
    return v, f, nrm


def sample_surface(v: np.ndarray, f: np.ndarray, spacing: float, seed: int = 0) -> np.ndarray:
    """Random points on the faces, about one per spacing^2 mm2."""
    rng = np.random.default_rng(seed)
    tri = v[f]
    area = 0.5 * np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1)
    n = max(1, int(area.sum() / spacing ** 2))
    fi = rng.choice(len(f), n, p=area / area.sum())
    r1, r2 = np.sqrt(rng.random(n)), rng.random(n)
    b = np.stack([1 - r1, r1 * (1 - r2), r1 * r2], 1)
    return np.einsum("nk,nkd->nd", b, tri[fi])


CLEAR_RATIO = 0.9


def clearance(v: np.ndarray, n: np.ndarray, tree: cKDTree, steps=np.arange(0.05, 1.601, 0.05)) -> np.ndarray:
    """The largest t such that every point v - n t' (t' <= t) is at least 0.9 t' from the surface: about T / 1.9 for
    a wall T thick. The 0.9 also stops moves into a sharp convex edge, where the two sides' offsets would cross."""
    c = np.zeros(len(v))
    ok = np.ones(len(v), bool)
    for t in steps:
        if not ok.any():
            break
        idx = np.flatnonzero(ok)
        d, _ = tree.query(v[idx] - n[idx] * t, workers=2)
        good = d >= CLEAR_RATIO * t - 0.02
        c[idx[good]] = t
        ok[idx[~good]] = False
    return c


def _seg_tri(P, Q, A, B, C):
    """Does segment PQ cross triangle ABC (strictly)? Vectorised, all (n, 3)."""
    n = np.cross(B - A, C - A)
    dp = np.einsum("ij,ij->i", P - A, n)
    dq = np.einsum("ij,ij->i", Q - A, n)
    hit = dp * dq < 0
    t = dp / np.where(hit, dp - dq, 1.0)
    X = P + (Q - P) * t[:, None]
    for U, W in ((A, B), (B, C), (C, A)):
        hit &= np.einsum("ij,ij->i", np.cross(W - U, X - U), n) >= 0
    return hit


def crossing_faces(vo: np.ndarray, f: np.ndarray, candidates: np.ndarray, radius: float = 0.45) -> np.ndarray:
    """Faces among candidates that cross a facing face within radius that shares no corner with them."""
    if not len(candidates):
        return np.zeros(0, np.int64)
    C = vo[f].mean(1)
    N = np.cross(vo[f[:, 1]] - vo[f[:, 0]], vo[f[:, 2]] - vo[f[:, 0]])
    N /= np.linalg.norm(N, axis=1, keepdims=True) + 1e-18
    tree = cKDTree(C)
    out = []
    for k in range(0, len(candidates), 4000):
        ci = candidates[k:k + 4000]
        lists = tree.query_ball_point(C[ci], radius, workers=2)
        I = np.repeat(ci, [len(x) for x in lists])
        J = np.concatenate([np.asarray(x, np.int64) for x in lists])
        keep = (I != J) & (np.einsum("ij,ij->i", N[I], N[J]) < 0.2)
        fi, fj = f[I[keep]], f[J[keep]]
        share = (fi[:, :, None] == fj[:, None, :]).any((1, 2))
        I, J = I[keep][~share], J[keep][~share]
        if not len(I):
            continue
        A, B = vo[f[I]], vo[f[J]]
        hit = np.zeros(len(I), bool)
        for e in range(3):
            hit |= _seg_tri(A[:, e], A[:, (e + 1) % 3], B[:, 0], B[:, 1], B[:, 2])
            hit |= _seg_tri(B[:, e], B[:, (e + 1) % 3], A[:, 0], A[:, 1], A[:, 2])
        out += [I[hit], J[hit]]
    return np.unique(np.concatenate(out)) if out else np.zeros(0, np.int64)


# ---------------------------------------------------------------- the step


def engrave(mesh: Mesh, picture: str | Path, up: str = "auto", front: str | None = None, height_mm: float = 95.0,
            settings: Settings | None = None, ink_map: str | Path | None = None) -> tuple[Mesh, dict]:
    """Carves the picture's painted lines into a closed mesh made from it. The mesh comes back in millimetres at
    height_mm along its up axis (the print-ready layer scales it again, by about 1), or unchanged when nothing was
    carved; the report says what was done or why not. ink_map: also write the aligned ink there (black = ink)."""
    s = settings or Settings()
    began = time.monotonic()
    info: dict = {"mode": "engrave", "applied": False, "settings": {k: v for k, v in asdict(s).items() if k in (
        "depth", "pupil_hole", "pupil_depth", "min_wall", "region", "align", "res")}}

    def skip(reason: str) -> tuple[Mesh, dict]:
        info["skipped"] = reason
        info["seconds"] = round(time.monotonic() - began, 1)
        return mesh, info

    try:
        up_axis, u, d = view_axes(mesh, up, front)
    except ValueError as e:
        return skip(str(e))
    h0 = mesh.vertices @ u
    k = height_mm / float(h0.max() - h0.min())
    v0 = mesh.vertices * k
    f0 = mesh.faces
    info["up"] = up_axis
    info["scale_to_mm"] = round(k, 6)
    try:
        rgb, alpha = frame_picture(picture, s.res)
    except (OSError, ValueError) as e:
        return skip(f"the picture cannot be used: {e}")
    ink, kept, L, table, subj = ink_from_picture(rgb, alpha, s)
    del rgb
    info["picture"] = {"subject_median_lum": round(subj, 3), "dark_regions": table}
    if not kept.any():
        return skip("no painted lines were found in the picture")
    cam, info["camera"] = fit_camera(Mesh(v0, f0), alpha, u, d)
    if info["camera"]["iou"] < s.min_iou:
        return skip(f"the mesh's outline does not match the picture's (overlap {info['camera']['iou']:.2f}, "
                    f"needs {s.min_iou}), so the picture's lines cannot be placed")
    res = s.res
    ppm = cam.px_per_mm(res)
    info["px_per_mm"] = round(ppm, 2)

    # the render the picture is matched to: only the head box (and a margin) is drawn when the ink is kept to it
    hb = head_box(alpha)
    pad = int(6 * res / 100)
    window = (0, 0, res, res) if s.region == "all" else (max(0, hb[0] - pad), max(0, hb[1] - pad),
                                                         min(res, hb[2] + pad), min(res, hb[3] + pad))
    vn0 = vertex_normals(v0, f0)
    vi = cam.project(v0, res)
    fid, b0, b1, zbuf = raster(vi[:, 0], vi[:, 1], vi[:, 2], f0, res, res, window)
    covered = fid >= 0
    shade = np.ones((res, res), np.float32)
    if covered.any():
        tri = f0[fid[covered]]
        w0, w1 = b0[covered][:, None], b1[covered][:, None]
        n = (vn0[tri[:, 0]] * w0 + vn0[tri[:, 1]] * w1 + vn0[tri[:, 2]] * (1 - w0 - w1)) @ cam.R.T
        n /= np.linalg.norm(n, axis=1, keepdims=True) + 1e-12
        key = np.array([-0.45, 0.55, 0.70]) / np.linalg.norm([-0.45, 0.55, 0.70])
        fill = np.array([0.6, -0.1, 0.8]) / np.linalg.norm([0.6, -0.1, 0.8])
        shade[covered] = 0.62 * np.clip(n @ key, 0, 1) + 0.25 * np.clip(n @ fill, 0, 1) + 0.18
        del tri, n
    if s.align != "none":
        t1 = time.monotonic()
        dx, dy, ainfo = align_picture(L, alpha, shade, covered, s)
        yy, xx = np.mgrid[0:res, 0:res].astype(np.float32)
        ink = ndimage.map_coordinates(ink, [yy + dy, xx + dx], order=1, mode="constant").astype(np.float32)
        kept = ndimage.map_coordinates(kept.astype(np.float32), [yy + dy, xx + dx], order=1, mode="constant") > 0.5
        del yy, xx, dx, dy
        ainfo["seconds"] = round(time.monotonic() - t1, 1)
        info["align"] = ainfo
    del shade, L
    if s.region == "head":  # face paint only: the ink fades out at the head box's edge
        ink = ink * _box_weight(hb, res, 0.08)
    rw = int(round(s.min_width / 2 * ppm))
    if rw > 0:  # thin painted lines widened to min_width, so the stroke stays printable and joined
        ink = np.maximum(ink, grey_disc(ink, rw, "dilate") * 0.999)
    if s.occluder_mm > 0 and covered.any():  # paint right behind a nearer surface belongs to that surface
        zmm = np.where(covered, zbuf, zbuf[covered].min()) * cam.r
        near = grey_disc(zmm, max(1, round(s.occluder_r * ppm)), "dilate")
        behind = smoothstep(near - zmm, 0.6 * s.occluder_mm, s.occluder_mm)
        info["occluder_masked_px"] = int(((behind > 0.5) & (ink > 0.5)).sum())
        ink = ink * (1 - behind).astype(np.float32)
        del zmm, near, behind
    pupils = [p for p in find_pupils(kept, s) if hb[0] <= p[0] <= hb[2] and hb[1] <= p[1] <= hb[3]]
    del kept
    weight_px = smoothstep(ndimage.gaussian_filter(ink, s.soft * ppm), 0.12, 0.5).astype(np.float32)
    need_px = ndimage.binary_dilation(weight_px > 0.005, iterations=max(1, int(round(0.5 * ppm))))
    if s.pupil_hole > 0:
        yy, xx = np.ogrid[0:res, 0:res]
        for px, py, _ in pupils:
            need_px |= (xx - px) ** 2 + (yy - py) ** 2 <= ((s.pupil_hole + 0.5) * ppm) ** 2
    if ink_map is not None:
        Image.fromarray((np.clip(1 - ink, 0, 1) * 255).astype(np.uint8)).save(str(ink_map))
    del ink
    outside = np.ones((res, res), bool)
    outside[window[1]:window[3], window[0]:window[2]] = False
    zbuf = np.where(outside, np.inf, zbuf)  # nothing outside the drawn window counts as visible
    del outside
    tol = 0.25 / cam.r
    vdir = cam.view_dir()
    pupil_pts = []
    for px, py, _ in pupils:
        fi = fid[int(py), int(px)]
        if fi >= 0:
            w0_, w1_ = float(b0[int(py), int(px)]), float(b1[int(py), int(px)])
            pupil_pts.append(v0[f0[fi, 0]] * w0_ + v0[f0[fi, 1]] * w1_ + v0[f0[fi, 2]] * (1 - w0_ - w1_))
    info["pupils_px"] = [[round(x, 1), round(y, 1), a] for x, y, a in pupils]
    del fid, b0, b1, covered

    def project(vv):
        p = cam.project(vv, res)
        x = np.clip(p[:, 0], 0, res - 1.001)
        y = np.clip(p[:, 1], 0, res - 1.001)
        visible = p[:, 2] >= zbuf[y.astype(int), x.astype(int)] - tol
        return x, y, visible

    def need(vv):
        x, y, visible = project(vv)
        return visible & need_px[y.astype(int), x.astype(int)]

    hmin = float((v0 @ u).min())
    # smoothing passes for the directions: each pass spreads about one edge, so a fine mesh needs more (a raw
    # million-face mesh's own normals are noisy at its 0.2 mm edges, and moving along them crumples a groove)
    edge = float(np.linalg.norm(v0[f0[:, 0]] - v0[f0[:, 1]], axis=1).mean())
    passes = int(np.clip(round((s.normal_mm / max(edge, 1e-6)) ** 2), 2, 40))
    info["normal_passes"] = passes
    nrm0 = smooth_normals(v0, f0, passes)
    v, f, nrm = refine(v0, f0, nrm0, need, s.edge, u, floor=hmin + s.keep_base)
    del nrm0
    near = np.flatnonzero(need(v))
    wgt = np.zeros(len(v))
    if len(near):
        x, y, visible = project(v[near])
        w = ndimage.map_coordinates(weight_px, [y - 0.5, x - 0.5], order=1, mode="constant")
        wgt[near] = w * visible * smoothstep(nrm[near] @ vdir, s.facing, s.facing + 0.1)
    del weight_px, need_px
    if s.keep_base > 0:  # the bed contact is left alone
        wgt *= smoothstep(v @ u - hmin, s.keep_base, s.keep_base + 0.4)
    fa = 0.5 * np.linalg.norm(np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]]), axis=1)
    info["ink_area_mm2"] = round(float(fa[wgt[f].mean(1) > 0.5].sum()), 1)
    if not (wgt > 0).any() and not pupil_pts:
        return skip("the painted lines fall on no visible surface of the mesh")
    act = np.flatnonzero(wgt > 0)
    want = s.depth * wgt[act]
    if s.pupil_hole > 0 and pupil_pts:  # a drilled hole in each pupil
        hd_all, _ = cKDTree(np.array(pupil_pts)).query(v, distance_upper_bound=s.pupil_hole)
        hv = np.flatnonzero(np.isfinite(hd_all))
        extra = np.setdiff1d(hv, act)
        act = np.concatenate([act, extra])
        want = np.concatenate([want, np.zeros(len(extra))])
        hd = np.where(np.isfinite(hd_all[act]), hd_all[act], s.pupil_hole)
        hole = np.where(hd < s.pupil_hole, s.pupil_depth * 0.5 * (1 + np.cos(np.pi * np.clip(hd / s.pupil_hole, 0, 1) ** 2)), 0)
        want = np.maximum(want, hole)
        near = np.union1d(near, hv)
    info["pupil_holes_mm"] = [[round(float(x), 2) for x in p] for p in pupil_pts]
    if not len(near):
        return skip("the painted lines fall on no visible surface of the mesh")
    # the wall left behind: surface samples only around the moved region, which is all a 1.6 mm test can reach
    lo, hi = v[near].min(0) - 2.5, v[near].max(0) + 2.5
    centres = v0[f0].mean(1)
    local = np.flatnonzero(np.all((centres >= lo) & (centres <= hi), axis=1))
    tree = cKDTree(sample_surface(v0, f0[local], s.spacing))
    del centres, local
    cl = np.full(len(v), 1.6)
    cl[near] = clearance(v[near], nrm[near], tree)
    del tree
    limit = np.clip((1 + CLEAR_RATIO) * cl - s.min_wall, 0, None)
    limit[cl >= 1.6] = s.depth + s.pupil_depth + 1.0
    e = np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]])
    deg = np.bincount(e[:, 0], minlength=len(v)).astype(float)
    smooth_limit = limit.copy()  # a smooth lower envelope, so a wall limit fades instead of stepping
    for _ in range(3):
        m = smooth_limit.copy()
        np.minimum.at(m, e[:, 0], smooth_limit[e[:, 1]])
        smooth_limit = m
    for _ in range(3):
        smooth_limit = (smooth_limit + np.bincount(e[:, 0], weights=smooth_limit[e[:, 1]], minlength=len(v))) / (1 + deg)
    limit = np.minimum(limit, smooth_limit)
    got = np.minimum(want, limit[act])
    dep = np.zeros(len(v))
    dep[act] = got
    for _ in range(s.depth_smooth):  # groove walls not serrated
        dep = 0.5 * dep + 0.5 * np.bincount(e[:, 0], weights=dep[e[:, 1]], minlength=len(v)) / np.maximum(deg, 1)
    dep = np.minimum(dep, limit)
    del e, deg
    fn0 = np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]])
    size = np.linalg.norm(fn0, axis=1)
    # a face with next to no area to begin with (raw meshes have some) has no side to fold over to: left out
    has_area = size > 1e-4 * float(size.mean())
    del size
    slide = np.zeros_like(v)  # sideways moves along the surface that undo folds without giving up depth

    def placed():
        return v - nrm * dep[:, None] + slide

    def folds(vo):
        fn1 = np.cross(vo[f[:, 1]] - vo[f[:, 0]], vo[f[:, 2]] - vo[f[:, 0]])
        return (np.einsum("ij,ij->i", fn0, fn1) <= 0) & (dep[f].max(1) > 0) & has_area

    ed = np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]])  # every neighbour, once each way
    deg = np.maximum(np.bincount(ed[:, 0], minlength=len(v)), 1).astype(float)
    relaxed = 0
    for _ in range(20):  # a face that would flip (a sliver of a raw mesh, say): its corners and their neighbours
        vo = placed()  # slide towards the middle of their neighbours, sideways only, so the groove keeps its depth
        bad = folds(vo)
        if not bad.any():
            break
        relaxed += int(bad.sum())
        ring = np.unique(f[np.isin(f, np.unique(f[bad])).any(1)])
        middle = np.stack([np.bincount(ed[:, 0], weights=vo[ed[:, 1], k], minlength=len(v)) for k in range(3)], 1)
        delta = middle[ring] / deg[ring, None] - vo[ring]
        delta -= np.einsum("ij,ij->i", delta, nrm[ring])[:, None] * nrm[ring]
        slide[ring] += 0.5 * delta
    del ed, deg
    folded = 0
    for _ in range(8):  # what still folds: halve the depth at the corners of any face that would flip
        bad = folds(placed())
        if not bad.any():
            break
        folded += int(bad.sum())
        corners = np.unique(f[bad])
        dep[corners] *= 0.5
        slide[corners] *= 0.5
    del fn0
    crossed = 0
    for _ in range(8):  # no crossings (thin gaps, tight creases): halve the depth there and around, repeat
        moved = np.flatnonzero(dep[f].max(1) > 0)
        bad = crossing_faces(placed(), f, moved)
        if not len(bad):
            break
        crossed += len(bad)
        corners = np.unique(f[bad])
        corners = corners[dep[corners] > 0]
        if not len(corners):
            break
        around = np.unique(f[np.isin(f, corners).any(1)])
        dep[around] *= 0.5
        slide[around] *= 0.5
    out = Mesh(placed(), f)
    closed = is_closed(out)
    pieces = int(len(np.unique(face_components(out))))
    if not closed or pieces != 1:
        return skip("the carved mesh would not be one closed solid, so it was not used")
    vol_in = float(Mesh(v0, f0).volume)
    info.update({
        "applied": True,
        "faces_in": int(len(f0)), "faces_out": int(len(f)),
        "depth_max_mm": round(float(dep.max()), 3),
        "vertices_moved": int((dep > 1e-6).sum()),
        "vertices_depth_limited": int((got < want * 0.99).sum()),
        "fold_slide_faces": relaxed, "fold_fix_faces": folded, "crossing_fix_faces": crossed,
        "closed": closed, "pieces": pieces,
        "volume_change_mm3": round(float(out.volume) - vol_in, 1),
        "seconds": round(time.monotonic() - began, 1),
    })
    return out, info
