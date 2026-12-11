"""Solids as signed distance fields on a regular grid, and back to closed meshes, on numpy and scipy only.

A field holds, at every grid point, the distance in mm to the surface: negative inside, positive outside. It is exact
(point to nearest triangle) within a few grid steps of the surface and clamped further out, which is all a cut, a fill
or the mesher needs. Fields make the parts mode's work simple: a cut is the larger of the field and a plane's distance,
a fill or a peg is the smaller of two fields, a socket is the larger of the field and the peg's field turned inside out.

  grid            the axes of a regular grid over a box
  occupancy       which grid points are inside a closed mesh (signed crossings counted up each column)
  distance_field  the signed distance on the grid, exact near the surface
  layer_sdf       the 2D signed distance of one horizontal layer, read at sub-step accuracy
  tetra_mesh      the closed surface where the field is zero (marching tetrahedra on the Freudenthal split of each
                  cube, so neighbouring cubes always agree and the result is closed with no ambiguous cases)
  capsule_sdf     the distance to a capsule (pegs, dowels)"""

from __future__ import annotations

import numpy as np
from scipy import ndimage as ndi
from scipy.ndimage import distance_transform_edt
from scipy.spatial import cKDTree

from .meshops import Mesh

# Tiny offsets of the columns, so no column runs exactly through a mesh edge or corner.
JITTER = (1.3719e-5, 2.1173e-5)


def grid(lo, hi, step: float) -> list[np.ndarray]:
    """Axis values from lo to at least hi, step apart, one array per axis."""
    lo, hi = np.asarray(lo, float), np.asarray(hi, float)
    n = np.ceil((hi - lo) / step).astype(int) + 1
    return [lo[i] + step * np.arange(n[i]) for i in range(3)]


def occupancy(mesh: Mesh, axes: list[np.ndarray]) -> np.ndarray:
    """True at grid points inside the closed, outward-wound mesh: each column counts the faces it crosses below each
    point, +1 for a face looking down (entering the solid going up) and -1 for one looking up."""
    xs, ys, zs = axes
    h = xs[1] - xs[0] if len(xs) > 1 else 1.0
    x0, y0, z0 = xs[0] + JITTER[0], ys[0] + JITTER[1], zs[0]
    hz = zs[1] - zs[0] if len(zs) > 1 else h
    T = mesh.triangles()
    ax, ay = T[:, :, 0], T[:, :, 1]
    ix0 = np.maximum(np.ceil((ax.min(1) - x0) / h).astype(int), 0)
    ix1 = np.minimum(np.floor((ax.max(1) - x0) / h).astype(int), len(xs) - 1)
    iy0 = np.maximum(np.ceil((ay.min(1) - y0) / h).astype(int), 0)
    iy1 = np.minimum(np.floor((ay.max(1) - y0) / h).astype(int), len(ys) - 1)
    nx, ny = np.maximum(ix1 - ix0 + 1, 0), np.maximum(iy1 - iy0 + 1, 0)
    count = nx * ny
    delta = np.zeros((len(xs), len(ys), len(zs) + 1), np.int16)
    # in batches of faces, so the per-column arrays stay small on a heavy mesh
    order = np.cumsum(count)
    start = 0
    while start < len(T):
        stop = int(np.searchsorted(order, (order[start - 1] if start else 0) + 4_000_000, side="right"))
        stop = max(stop, start + 1)
        sl = slice(start, stop)
        c = count[sl]
        t = np.repeat(np.arange(start, stop), c)
        off = np.arange(c.sum()) - np.repeat(np.cumsum(c) - c, c)
        nyr = np.maximum(np.repeat(ny[sl], c), 1)
        ii = np.repeat(ix0[sl], c) + off // nyr
        jj = np.repeat(iy0[sl], c) + off % nyr
        px, py = x0 + ii * h, y0 + jj * h
        A, B, C = T[t, 0], T[t, 1], T[t, 2]

        def edge(P, Q):
            return (Q[:, 0] - P[:, 0]) * (py - P[:, 1]) - (Q[:, 1] - P[:, 1]) * (px - P[:, 0])

        w0, w1, w2 = edge(B, C), edge(C, A), edge(A, B)
        area = w0 + w1 + w2
        hit = (((w0 >= 0) & (w1 >= 0) & (w2 >= 0) & (area > 0)) | ((w0 <= 0) & (w1 <= 0) & (w2 <= 0) & (area < 0)))
        t, ii, jj, w0, w1, w2, area = t[hit], ii[hit], jj[hit], w0[hit], w1[hit], w2[hit], area[hit]
        z = (w0 * T[t, 0, 2] + w1 * T[t, 1, 2] + w2 * T[t, 2, 2]) / area
        k = np.clip(np.ceil((z - z0) / hz).astype(int), 0, len(zs))
        np.add.at(delta, (ii, jj, k), (-np.sign(area)).astype(np.int16))
        start = stop
    return np.cumsum(delta, axis=2, dtype=np.int16)[:, :, : len(zs)] > 0


