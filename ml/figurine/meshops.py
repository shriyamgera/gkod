"""Mesh basics for the figurine layer, on numpy and scipy only (both already pinned in ml/requirements.txt).

A mesh is a vertex array (n, 3) and a face array (m, 3) of indices, wound so that normals point out. Here: reading and
writing STL, OBJ and 3MF, welding corners, pieces, winding, volume and centre of mass, cutting by a horizontal plane,
and filling a flat region bounded by loops (ear clipping, holes joined by bridges) without adding new points, so a cap
shares its corners with the walls it closes and the result stays closed."""

from __future__ import annotations

import re
import struct
import zipfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import breadth_first_order, connected_components


@dataclass
class Mesh:
    vertices: np.ndarray
    faces: np.ndarray

    def __post_init__(self) -> None:
        self.vertices = np.asarray(self.vertices, dtype=np.float64).reshape(-1, 3)
        self.faces = np.asarray(self.faces, dtype=np.int64).reshape(-1, 3)

    def copy(self) -> "Mesh":
        return Mesh(self.vertices.copy(), self.faces.copy())

    @property
    def bounds(self) -> np.ndarray:
        return np.array([self.vertices.min(0), self.vertices.max(0)])

    @property
    def extents(self) -> np.ndarray:
        b = self.bounds
        return b[1] - b[0]

    def triangles(self) -> np.ndarray:
        return self.vertices[self.faces]

    def face_normals(self) -> tuple[np.ndarray, np.ndarray]:
        """Unit normals and areas, one per face (a zero normal for a face with no area)."""
        t = self.triangles()
        n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
        length = np.linalg.norm(n, axis=1)
        unit = np.divide(n, length[:, None], out=np.zeros_like(n), where=length[:, None] > 0)
        return unit, length / 2

    @property
    def area(self) -> float:
        return float(self.face_normals()[1].sum())

    @property
    def volume(self) -> float:
        return float(_signed_volumes(self).sum())

    def center_mass(self) -> np.ndarray:
        """Centre of mass of the solid, taken as uniform (tetrahedra from a point near the middle)."""
        origin = self.vertices.mean(0)
        t = self.triangles() - origin
        vol = np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])) / 6
        total = vol.sum()
        if abs(total) < 1e-12:
            return origin
        return origin + (vol[:, None] * t.sum(1) / 4).sum(0) / total

    def transformed(self, rotation: np.ndarray | None = None, scale: float = 1.0, shift=(0.0, 0.0, 0.0)) -> "Mesh":
        v = self.vertices
        if rotation is not None:
            v = v @ np.asarray(rotation).T
        return Mesh(v * scale + np.asarray(shift, dtype=np.float64), self.faces.copy())


def _signed_volumes(mesh: Mesh) -> np.ndarray:
    t = mesh.triangles() - mesh.vertices.mean(0) if len(mesh.vertices) else mesh.triangles()
    return np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])) / 6


def concatenate(meshes: list[Mesh]) -> Mesh:
    vs, fs, offset = [], [], 0
    for m in meshes:
        vs.append(m.vertices)
        fs.append(m.faces + offset)
        offset += len(m.vertices)
    return Mesh(np.concatenate(vs), np.concatenate(fs))


# ---------------------------------------------------------------- reading and writing


def read_triangles(path: str | Path) -> np.ndarray:
    """Triangle soup (k, 3, 3) from an STL (binary or ASCII), OBJ or 3MF file."""
    path = Path(path)
    data = path.read_bytes()
    suffix = path.suffix.lower()
    if suffix == ".obj":
        return _read_obj(data.decode("utf-8", "replace"))
    if suffix == ".3mf":
        return _read_3mf(data)
    if len(data) >= 84:
        count = struct.unpack("<I", data[80:84])[0]
        if len(data) == 84 + 50 * count:
            rows = np.frombuffer(data, dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]), count=count, offset=84)
            return rows["v"].astype(np.float64)
    text = data.decode("ascii", "replace")
    nums = re.findall(r"vertex\s+(\S+)\s+(\S+)\s+(\S+)", text)
    if not nums:
        raise ValueError(f"{path} is not an STL, OBJ or 3MF file this reader understands")
    return np.array(nums, dtype=np.float64).reshape(-1, 3, 3)


