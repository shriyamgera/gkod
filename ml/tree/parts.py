"""Training parts as structures and size values. A structure (signature) is a part without its sizes: family, body
kind and style, and every feature with its face, pattern and flags. Every named size of a part is read from its code."""

from __future__ import annotations

import json
import re
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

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
        by[signature(row["tree"])].append(row)
    out = {}
    for sig, members in by.items():
        members.sort(key=lambda r: r["id"])
        values: dict[str, list[float]] = defaultdict(list)
        for r in members:
            for name, v in sizes_of(r["code"]).items():
                values[name].append(v)
        titles = Counter(r["title"] for r in members)
        out[sig] = Structure(sig, members[0]["family"], members[0]["tree"], titles.most_common(1)[0][0], len(members),
                             {n: statistics.median_low(v) for n, v in values.items()})
    return out
