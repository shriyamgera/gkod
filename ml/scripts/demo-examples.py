"""The site's "made by our own model" examples: real saved answers of the fine-tuned model on dev requests, picked by a
fixed rule (never by hand), written to app/src/examples/model-examples.json.

The rule, over the create prompts of one full-dev row:
1. For every dev family with at least one right part, the first right part in the order of sha256(id + "demo-1").
2. For every family the model never trained on (tier 3), the first answer in the same order that compiles, passes the
   print checks and has a named size. These are not exact, and the site says so.

Usage: ml/.venv/bin/python ml/scripts/demo-examples.py [--row full-dev-run1-insurance-s0000699]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "ml" / "bench"))

from gkod_bench.data import load_split  # noqa: E402

SALT = "demo-1"
OUT = REPO / "app" / "src" / "examples" / "model-examples.json"
SIZE_LINE = re.compile(r"^[A-Za-z_]\w*\s*=\s*-?[\d.]+\s*;\s*//\s*\[[^\]]+\]", re.M)
UNSUPPORTED = re.compile(r"\b(minkowski|text)\s*\(")


def order(item_id: str) -> str:
    return hashlib.sha256((item_id + SALT).encode()).hexdigest()


def printable(rec: dict) -> bool:
    s = rec["scores"]
    return bool(s.get("compiles") and s.get("checks_pass") and SIZE_LINE.search(rec.get("code") or ""))


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--row", default="full-dev-run1-insurance-s0000699")
    args = p.parse_args()
    row_dir = REPO / "results" / "raw" / args.row / "dev"
    run = json.loads((REPO / "results" / args.row / "dev" / "run.json").read_text())
    items, files = load_split("dev")
    requests = {i.id: i.row["request"] for i in items if i.task == "create"}
    recs = [json.loads(f.read_text()) for f in sorted(row_dir.glob("*.json"))]
    recs = [r for r in recs if r["task"] == "create" and r.get("status") == "done" and r["id"] in requests]
    recs.sort(key=lambda r: order(r["id"]))
    picked = []
    for family in sorted({r["family"] for r in recs}):
        mine = [r for r in recs if r["family"] == family and not UNSUPPORTED.search(r.get("code") or "")]
        right = [r for r in mine if r["scores"].get("right_part") is True]
        if right:
            picked.append((right[0], "right"))
        elif all(r["tier"] == "t3" for r in mine):
            near = [r for r in mine if printable(r)]
            if near:
                picked.append((near[0], "new family"))
    # the exactly right ones first, then the families it never trained on
    picked.sort(key=lambda pair: pair[1] != "right")
    out = []
    for rec, why in picked:
        code = rec["code"].rstrip() + "\n"
        title = code.split("\n", 1)[0].removeprefix("// ").strip() or rec["family"]
        out.append({
            "id": f"gkod-{rec['id']}",
            "name": title,
            "request": requests[rec["id"]],
            "source": code,
            "family": rec["family"],
            "tier": rec["tier"],
            "right_part": rec["scores"].get("right_part") is True,
            "iou": round(float(rec["scores"].get("iou") or 0), 3),
            "why": why,
        })
    engine = run.get("engine") or {}
    doc = {
        "about": "Saved answers of the GKod model (Qwen2.5-Coder-1.5B-Instruct with our LoRA, run 1, step 699) on dev requests, "
                 "picked by ml/scripts/demo-examples.py: per family the first right part in a fixed order, and for each family "
                 "it never trained on the first printable answer.",
        "row": args.row,
        "adapter_sha256": engine.get("adapter_sha256"),
        "dev_files": files,
        "salt": SALT,
        "examples": out,
    }
    OUT.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
    print(f"{len(out)} examples ({sum(e['right_part'] for e in out)} exactly right) -> {OUT.relative_to(REPO)}")
    for e in out:
        print(f"  {e['family']:15} {e['tier']}  {'right' if e['right_part'] else 'iou ' + str(e['iou'])}  {e['request'][:80]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