def _read_obj(text: str) -> np.ndarray:
    verts, faces = [], []
    for line in text.splitlines():
        parts = line.split()
        if not parts:
            continue
        if parts[0] == "v":
            verts.append([float(x) for x in parts[1:4]])
        elif parts[0] == "f":
            idx = [int(p.split("/")[0]) for p in parts[1:]]
            idx = [i - 1 if i > 0 else len(verts) + i for i in idx]
            for k in range(1, len(idx) - 1):
                faces.append([idx[0], idx[k], idx[k + 1]])
    return np.array(verts, dtype=np.float64)[np.array(faces, dtype=np.int64)]


def _read_3mf(data: bytes) -> np.ndarray:
    # Regular expressions instead of an XML parser: this venv's XML module needs a DYLD fix (see ml/README.md).
    import io

    out = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for name in z.namelist():
            if not name.lower().endswith(".model"):
                continue
            xml = z.read(name).decode("utf-8", "replace")
            for obj in re.findall(r"<(?:\w+:)?mesh>(.*?)</(?:\w+:)?mesh>", xml, re.S):
                v = re.findall(r'<(?:\w+:)?vertex\s+x="([^"]+)"\s+y="([^"]+)"\s+z="([^"]+)"', obj)
                t = re.findall(r'<(?:\w+:)?triangle\s+v1="(\d+)"\s+v2="(\d+)"\s+v3="(\d+)"', obj)
                if v and t:
                    out.append(np.array(v, dtype=np.float64)[np.array(t, dtype=np.int64)])
    if not out:
        raise ValueError("no mesh found in the 3MF file")
    return np.concatenate(out)


def write_stl(mesh: Mesh, path: str | Path) -> None:
    normals, _ = mesh.face_normals()
    rows = np.zeros(len(mesh.faces), dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]))
    rows["n"] = normals
    rows["v"] = mesh.triangles()
    with open(path, "wb") as f:
        f.write(b"GKod figurine".ljust(80, b" "))
        f.write(struct.pack("<I", len(rows)))
        f.write(rows.tobytes())


def write_3mf(meshes: list[Mesh], path: str | Path, names: list[str] | None = None) -> None:
    """A 3MF with one object per mesh, in millimetres, written with zipfile only."""
    names = names or [f"part {i + 1}" for i in range(len(meshes))]
    objects, items = [], []
    for i, (m, name) in enumerate(zip(meshes, names), start=1):
        verts = "".join(f'<vertex x="{x:.5f}" y="{y:.5f}" z="{z:.5f}"/>' for x, y, z in m.vertices)
        tris = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in m.faces)
        safe = name.replace("&", "and").replace('"', "'").replace("<", "(").replace(">", ")")
        objects.append(f'<object id="{i}" name="{safe}" type="model"><mesh><vertices>{verts}</vertices><triangles>{tris}</triangles></mesh></object>')
        items.append(f'<item objectid="{i}"/>')
    model = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
        f'<resources>{"".join(objects)}</resources><build>{"".join(items)}</build></model>'
    )
    types = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>'
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Target="/3D/3dmodel.model" Id="rel0" '
        'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>'
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", types)
        z.writestr("_rels/.rels", rels)
        z.writestr("3D/3dmodel.model", model)


# ---------------------------------------------------------------- topology