def _dot(u, v):
    return np.einsum("ij,ij->i", u, v)


def _point_triangle(p, a, b, c):
    """Distance from each point to its triangle (Ericson's closest-point regions)."""
    ab, ac, ap = b - a, c - a, p - a
    d1, d2 = _dot(ab, ap), _dot(ac, ap)
    bp = p - b
    d3, d4 = _dot(ab, bp), _dot(ac, bp)
    cp = p - c
    d5, d6 = _dot(ab, cp), _dot(ac, cp)
    vc, vb, va = d1 * d4 - d3 * d2, d5 * d2 - d1 * d6, d3 * d6 - d5 * d4
    denom = va + vb + vc
    denom = np.where(np.abs(denom) < 1e-30, 1e-30, denom)
    v, w = vb / denom, vc / denom
    res = a + ab * v[:, None] + ac * w[:, None]
    safe = lambda x: np.where(np.abs(x) < 1e-30, 1e-30, x)  # noqa: E731
    m = (vc <= 0) & (d1 >= 0) & (d3 <= 0)
    res = np.where(m[:, None], a + ab * (d1 / safe(d1 - d3))[:, None], res)
    m = (vb <= 0) & (d2 >= 0) & (d6 <= 0)
    res = np.where(m[:, None], a + ac * (d2 / safe(d2 - d6))[:, None], res)
    m = (va <= 0) & ((d4 - d3) >= 0) & ((d5 - d6) >= 0)
    res = np.where(m[:, None], b + (c - b) * ((d4 - d3) / safe((d4 - d3) + (d5 - d6)))[:, None], res)
    res = np.where(((d1 <= 0) & (d2 <= 0))[:, None], a, res)
    res = np.where(((d3 >= 0) & (d4 <= d3))[:, None], b, res)
    res = np.where(((d6 >= 0) & (d5 <= d6))[:, None], c, res)
    return np.linalg.norm(p - res, axis=1)


def _small_faces(T: np.ndarray, size: float, rounds: int = 10) -> np.ndarray:
    """The triangles, each split in four at its edge middles until no corner is more than size from its centre. They
    cover the same surface, so distances do not change, but a nearest-centre shortlist then finds the right faces
    (a long sliver's centre can be far from the point on it that is nearest)."""
    for _ in range(rounds):
        c = T.mean(1, keepdims=True)
        big = np.linalg.norm(T - c, axis=2).max(1) > size
        if not big.any():
            break
        a, b, d = T[big, 0], T[big, 1], T[big, 2]
        ab, bd, da = (a + b) / 2, (b + d) / 2, (d + a) / 2
        kids = np.concatenate([np.stack(t, 1) for t in ((a, ab, da), (ab, b, bd), (da, bd, d), (ab, bd, da))])
        T = np.concatenate([T[~big], kids])
    return T


