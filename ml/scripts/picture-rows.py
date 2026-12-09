"""Training rows for run 10 (our model reads pictures), in mlx-vlm's format: {"images": [path], "messages": [...]}.

    ml/.venv/bin/python ml/scripts/picture-rows.py --out data/train-rows/run10-pictures

- One row for each training part (data/sets/v1/train/create.jsonl) with its picture
  (ml/scripts/train-pictures.py: the part drawn by the site's renderer, plain). Half the rows (by a fixed hash of the
  part's id) send the request words with the picture, half send the picture alone. Both use the site's own words for
  a create with a picture (app/src/engine/prompts.ts, read through `gkod batch`), and the answer is the part's
  generator code, written as every training row writes it.
- Run 1's 1,169 edit rows, as they are (words only), so the picture model keeps run 1's edits.
- 100 parts (by the same hash) are held out as the validation rows.

Every answer is generator code: no row was written by a language model. Only the train split is read.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "ml" / "bench"))

from gkod_bench.gkod import Gkod  # noqa: E402

SALT = "run10-pictures"


def bucket(part_id: str) -> int:
    return int(hashlib.sha256(f"{SALT}:{part_id}".encode()).hexdigest()[:8], 16)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--parts", default="data/sets/v1/train/create.jsonl")
    p.add_argument("--pictures", default="results/pictures/train-plain-448")
    p.add_argument("--edits", default="data/train-rows/run1-insurance/train.jsonl")
    p.add_argument("--out", default="data/train-rows/run10-pictures")
    p.add_argument("--valid", type=int, default=100)
    p.add_argument("--picture-limit", type=int, help="keep this many picture rows (half with words, half picture only), by the same hash")
    p.add_argument("--edit-limit", type=int, help="keep this many of run 1's edit rows, by a fixed shuffle")
    args = p.parse_args()

    parts_file = REPO / args.parts
    if "/train/" not in str(parts_file):
        raise SystemExit("Picture rows are made from the train split only.")
    parts = [json.loads(line) for line in parts_file.read_text().splitlines() if line.strip()]
    pics = {}
    for line in (REPO / args.pictures / "manifest.jsonl").read_text().splitlines():
        m = json.loads(line)
        if m["view"] == "iso":
            pics[m["id"]] = m
    missing = [x["id"] for x in parts if x["id"] not in pics]
    if missing:
        raise SystemExit(f"{len(missing)} parts have no picture, e.g. {missing[:3]}")

    order = sorted(parts, key=lambda x: bucket(x["id"]))
    valid_ids = {x["id"] for x in order[: args.valid]}
    with Gkod(workers=4) as gkod:
        jobs = []
        for x in parts:
            words = bucket(x["id"]) % 2 == 0
            jobs.append({"op": "prompt", "request": {"kind": "create", "prompt": x["request"] if words else "", "image": True}, "answer": x["code"]})
        replies = gkod.run(jobs)
    systems = {r["system"] for r in replies}
    if len(systems) != 1:
        raise SystemExit("the site gave more than one system prompt")

    picture_rows, valid_rows = [], []
    for x, r in zip(parts, replies):
        pic = REPO / pics[x["id"]]["path"]
        if sha256(pic) != pics[x["id"]]["sha256"]:
            raise SystemExit(f"{pic} changed since it was drawn")
        row = {
            "images": [str(pic)],
            "messages": [{"role": "system", "content": r["system"]}, {"role": "user", "content": r["user"]}, {"role": "assistant", "content": r["answer"]}],
        }
        (valid_rows if x["id"] in valid_ids else picture_rows).append(row)

    run1 = [json.loads(line) for line in (REPO / args.edits).read_text().splitlines() if line.strip()]
    edit_rows = [{"messages": r["messages"]} for r in run1 if not r["messages"][1]["content"].startswith("Make this part:")]
    if any(r["messages"][0]["content"] != next(iter(systems)) for r in edit_rows):
        raise SystemExit("run 1's edit rows have another system prompt")

    if args.picture_limit:
        # the same hash order as the split above; as many with words as without
        ranked = sorted(zip([x["id"] for x in parts if x["id"] not in valid_ids], picture_rows), key=lambda z: bucket(z[0]))
        with_words = [r for _, r in ranked if r["messages"][1]["content"].startswith("Make this part:")][: args.picture_limit // 2]
        alone = [r for _, r in ranked if not r["messages"][1]["content"].startswith("Make this part:")][: args.picture_limit - len(with_words)]
        picture_rows = with_words + alone
    if args.edit_limit:
        random.Random(SALT + ":edits").shuffle(edit_rows)
        edit_rows = edit_rows[: args.edit_limit]
    train = picture_rows + edit_rows
    random.Random(SALT).shuffle(train)
    out = REPO / args.out
    out.mkdir(parents=True, exist_ok=True)
    (out / "train.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in train))
    (out / "valid.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in valid_rows))
    words = sum(1 for r in picture_rows if r["messages"][1]["content"].startswith("Make this part:"))
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True).stdout.strip()
    meta = {
        "builder_commit": commit,
        "parts_file": args.parts,
        "parts_sha256": sha256(parts_file),
        "pictures_manifest_sha256": sha256(REPO / args.pictures / "manifest.jsonl"),
        "edits_file": args.edits,
        "edits_sha256": sha256(REPO / args.edits),
        "system_sha256": hashlib.sha256(next(iter(systems)).encode()).hexdigest(),
        "picture_limit": args.picture_limit,
        "edit_limit": args.edit_limit,
        "train_rows": len(train),
        "picture_rows": len(picture_rows),
        "picture_with_words": words,
        "picture_only": len(picture_rows) - words,
        "edit_rows": len(edit_rows),
        "valid_rows": len(valid_rows),
        "train_sha256": sha256(out / "train.jsonl"),
        "valid_sha256": sha256(out / "valid.jsonl"),
    }
    (out / "meta.json").write_text(json.dumps(meta, indent=2) + "\n")
    print(json.dumps(meta, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