def weld(triangles: np.ndarray, tol: float | None = None) -> Mesh:
    """Corners closer than tol become one vertex; faces that lose a corner that way are dropped."""
    pts = triangles.reshape(-1, 3)
    if tol is None:
        tol = max(1e-9, 1e-7 * float(np.ptp(pts, axis=0).max()))
    keys = np.round(pts / tol).astype(np.int64)
    _, first, inverse = np.unique(keys, axis=0, return_index=True, return_inverse=True)
    faces = inverse.reshape(-1, 3)
    keep = (faces[:, 0] != faces[:, 1]) & (faces[:, 1] != faces[:, 2]) & (faces[:, 2] != faces[:, 0])
    return compact(Mesh(pts[first], faces[keep]))


def compact(mesh: Mesh) -> Mesh:
    """Drops vertices no face uses."""
    used = np.unique(mesh.faces)
    remap = np.full(len(mesh.vertices), -1, dtype=np.int64)
    remap[used] = np.arange(len(used))
    return Mesh(mesh.vertices[used], remap[mesh.faces])


def _directed_edges(faces: np.ndarray) -> np.ndarray:
    return np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]])


def edge_report(mesh: Mesh) -> dict:
    """Closed means every edge is used by exactly two faces that run along it in opposite directions."""
    d = _directed_edges(mesh.faces)
    n = len(mesh.vertices)
    und = np.sort(d, axis=1)
    key = und[:, 0] * n + und[:, 1]
    _, inv, counts = np.unique(key, return_inverse=True, return_counts=True)
    direction = np.where(d[:, 0] < d[:, 1], 1, -1)
    turn = np.bincount(inv, weights=direction, minlength=len(counts))
    open_edges = int((counts == 1).sum())
    crowded = int((counts > 2).sum())
    flipped = int(((counts == 2) & (turn != 0)).sum())
    return {
        "edges": int(len(counts)),
        "open_edges": open_edges,
        "crowded_edges": crowded,
        "flipped_edges": flipped,
        "watertight": open_edges == 0 and crowded == 0,
        "winding_consistent": flipped == 0,
    }


def is_closed(mesh: Mesh) -> bool:
    r = edge_report(mesh)
    return r["watertight"] and r["winding_consistent"] and mesh.volume > 0


def face_components(mesh: Mesh) -> np.ndarray:
    """A piece label for each face: faces that share a vertex are in the same piece."""
    n = len(mesh.vertices)
    d = _directed_edges(mesh.faces)
    graph = coo_matrix((np.ones(len(d)), (d[:, 0], d[:, 1])), shape=(n, n))
    _, labels = connected_components(graph, directed=False)
    return labels[mesh.faces[:, 0]]


def split_pieces(mesh: Mesh) -> list[Mesh]:
    labels = face_components(mesh)
    return [compact(Mesh(mesh.vertices, mesh.faces[labels == k])) for k in np.unique(labels)]


def orient_outward(mesh: Mesh) -> tuple[Mesh, int]:
    """Winds every face the same way as its neighbours, then outward (positive volume) per piece.
    Returns the mesh and how many faces were turned."""
    faces = mesh.faces.copy()
    m, n = len(faces), len(mesh.vertices)
    d = _directed_edges(faces)
    und = np.sort(d, axis=1)
    key = und[:, 0] * n + und[:, 1]
    order = np.argsort(key, kind="stable")
    ks = key[order]
    starts = np.flatnonzero(np.r_[True, ks[1:] != ks[:-1]])
    counts = np.diff(np.r_[starts, len(ks)])
    two = starts[counts == 2]  # only edges with exactly two faces link faces
    a, b = order[two], order[two + 1]
    face_of = np.tile(np.arange(m), 3)
    fa, fb = face_of[a], face_of[b]
    same_dir = d[a, 0] == d[b, 0]  # consistent neighbours run along their shared edge in opposite directions
    turned = 0
    if same_dir.any():
        rel = coo_matrix((same_dir.astype(np.int8) + 1, (fa, fb)), shape=(m, m)).tocsr()
        rel = (rel + rel.T).tocsr()
        flip = [False] * m
        seen = np.zeros(m, dtype=bool)
        for start in range(m):
            if seen[start]:
                continue
            nodes, pred = breadth_first_order(rel, start, directed=False, return_predecessors=True)
            seen[nodes] = True
            if len(nodes) < 2:
                continue
            kids = nodes[1:]
            parents = pred[kids]
            r = np.asarray(rel[kids, parents]).ravel() == 2
            for node, p, rr in zip(kids.tolist(), parents.tolist(), r.tolist()):
                flip[node] = flip[p] ^ rr
        flip = np.array(flip, dtype=bool)
        faces[flip] = faces[flip][:, ::-1]
        turned = int(flip.sum())
    out = Mesh(mesh.vertices, faces)
    labels = face_components(out)
    vols = np.bincount(labels, weights=_signed_volumes(out))
    neg = vols[labels] < 0
    if neg.any():
        out.faces[neg] = out.faces[neg][:, ::-1]
        turned += int(neg.sum())
    return out, turned