def distance_field(mesh: Mesh, axes: list[np.ndarray], band: int = 3, neighbours: int = 10) -> np.ndarray:
    """Signed distance in mm (negative inside) at every grid point, exact within band steps of the surface (to the
    nearest of the faces whose centres are nearest), and +-(band + 1) steps further out."""
    h = axes[0][1] - axes[0][0]
    occ = occupancy(mesh, axes)
    edge = occ ^ ndi.binary_erosion(occ)
    edge |= (~occ) ^ ndi.binary_erosion(~occ, border_value=1)
    near = ndi.binary_dilation(edge, iterations=band)
    del edge
    T = _small_faces(mesh.triangles(), 2 * h)
    tree = cKDTree(T.mean(1))
    k = min(neighbours, len(T))
    clamp = (band + 1) * h
    field = np.where(occ, -clamp, clamp).astype(np.float32)
    I = np.nonzero(near)
    for s in range(0, len(I[0]), 200_000):
        sl = slice(s, s + 200_000)
        P = np.stack([axes[0][I[0][sl]], axes[1][I[1][sl]], axes[2][I[2][sl]]], 1)
        _, idx = tree.query(P, k=k)
        idx = idx.reshape(len(P), -1)
        best = np.full(len(P), np.inf)
        for j in range(idx.shape[1]):
            tri = T[idx[:, j]]
            np.minimum(best, _point_triangle(P, tri[:, 0], tri[:, 1], tri[:, 2]), out=best)
        d = np.minimum(best, clamp)
        inside = occ[I[0][sl], I[1][sl], I[2][sl]]
        field[I[0][sl], I[1][sl], I[2][sl]] = np.where(inside, -d, d)
    return field


def layer_sdf(values: np.ndarray, step: float, up: int = 2) -> np.ndarray:
    """2D signed distance (mm) of the region where a layer's field values are negative. With up > 1 the values are
    read on a grid up times finer (linear between points), so the outline sits between grid points as the field says."""
    inside0 = values < 0
    if not inside0.any():
        return np.full(values.shape, 1e3, np.float32)
    if up > 1:
        n0, n1 = values.shape
        coords = np.mgrid[0 : n0 - 1 + 1e-9 : 1.0 / up, 0 : n1 - 1 + 1e-9 : 1.0 / up]
        inside = ndi.map_coordinates(values, coords, order=1) < 0
    else:
        inside = inside0
    sd = np.where(inside, -(distance_transform_edt(inside) - 0.5), distance_transform_edt(~inside) - 0.5) * (step / up)
    return sd[::up, ::up].astype(np.float32)


def capsule_sdf(P: np.ndarray, a, b, r: float) -> np.ndarray:
    """Distance from points (..., 3) to a capsule from a to b of radius r."""
    a, b = np.asarray(a, float), np.asarray(b, float)
    ab = b - a
    t = np.clip(((P - a) @ ab) / max(float(ab @ ab), 1e-12), 0, 1)
    return np.linalg.norm(P - (a + t[..., None] * ab), axis=-1) - r


def points(axes: list[np.ndarray], sl=None) -> np.ndarray:
    """Grid points (..., 3) of the whole grid or of a slice of it."""
    sl = sl or (slice(None),) * 3
    X, Y, Z = np.meshgrid(axes[0][sl[0]], axes[1][sl[1]], axes[2][sl[2]], indexing="ij")
    return np.stack([X, Y, Z], -1)


def sub_box(axes: list[np.ndarray], lo, hi) -> tuple[slice, slice, slice]:
    """The slice of the grid that covers a box (one point more on each side)."""
    out = []
    for i in range(3):
        a = axes[i]
        i0 = max(0, int(np.searchsorted(a, lo[i])) - 1)
        i1 = min(len(a), int(np.searchsorted(a, hi[i])) + 1)
        out.append(slice(i0, max(i0, i1)))
    return tuple(out)


# ---------------------------------------------------------------- field to mesh

# cube corner n is at (n & 1, n >> 1 & 1, n >> 2 & 1); the six tetrahedra of the Freudenthal split share the diagonal 0-7
_CORNERS = np.array([[n & 1, (n >> 1) & 1, (n >> 2) & 1] for n in range(8)])
_TETS = ((0, 1, 3, 7), (0, 1, 5, 7), (0, 2, 3, 7), (0, 2, 6, 7), (0, 4, 5, 7), (0, 4, 6, 7))


