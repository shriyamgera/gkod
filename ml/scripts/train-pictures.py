"""Pictures of the training parts, for run 10 (our model reads pictures): each part's own generator code, compiled by
the site's compiler and drawn by the site's renderer with `gkod render --plain` (no bed, no grid, no size label, so a
picture carries no text and no scale: sizes still come from the words). The same style as the benchmark's reference
pictures (ml/bench/gkod_bench/pictures.py), at a smaller size so a picture costs fewer tokens.

    ml/.venv/bin/python ml/scripts/train-pictures.py --parts data/sets/v1/train/create.jsonl \
        --out results/pictures/train-plain-448

Writes <out>/<id>-<view>.png and <out>/manifest.jsonl (id, family, view, path, sha256, width, height). Resumes: a part
whose picture is already there is skipped. The renderer gives the same bytes for the same part. No picture comes from
any other model.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import struct
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "ml" / "bench"))

from gkod_bench.gkod import Gkod, find_node  # noqa: E402
from gkod_bench.paths import GKOD_BIN  # noqa: E402


def png_size(data: bytes) -> tuple[int, int]:
    return struct.unpack(">II", data[16:24])


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--parts", default="data/sets/v1/train/create.jsonl")
    p.add_argument("--out", default="results/pictures/train-plain-448")
    p.add_argument("--size", type=int, default=448)
    p.add_argument("--views", default="iso", help="comma-separated: iso, front, side, top")
    p.add_argument("--workers", type=int, default=6)
    p.add_argument("--limit", type=int)
    args = p.parse_args()

    parts = [json.loads(line) for line in (REPO / args.parts).read_text().splitlines() if line.strip()]
    if args.limit:
        parts = parts[: args.limit]
    views = [v.strip() for v in args.views.split(",") if v.strip()]
    out = REPO / args.out
    out.mkdir(parents=True, exist_ok=True)
    node = find_node()
    todo = [x for x in parts if not all((out / f"{x['id']}-{v}.png").exists() for v in views)]
    print(f"{len(parts)} parts, {len(todo)} to draw, views {views}", flush=True)

    def draw(job: tuple[str, str, str]) -> str | None:
        stl, png, view = job
        r = subprocess.run([node, str(GKOD_BIN), "render", stl, "-o", png, "--plain", "--size", str(args.size), "--view", view],
                           capture_output=True, text=True, timeout=120)
        return None if r.returncode == 0 and Path(png).exists() else (r.stderr or r.stdout)[-300:]

    failed: list[str] = []
    with Gkod(workers=args.workers) as gkod, tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(args.workers) as pool:
        for start in range(0, len(todo), 120):
            chunk = todo[start : start + 120]
            replies = gkod.compile_many([{"code": x["code"], "stl": Path(tmp) / f"{x['id']}.stl", "check": False} for x in chunk])
            jobs = []
            for x, r in zip(chunk, replies):
                if not r.get("ok"):
                    failed.append(f"{x['id']}: {r.get('error')}")
                    continue
                jobs += [(str(Path(tmp) / f"{x['id']}.stl"), str(out / f"{x['id']}-{v}.png"), v) for v in views]
            for (stl, png, _), err in zip(jobs, pool.map(draw, jobs)):
                if err:
                    failed.append(f"{Path(png).name}: {err}")
            for x in chunk:
                (Path(tmp) / f"{x['id']}.stl").unlink(missing_ok=True)
            print(f"{min(start + 120, len(todo))}/{len(todo)} drawn, {len(failed)} failed", flush=True)

    with (out / "manifest.jsonl").open("w") as f:
        for x in parts:
            for v in views:
                png = out / f"{x['id']}-{v}.png"
                if png.exists():
                    data = png.read_bytes()
                    w, h = png_size(data)
                    f.write(json.dumps({"id": x["id"], "family": x["family"], "view": v, "path": str(png.relative_to(REPO)), "sha256": hashlib.sha256(data).hexdigest(), "width": w, "height": h}) + "\n")
    for line in failed[:20]:
        print("failed:", line)
    print(f"done: {len(parts) * len(views) - len(failed)} pictures, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