# ---------------------------------------------------------------- cutting by a horizontal plane


def safe_level(mesh: Mesh, z: float, tol: float = 2e-4, min_tol: float = 5e-5) -> float:
    """A level next to z with no vertex within tol of it, so cut points never land on (or weld into) a corner.

    Where the vertices lie too thick for that, as on a generated figure whose flat base slopes gently through z (tens of
    thousands of corners within a millimetre of height), the nearest gap between corners that leaves tol on each side,
    with tol halved down to min_tol (still far more than an STL's float precision and weld()'s tolerance), looking
    0.05 mm, then 0.5 mm, then 2 mm either side of z."""
    zs = mesh.vertices[:, 2]
    for k in range(200):
        step = (k + 1) // 2 * (1 if k % 2 else -1) * 1.37 * tol
        level = z + step
        if np.abs(zs - level).min() >= tol:
            return float(level)
    for window in (0.05, 0.5, 2.0):
        near = np.sort(zs[np.abs(zs - z) <= window + tol])
        mids, half = (near[:-1] + near[1:]) / 2, np.diff(near) / 2
        inside = np.abs(mids - z) <= window
        clearance = tol
        while clearance >= min_tol:
            fits = np.flatnonzero(inside & (half >= clearance))
            if len(fits):
                return float(mids[fits[np.argmin(np.abs(mids[fits] - z))]])
            clearance /= 2
    raise ValueError(f"no clean cutting level near z = {z}")


def _crossings(mesh: Mesh, z: float):
    """Faces that cross the level: rolled so the lone vertex (alone on its side) comes first."""
    above = mesh.vertices[:, 2] > z
    count = above[mesh.faces].sum(1)
    cross = (count == 1) | (count == 2)
    fc = mesh.faces[cross]
    lone_above = count[cross] == 1
    ab = above[fc]
    lone = np.where(lone_above, np.argmax(ab, 1), np.argmin(ab, 1))
    rolled = np.take_along_axis(fc, (lone[:, None] + np.arange(3)) % 3, 1)
    n = len(mesh.vertices)
    e1 = np.sort(rolled[:, [0, 1]], 1)
    e2 = np.sort(rolled[:, [0, 2]], 1)
    keys = np.concatenate([e1[:, 0] * n + e1[:, 1], e2[:, 0] * n + e2[:, 1]])
    ukeys, inv = np.unique(keys, return_inverse=True)
    i0, i1 = ukeys // n, ukeys % n
    v0, v1 = mesh.vertices[i0], mesh.vertices[i1]
    t = (z - v0[:, 2]) / (v1[:, 2] - v0[:, 2])
    pts = v0 + t[:, None] * (v1 - v0)
    pts[:, 2] = z
    k = len(rolled)
    return above, count, rolled, lone_above, inv[:k], inv[k:], pts


def section_segments(mesh: Mesh, z: float) -> np.ndarray:
    """Segments (s, 2, 2) of the cross-section at z, each running the way the lower part's boundary runs
    (so the solid lies to the right of each segment)."""
    _, _, rolled, lone_above, pab, pac, pts = _crossings(mesh, z)
    start = np.where(lone_above, pac, pab)
    end = np.where(lone_above, pab, pac)
    return np.stack([pts[start, :2], pts[end, :2]], axis=1)


