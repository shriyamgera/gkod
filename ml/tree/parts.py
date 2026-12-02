"""Training parts as structures and size values. A structure (signature) is a part without its sizes: family, body
kind and style, and every feature with its face, pattern and flags. Every named size of a part is read from its code."""

from __future__ import annotations

import hashlib
import json
import re
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

SIZE_LINE = re.compile(r"^([A-Za-z_]\w*)\s*=\s*(-?[\d.]+)\s*;\s*//\s*\[", re.M)
# facts that state a size under another name: n compartments need n - 1 dividers
CONVERTED = {"compartment_count": ("divider_count", -1)}


def signature(tree: dict) -> str:
    b = tree["body"]
    style = [b["kind"]]
    if "corner" in b:
        style.append(b["corner"])
    if b.get("hex"):
        style.append("hex")
    if "sides" in b:
        style.append(f"sides{b['sides']}")
    feats = []
    for f in tree["features"]:
        bits = [f["kind"]]
        if "face" in f:
            bits.append(str(f["face"]))
        if "place" in f:
            bits.append(f["place"]["pattern"])
        if f.get("countersink"):
            bits.append("countersink")
        if f.get("hex"):
            bits.append("hex")
        if "along" in f:
            bits.append(f"along-{f['along']}")
        feats.append(":".join(bits))
    return f"{tree['family']}|{'/'.join(style)}|{'+'.join(sorted(feats)) or '-'}"


def structure_of(row: dict) -> str:
    """The structure of a training part: its signature and its exact set of named sizes (a flange with screw holes and
    one without have the same features but other sizes), so every part of a structure has the same sizes."""
    names = ",".join(sorted(sizes_of(row["code"])))
    return f"{signature(row['tree'])}#{hashlib.sha256(names.encode()).hexdigest()[:6]}"


def sizes_of(code: str) -> dict[str, float]:
    """The named sizes of a part's code, before its hidden values."""
    return {n: float(v) for n, v in SIZE_LINE.findall(code.split("/* [Hidden] */")[0])}


@dataclass
class Structure:
    signature: str
    family: str
    tree: dict
    title: str
    count: int = 0
    medians: dict[str, float] = field(default_factory=dict)
    # every training part of the structure: its sizes, one row a part, one column a name (NaN where it has none)
    names: list[str] = field(default_factory=list)
    table: np.ndarray = field(default_factory=lambda: np.zeros((0, 0)))

    def order(self, stated: dict[str, float]) -> np.ndarray:
        """The structure's training parts, the ones whose stated sizes are closest first (each size scaled by its spread)."""
        cols = [self.names.index(n) for n in self.names if n in stated]
        if not cols:
            return np.arange(self.count)
        sub = self.table[:, cols]
        spread = np.nanstd(sub, axis=0) + 1e-6
        gap = np.nansum(((sub - np.array([stated[self.names[c]] for c in cols])) / spread) ** 2, axis=1)
        return np.argsort(gap, kind="stable")

    def like(self, stated: dict[str, float], k: int) -> list[dict[str, float]]:
        """The sizes of the `k` closest real parts, the stated ones put in: each is a combination the generator made."""
        out = []
        for i in self.order(stated)[:k]:
            own = {n: float(v) for n, v in zip(self.names, self.table[i]) if not np.isnan(v)}
            out.append({**own, **stated})
        return out

    def nearest(self, stated: dict[str, float], k: int = 15) -> dict[str, float]:
        """Every size from the `k` training parts whose stated sizes are closest (each size scaled by its spread), as
        their lower median. With nothing stated, or too few parts, the structure's medians."""
        known = [n for n in self.names if n in stated]
        if not known or self.count < 5:
            return dict(self.medians)
        near = self.table[self.order(stated)[: min(k, self.count)]]
        out = dict(self.medians)
        for j, name in enumerate(self.names):
            col = near[:, j][~np.isnan(near[:, j])]
            if len(col):
                out[name] = statistics.median_low(col.tolist())
        return out


def read_rows(paths: list[Path]) -> list[dict]:
    rows = []
    for path in paths:
        with path.open() as f:
            rows += [json.loads(line) for line in f if line.strip()]
    return rows


def structures(rows: list[dict]) -> dict[str, Structure]:
    """Every structure in the training parts, with a template part and the median of each of its sizes. The template
    only gives the structure: every size is set when a part is made. The lower middle is used for an even count."""
    by: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        by[structure_of(row)].append(row)
    out = {}
    for sig, members in by.items():
        members.sort(key=lambda r: r["id"])
        values: dict[str, list[float]] = defaultdict(list)
        for r in members:
            for name, v in sizes_of(r["code"]).items():
                values[name].append(v)
        titles = Counter(r["title"] for r in members)
        names = sorted(values)
        table = np.array([[sizes_of(r["code"]).get(n, np.nan) for n in names] for r in members], dtype=float)
        out[sig] = Structure(sig, members[0]["family"], members[0]["tree"], titles.most_common(1)[0][0], len(members),
                             {n: statistics.median_low(v) for n, v in values.items()}, names, table)
    return out