def _cases():
    """For each tetrahedron and each pattern of its four corners being inside (bit q for corner q): the triangles,
    as triples of edges (pairs of corner numbers 0-3), wound so their normals point from inside to outside."""
    table = []
    for tet in _TETS:
        P = _CORNERS[list(tet)].astype(float)
        rows = []
        for code in range(16):
            inside = [(code >> q) & 1 for q in range(4)]
            ins = [q for q in range(4) if inside[q]]
            outs = [q for q in range(4) if not inside[q]]
            tris = []
            if len(ins) in (1, 3):
                lone = ins[0] if len(ins) == 1 else outs[0]
                rest = [q for q in range(4) if q != lone]
                tris = [[(lone, rest[0]), (lone, rest[1]), (lone, rest[2])]]
            elif len(ins) == 2:
                (i1, i2), (o1, o2) = ins, outs
                quad = [(i1, o1), (i1, o2), (i2, o2), (i2, o1)]
                tris = [[quad[0], quad[1], quad[2]], [quad[0], quad[2], quad[3]]]
            fixed = []
            for tri in tris:
                m = [(P[a] + P[b]) / 2 for a, b in tri]
                n = np.cross(m[1] - m[0], m[2] - m[0])
                out_dir = P[outs].mean(0) - P[ins].mean(0)
                fixed.append(tri if n @ out_dir > 0 else [tri[0], tri[2], tri[1]])
            rows.append(fixed)
        table.append(rows)
    return table


_TABLE = _cases()


def tetra_mesh(field: np.ndarray, axes: list[np.ndarray], snap: float = 0.08) -> Mesh:
    """The closed surface where the field is zero, wound outward. The field is padded with outside values, so a solid
    that touches the grid's edge is closed there. A crossing closer than snap (a share of the edge) to a grid point is
    moved onto it and the faces that shrink to nothing are dropped: such slivers have no real area but a random
    normal, which GKod's overhang check would count. If snapping would open the surface it is not done."""
    h = axes[0][1] - axes[0][0]
    f = np.pad(np.asarray(field, np.float32), 1, constant_values=1.0)
    f[f == 0] = 1e-7
    origin = np.array([a[0] for a in axes]) - h
    nx, ny, nz = f.shape
    inside = f < 0
    any_in = np.zeros((nx - 1, ny - 1, nz - 1), bool)
    all_in = np.ones((nx - 1, ny - 1, nz - 1), bool)
    for dx, dy, dz in _CORNERS:
        v = inside[dx : nx - 1 + dx, dy : ny - 1 + dy, dz : nz - 1 + dz]
        any_in |= v
        all_in &= v
    ci, cj, ck = np.nonzero(any_in & ~all_in)
    del any_in, all_in, inside
    flat = f.ravel()
    base = (ci * ny + cj) * nz + ck
    corner_off = (_CORNERS[:, 0] * ny + _CORNERS[:, 1]) * nz + _CORNERS[:, 2]
    keys_all, tvals = [], []
    for t, tet in enumerate(_TETS):
        g = base[:, None] + corner_off[list(tet)][None, :]  # (n, 4) grid indices
        v = flat[g]
        code = ((v < 0) * (1 << np.arange(4))).sum(1)
        for c in range(1, 15):
            rows = np.flatnonzero(code == c)
            if not len(rows):
                continue
            for tri in _TABLE[t][c]:
                ek = []
                for a, b in tri:
                    # every edge of a Freudenthal tetrahedron runs from a corner to one above it on each axis
                    lo, hi = (a, b) if tet[a] < tet[b] else (b, a)
                    step_code = tet[hi] - tet[lo]
                    ek.append(g[rows, lo] * 8 + step_code)
                keys_all.append(np.stack(ek, 1))
        del g, v, code
    if not keys_all:
        return Mesh(np.zeros((0, 3)), np.zeros((0, 3), np.int64))
    keys = np.concatenate(keys_all)
    uniq, inv = np.unique(keys.ravel(), return_inverse=True)
    lo_idx, step_code = uniq // 8, uniq % 8
    hi_idx = lo_idx + (step_code & 1) * ny * nz + ((step_code >> 1) & 1) * nz + ((step_code >> 2) & 1)
    va, vb = flat[lo_idx].astype(np.float64), flat[hi_idx].astype(np.float64)
    s = va / (va - vb)
    pa = np.stack(np.unravel_index(lo_idx, f.shape), 1).astype(np.float64)
    pb = np.stack(np.unravel_index(hi_idx, f.shape), 1).astype(np.float64)
    verts = origin + h * (pa + s[:, None] * (pb - pa))
    faces = inv.reshape(-1, 3)
    plain = Mesh(verts, faces)
    if snap <= 0:
        return plain
    # every crossing near a grid point becomes that grid point (one vertex per grid point)
    near_a, near_b = s < snap, s > 1 - snap
    ids = np.arange(len(uniq)) + int(f.size)
    ids[near_a] = lo_idx[near_a]
    ids[near_b] = hi_idx[near_b]
    pos = verts.copy()
    pos[near_a] = origin + h * pa[near_a]
    pos[near_b] = origin + h * pb[near_b]
    new_id, first, back = np.unique(ids, return_index=True, return_inverse=True)
    snapped = back[faces]
    keep = (snapped[:, 0] != snapped[:, 1]) & (snapped[:, 1] != snapped[:, 2]) & (snapped[:, 2] != snapped[:, 0])
    out = Mesh(pos[first], snapped[keep])
    out = out if closed_surface(out) else plain
    return merge_close(out)