def section_area(mesh: Mesh, z: float) -> float:
    s = section_segments(mesh, z)
    if len(s) == 0:
        return 0.0
    return float(-(s[:, 0, 0] * s[:, 1, 1] - s[:, 1, 0] * s[:, 0, 1]).sum() / 2)


def cut(mesh: Mesh, z: float, keep: str) -> tuple[Mesh, list[np.ndarray]]:
    """The part of a closed mesh above or below the level z (which must be a safe_level), left open,
    and its boundary loops as vertex indices in the order the kept faces run along them."""
    above, count, rolled, lone_above, pab, pac, pts = _crossings(mesh, z)
    n = len(mesh.vertices)
    want_above = keep == "above"
    whole = mesh.faces[(count == 3) if want_above else (count == 0)]
    lone_kept = lone_above == want_above
    a, b, c = rolled[:, 0], rolled[:, 1], rolled[:, 2]
    qab, qac = n + pab, n + pac
    tri = np.stack([a, qab, qac], 1)[lone_kept]
    quad1 = np.stack([qab, b, c], 1)[~lone_kept]
    quad2 = np.stack([qab, c, qac], 1)[~lone_kept]
    faces = np.concatenate([whole, tri, quad1, quad2])
    verts = np.concatenate([mesh.vertices, pts])
    seg_start = np.where(lone_kept, qab, qac)
    seg_end = np.where(lone_kept, qac, qab)
    used = np.unique(faces)
    remap = np.full(len(verts), -1, dtype=np.int64)
    remap[used] = np.arange(len(used))
    out = Mesh(verts[used], remap[faces])
    loops = chain_loops(remap[seg_start], remap[seg_end])
    return out, loops


def chain_loops(start: np.ndarray, end: np.ndarray) -> list[np.ndarray]:
    """Joins directed segments into closed loops. Each point must start exactly one segment."""
    if len(start) == 0:
        return []
    if len(np.unique(start)) != len(start):
        raise ValueError("the cross-section is not a set of simple loops (the mesh is not closed at the cut)")
    nxt = dict(zip(start.tolist(), end.tolist()))
    loops, seen = [], set()
    for s in start.tolist():
        if s in seen:
            continue
        loop, p = [], s
        while p not in seen:
            seen.add(p)
            loop.append(p)
            if p not in nxt:
                raise ValueError("an open cross-section loop (the mesh is not closed at the cut)")
            p = nxt[p]
        if p != s:
            raise ValueError("cross-section loops run into each other (the mesh is not closed at the cut)")
        loops.append(np.array(loop, dtype=np.int64))
    return loops


# ---------------------------------------------------------------- filling flat regions


def signed_area(p: np.ndarray) -> float:
    x, y = p[:, 0], p[:, 1]
    return float((x * np.roll(y, -1) - np.roll(x, -1) * y).sum() / 2)


def points_in_polygon(points: np.ndarray, poly: np.ndarray) -> np.ndarray:
    """Even-odd test of many points against one polygon."""
    x, y = points[:, 0][:, None], points[:, 1][:, None]
    ax, ay = poly[:, 0][None, :], poly[:, 1][None, :]
    bx, by = np.roll(poly[:, 0], -1)[None, :], np.roll(poly[:, 1], -1)[None, :]
    spans = (ay > y) != (by > y)
    with np.errstate(divide="ignore", invalid="ignore"):
        xi = ax + (y - ay) * (bx - ax) / (by - ay)
    return (spans & (x < xi)).sum(1) % 2 == 1


