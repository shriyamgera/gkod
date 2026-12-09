"""GKod's own print checks from Python, so the overhang numbers here are the ones `gkod check` gives.

The overhang check's 5 mm "held up nearby" rule (checks/src/support.ts, near.ts) walks down walls and casts rays through
the solid; rather than keep a second copy of it in Python that could drift, this runs the same TypeScript through Node
(gkod_overhang.mjs, which needs only Node 22.18 or later and the repo's checks/src folder, no npm install). When Node or
the folder is missing, available() is False and callers fall back to the plain steep-face count in printprep."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy as np

from .meshops import Mesh, write_stl

SCRIPT = Path(__file__).with_name("gkod_overhang.mjs")
CHECKS = Path(__file__).resolve().parents[2] / "checks" / "src" / "index.ts"


def available() -> bool:
    return shutil.which("node") is not None and CHECKS.exists()


def check(mesh: Mesh, rotations: list[np.ndarray] | None = None, band_mm: float = 5.0, timeout: float = 900,
          triangles: bool = False) -> list[dict] | None:
    """The four GKod checks on the mesh turned by each rotation (default: as it is), with the area that would sag
    (seen from below, mm²) in all and by height band, and with triangles=True the indices of the faces that would
    sag (in mesh.faces order). None when GKod's checks cannot be run here."""
    if not available():
        return None
    rotations = rotations if rotations is not None else [np.eye(3)]
    with tempfile.TemporaryDirectory() as tmp:
        stl, opts = Path(tmp) / "part.stl", Path(tmp) / "options.json"
        write_stl(mesh, stl)
        opts.write_text(json.dumps({"rotations": [np.asarray(r, float).ravel().tolist() for r in rotations], "band": band_mm,
                                    "triangles": triangles}))
        done = subprocess.run(["node", str(SCRIPT), str(stl), str(opts)], capture_output=True, text=True, timeout=timeout)
    if done.returncode != 0:
        raise RuntimeError(f"GKod's checks failed: {done.stderr.strip()[-500:]}")
    return json.loads(done.stdout)