def closed_surface(m: Mesh) -> bool:
    """Every edge used by exactly two faces running along it in opposite directions: meshops.edge_report's test with a
    third of the memory, for the mesher's multi-million-face output."""
    f = m.faces
    if not len(f):
        return False
    n = np.int64(len(m.vertices))
    a = f.ravel()
    b = f[:, [1, 2, 0]].ravel()
    forward = a < b
    key = np.where(forward, a, b) * n + np.where(forward, b, a)
    del a, b
    order = np.argsort(key, kind="stable")
    key, forward = key[order], forward[order]
    del order
    if len(key) % 2 or not (key[0::2] == key[1::2]).all():
        return False
    if len(key) > 2 and not (key[1:-1:2] != key[2::2]).all():
        return False
    return bool((forward[0::2] != forward[1::2]).all())


def merge_close(m: Mesh, tol: float = 2e-4, require_closed: bool = True) -> Mesh:
    """Corners closer than tol become one and the faces that shrink to nothing go. GKod's checks weld corners within
    1e-4 mm when they read an STL, so two corners that close would otherwise crowd an edge there. Kept as it was if
    merging would open the surface (unless require_closed is False)."""
    if len(m.vertices) < 2:
        return m
    pairs = cKDTree(m.vertices).query_pairs(tol, output_type="ndarray")
    if not len(pairs):
        return m
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    n = len(m.vertices)
    _, label = connected_components(coo_matrix((np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])), shape=(n, n)),
                                    directed=False)
    faces = label[m.faces]
    keep = (faces[:, 0] != faces[:, 1]) & (faces[:, 1] != faces[:, 2]) & (faces[:, 2] != faces[:, 0])
    faces = faces[keep]
    # two faces on the same three corners facing opposite ways are a fold with nothing inside: both go
    key = np.sort(faces, axis=1)
    _, inv, counts = np.unique(key, axis=0, return_inverse=True, return_counts=True)
    faces = faces[counts[inv.ravel()] == 1]
    used = np.unique(faces)
    remap = np.full(n, -1, np.int64)
    remap[used] = np.arange(len(used))
    first = np.zeros(label.max() + 1, np.int64)
    first[label[::-1]] = np.arange(n)[::-1]
    out = Mesh(m.vertices[first[used]], remap[faces])
    return out if len(out.faces) and (closed_surface(out) or not require_closed) else m