def fill_region(xy: np.ndarray, loops: list[np.ndarray]) -> np.ndarray:
    """Triangles (k, 3) over the indices of xy that fill the region bounded by loops, wound counter-clockwise.
    Loops that run counter-clockwise are outer edges, clockwise ones are holes. No points are added."""
    loops = [np.asarray(l, dtype=np.int64) for l in loops if len(l) >= 3]
    areas = [signed_area(xy[l]) for l in loops]
    outers = [i for i, a in enumerate(areas) if a > 0]
    holes = [i for i, a in enumerate(areas) if a < 0]
    owner: dict[int, list[int]] = {o: [] for o in outers}
    for h in holes:
        probe = xy[loops[h][:1]]
        best, best_area = None, np.inf
        for o in outers:
            if abs(areas[o]) < best_area and points_in_polygon(probe, xy[loops[o]])[0]:
                best, best_area = o, abs(areas[o])
        if best is None:
            raise ValueError("a hole loop lies outside every outer loop")
        owner[best].append(h)
    out = []
    for o in outers:
        poly = _bridge_holes(xy, list(loops[o]), [list(loops[h]) for h in owner[o]])
        out.extend(_ear_clip(xy, poly))
    return np.array(out, dtype=np.int64).reshape(-1, 3)


def _cross(o, a, b) -> float:
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _bridge_holes(xy: np.ndarray, outer: list[int], holes: list[list[int]]) -> list[int]:
    """Joins each hole to the outer loop by a two-way bridge (Eberly, "Triangulation by Ear Clipping")."""
    poly = list(outer)
    holes = sorted(holes, key=lambda h: -xy[h, 0].max())
    for h in holes:
        m = int(np.argmax(xy[h, 0]))
        h = h[m:] + h[:m]
        k = _bridge_vertex(xy, poly, xy[h[0]])
        poly = poly[: k + 1] + h + [h[0], poly[k]] + poly[k + 1 :]
    return poly


def _bridge_vertex(xy: np.ndarray, poly: list[int], m: np.ndarray) -> int:
    pts = xy[poly]
    a, b = pts, np.roll(pts, -1, axis=0)
    lo, hi = np.minimum(a[:, 1], b[:, 1]), np.maximum(a[:, 1], b[:, 1])
    ok = (lo <= m[1]) & (m[1] <= hi) & (a[:, 1] != b[:, 1])
    with np.errstate(divide="ignore", invalid="ignore"):
        xi = a[:, 0] + (m[1] - a[:, 1]) * (b[:, 0] - a[:, 0]) / (b[:, 1] - a[:, 1])
    ok &= xi >= m[0]
    if not ok.any():
        raise ValueError("no bridge from a hole to its outer loop")
    e = int(np.argmin(np.where(ok, xi, np.inf)))
    hit = np.array([xi[e], m[1]])
    k = e if a[e, 0] >= b[e, 0] else (e + 1) % len(poly)
    cand = pts[k]
    # Any vertex inside the triangle (m, hit, cand) would block the view; take the one at the smallest angle.
    tri = (m, hit, cand) if _cross(m, hit, cand) > 0 else (m, cand, hit)
    inside = (
        (np.array([_cross(tri[0], tri[1], p) for p in pts]) > 0)
        & (np.array([_cross(tri[1], tri[2], p) for p in pts]) > 0)
        & (np.array([_cross(tri[2], tri[0], p) for p in pts]) > 0)
    )
    inside[k] = False
    if inside.any():
        idx = np.nonzero(inside)[0]
        d = pts[idx] - m
        ang = np.abs(np.arctan2(d[:, 1], d[:, 0]))
        dist = np.hypot(d[:, 0], d[:, 1])
        k = int(idx[np.lexsort((dist, ang))[0]])
    # The same vertex may appear more than once after earlier bridges: take the copy whose corner faces m.
    target = poly[k]
    n = len(poly)
    for j in [i for i in range(n) if poly[i] == target]:
        v, u, w = xy[poly[j]], xy[poly[j - 1]], xy[poly[(j + 1) % n]]
        a_dir, b_dir, d = w - v, u - v, m - v
        cab = a_dir[0] * b_dir[1] - a_dir[1] * b_dir[0]
        c1 = a_dir[0] * d[1] - a_dir[1] * d[0]
        c2 = d[0] * b_dir[1] - d[1] * b_dir[0]
        if (cab > 0 and c1 > 0 and c2 > 0) or (cab <= 0 and (c1 > 0 or c2 > 0)):
            return j
    return k


def _ear_clip(xy: np.ndarray, poly: list[int]) -> list[tuple[int, int, int]]:
    n = len(poly)
    if n < 3:
        return []
    p = xy[np.array(poly)]
    scale = float(np.ptp(p, axis=0).max()) or 1.0
    eps = 1e-12 * scale * scale
    prev = np.roll(np.arange(n), 1)
    nxt = np.roll(np.arange(n), -1)
    active = np.ones(n, dtype=bool)
    ids = np.array(poly)

    def turn(i: int) -> float:
        return _cross(p[prev[i]], p[i], p[nxt[i]])

    reflex = np.array([turn(i) < -eps for i in range(n)])
    tris: list[tuple[int, int, int]] = []

    def is_ear(i: int) -> bool:
        a, b = prev[i], nxt[i]
        if _cross(p[a], p[i], p[b]) < -eps:
            return False
        cand = np.nonzero(active & reflex)[0]
        cand = cand[(cand != a) & (cand != i) & (cand != b)]
        if len(cand) == 0:
            return True
        q = p[cand]
        same = (
            np.all(q == p[a], axis=1) | np.all(q == p[i], axis=1) | np.all(q == p[b], axis=1)
        )
        q = q[~same]
        if len(q) == 0:
            return True
        pa, pi, pb = p[a], p[i], p[b]
        c1 = (pi[0] - pa[0]) * (q[:, 1] - pa[1]) - (pi[1] - pa[1]) * (q[:, 0] - pa[0])
        c2 = (pb[0] - pi[0]) * (q[:, 1] - pi[1]) - (pb[1] - pi[1]) * (q[:, 0] - pi[0])
        c3 = (pa[0] - pb[0]) * (q[:, 1] - pb[1]) - (pa[1] - pb[1]) * (q[:, 0] - pb[0])
        return not np.any((c1 >= -eps) & (c2 >= -eps) & (c3 >= -eps))

    # A corner this close to the line through its two neighbours makes a triangle with no area, whose facing is only
    # rounding (a cut through a quad puts a point on its diagonal, exactly on the line between the points either side).
    # Clipped late, once a neighbour has gone, the corner gets a triangle with real area instead.
    thin = 1e-6 * scale

    def flat(i: int) -> bool:
        return abs(turn(i)) <= thin * float(np.hypot(*(p[nxt[i]] - p[prev[i]])))

    def clip(i: int) -> None:
        a, b = prev[i], nxt[i]
        if not (ids[a] == ids[b] or ids[a] == ids[i] or ids[i] == ids[b]):
            tris.append((int(ids[a]), int(ids[i]), int(ids[b])))
        nxt[a], prev[b] = b, a
        active[i] = False
        reflex[a] = turn(a) < -eps
        reflex[b] = turn(b) < -eps

    count, i, stall = n, 0, 0
    while count > 3:
        if is_ear(i) and not flat(i):
            nxt_i = nxt[i]
            clip(i)
            count -= 1
            i, stall = nxt_i, 0
            continue
        i = nxt[i]
        stall += 1
        if stall > count:
            # No ear with area: clip an ear with none (corners on a straight line), else (rounding or a touching loop)
            # the most convex corner, so the fill still closes.
            live = np.nonzero(active)[0]
            ears = [int(j) for j in live if is_ear(int(j))]
            j = ears[0] if ears else int(live[np.argmax([turn(j) for j in live])])
            nxt_j = nxt[j]
            clip(j)
            count -= 1
            i, stall = nxt_j, 0
    a = int(np.nonzero(active)[0][0])
    b, c = nxt[a], nxt[nxt[a]]
    if len({int(ids[a]), int(ids[b]), int(ids[c])}) == 3:
        tris.append((int(ids[a]), int(ids[b]), int(ids[c])))
    return tris


def flat_faces(vertices: np.ndarray, loops: list[np.ndarray], up: bool) -> np.ndarray:
    """Faces that fill a horizontal region whose loops are given in the order its own faces run along them.
    up: the region's normal points to +z (else -z)."""
    xy = vertices[:, :2].copy()
    if not up:
        xy[:, 1] = -xy[:, 1]
    return fill_region(xy, loops)


# ---------------------------------------------------------------- simple solids (for tests and add-ons)


def box(size=(1.0, 1.0, 1.0), center=(0.0, 0.0, 0.0)) -> Mesh:
    sx, sy, sz = np.asarray(size, dtype=np.float64) / 2
    v = np.array([[x, y, z] for z in (-sz, sz) for y in (-sy, sy) for x in (-sx, sx)]) + np.asarray(center)
    f = [[0, 2, 1], [1, 2, 3], [4, 5, 6], [5, 7, 6], [0, 1, 4], [1, 5, 4], [2, 6, 3], [3, 6, 7], [0, 4, 2], [2, 4, 6], [1, 3, 5], [3, 7, 5]]
    return Mesh(v, f)


def lathe(radii, heights, segments: int = 48) -> Mesh:
    """A closed solid of revolution about the z axis. Profile points with radius 0 become poles;
    the first and last points close the ends (a flat disc where the radius there is above 0)."""
    r = np.asarray(radii, dtype=np.float64)
    z = np.asarray(heights, dtype=np.float64)
    ang = np.linspace(0, 2 * np.pi, segments, endpoint=False)
    verts, rings = [], []
    for ri, zi in zip(r, z):
        if ri <= 0:
            rings.append([len(verts)])
            verts.append([0.0, 0.0, zi])
        else:
            start = len(verts)
            verts.extend(np.stack([ri * np.cos(ang), ri * np.sin(ang), np.full(segments, zi)], 1).tolist())
            rings.append(list(range(start, start + segments)))
    faces = []
    if len(rings[0]) > 1:  # bottom disc, facing down
        c = len(verts)
        verts.append([0.0, 0.0, z[0]])
        ring = rings[0]
        faces += [[c, ring[(k + 1) % segments], ring[k]] for k in range(segments)]
    for lo, hi in zip(rings[:-1], rings[1:]):
        for k in range(segments):
            k1 = (k + 1) % segments
            if len(lo) == 1:
                faces.append([lo[0], hi[k1], hi[k]])
            elif len(hi) == 1:
                faces.append([lo[k], lo[k1], hi[0]])
            else:
                faces += [[lo[k], lo[k1], hi[k1]], [lo[k], hi[k1], hi[k]]]
    if len(rings[-1]) > 1:  # top disc, facing up
        c = len(verts)
        verts.append([0.0, 0.0, z[-1]])
        ring = rings[-1]
        faces += [[c, ring[k], ring[(k + 1) % segments]] for k in range(segments)]
    return Mesh(np.array(verts), np.array(faces))


def capsule(radius: float, length: float, segments: int = 48, rings: int = 12) -> Mesh:
    """A capsule along z from 0 to length + 2 * radius."""
    t = np.linspace(-np.pi / 2, 0, rings + 1)
    r1, z1 = radius * np.cos(t), radius + radius * np.sin(t)
    r2, z2 = r1[::-1], radius + length - radius * np.sin(t)[::-1]
    r = np.concatenate([r1, r2[1:] if length == 0 else r2])
    z = np.concatenate([z1, z2[1:] if length == 0 else z2])
    r[0] = r[-1] = 0
    return lathe(r, z, segments)


def sphere(radius: float, segments: int = 48, rings: int = 24) -> Mesh:
    t = np.linspace(-np.pi / 2, np.pi / 2, rings + 1)
    r = radius * np.cos(t)
    r[0] = r[-1] = 0
    return lathe(r, radius * np.sin(t), segments)
