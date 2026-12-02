"""ML-1 from the command line.

  python -m tree train   --out data/ml/ml1                           fit on v1 train and v1-ext, check on practice
  python -m tree answers --model data/ml/ml1 --split practice --out data/ml/ml1-practice.jsonl
                                                                      answers for the benchmark's replay engine

Training reads train files only (checked against their committed hashes). Answers for dev need --logged, which says the
look is already in ml/PICK_RULE.md; test and the real-world set open only with --final, as everywhere in the benchmark."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

import joblib

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "ml"))
sys.path.insert(0, str(REPO / "ml" / "bench"))

from gkod_bench.data import check_open, load_split, sha256_file, verify  # noqa: E402
from gkod_bench.engines.replay import turns_key  # noqa: E402
from gkod_bench.gkod import Gkod  # noqa: E402
from gkod_bench.prompts import build  # noqa: E402
from tree.model import TreeModel, check_fit  # noqa: E402
from tree.parts import read_rows, structures  # noqa: E402

TRAIN = [
    (REPO / "data" / "sets" / "v1", "train/create.jsonl", REPO / "datagen" / "sets-v1.sha256"),
    (REPO / "data" / "sets" / "v1-ext", "train/create.jsonl", REPO / "datagen" / "sets-v1-ext.sha256"),
]


def git_commit() -> dict:
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True, check=True).stdout.strip()
    dirty = bool(subprocess.run(["git", "status", "--porcelain", "ml/tree", "datagen/src"], cwd=REPO, capture_output=True, text=True).stdout.strip())
    return {"commit": head, "dirty": dirty}


def train(args: argparse.Namespace) -> int:
    files = {f"{folder.name}/{name}": verify(folder, name, hashes) for folder, name, hashes in TRAIN}
    rows = read_rows([folder / name for folder, name, _ in TRAIN])
    bad = [r["id"] for r in rows if r.get("split") != "train"]
    if bad:
        raise SystemExit(f"{len(bad)} rows are not train rows, e.g. {bad[0]}")
    started = time.perf_counter()
    structs = structures(rows)
    model = TreeModel(structs, top_k=args.top_k, structure_c=args.structure_c, tagger_c=args.tagger_c, fill=args.fill).fit(rows)
    fit_s = time.perf_counter() - started
    print(f"trained on {len(rows)} parts, {len(structs)} structures, in {fit_s:.1f} s")
    practice = [i.row for i in load_split("practice")[0]]
    report = check_fit(model, practice)
    print("on the practice set: " + ", ".join(f"{k} {v:.1%}" if k != "rows" else f"{v} requests" for k, v in report.items()))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    joblib.dump(model, out / "model.joblib", compress=3)
    import scipy
    import sklearn

    meta = {
        "model": "ml2" if args.fill == "nearest" else "ml1", "git": git_commit(), "train_files": files, "rows": len(rows), "structures": len(structs),
        "params": {"top_k": args.top_k, "structure_c": args.structure_c, "tagger_c": args.tagger_c, "fill": args.fill},
        "versions": {"scikit-learn": sklearn.__version__, "scipy": scipy.__version__},
        "fit_seconds": round(fit_s, 1), "practice": report, "model_sha256": sha256_file(out / "model.joblib"),
    }
    (out / "meta.json").write_text(json.dumps(meta, indent=2) + "\n")
    print(f"wrote {out / 'model.joblib'}")
    return 0


def tree_code(jobs: list[dict]) -> dict[str, dict]:
    """The generator's code for a batch of structure-and-values jobs, or the reason each could not be made."""
    if not jobs:
        return {}
    text = "".join(json.dumps(j, ensure_ascii=False) + "\n" for j in jobs)
    done = subprocess.run(["node", str(REPO / "datagen" / "bin" / "gkod-datagen.mjs"), "tree-code"], input=text, capture_output=True, text=True, check=True)
    return {d["id"]: d for d in map(json.loads, done.stdout.splitlines())}


def answers(args: argparse.Namespace) -> int:
    if args.split == "dev" and not args.logged:
        raise SystemExit("A dev look is logged in ml/PICK_RULE.md (committed) before it is made. Pass --logged once it is.")
    check_open(args.split, args.final)
    folder = Path(args.model)
    meta = json.loads((folder / "meta.json").read_text())
    if sha256_file(folder / "model.joblib") != meta["model_sha256"]:
        raise SystemExit("model.joblib is not the file its meta.json describes")
    # our own file, checked by the hash above; a joblib file runs code when it loads, so never load anyone else's
    model: TreeModel = joblib.load(folder / "model.joblib")
    items, _ = load_split(args.split, args.final)
    gkod = Gkod(workers=1)
    try:
        prompts = build(gkod, items)
    finally:
        gkod.close()

    guesses, seconds = {}, {}
    creates = [i for i in items if i.task == "create"]
    for item in creates:
        t = time.perf_counter()
        guesses[item.id] = model.guess(item.row["request"])
        seconds[item.id] = time.perf_counter() - t

    def job(item, values):
        s = model.structs[guesses[item.id].signature]
        return {"id": item.id, "tree": s.tree, "values": values, "title": s.title}

    # 1: the stated sizes and the train medians; 2: where the generator's rules refuse that, the stated sizes on a real
    # part of the structure; 3: that real part as it is
    tries = [
        lambda i: guesses[i.id].values,
        lambda i: guesses[i.id].stated,
        lambda i: {},
    ]
    made: dict[str, tuple[dict, int]] = {}
    started = time.perf_counter()
    left = creates
    for n, values in enumerate(tries, 1):
        out = tree_code([job(i, values(i)) for i in left])
        for i in left:
            if out[i.id]["ok"]:
                made[i.id] = (out[i.id], n)
        left = [i for i in left if i.id not in made]
    node_s = (time.perf_counter() - started) / max(1, len(creates))

    lines = [{"header": {"model": meta["model"], "git": meta["git"], "model_sha256": meta["model_sha256"], "params": meta["params"], "split": args.split}}]
    for item in items:
        key = turns_key(prompts[item.id])
        if item.task != "create":
            lines.append({"key": key, "id": item.id, "text": "", "seconds": 0.0, "error": "this model does not do edits yet", "meta": {}})
            continue
        g = guesses[item.id]
        info = {"signature": g.signature, "structure_p": round(g.structure_p, 4), "stated": g.stated}
        if item.id in made:
            out, n = made[item.id]
            lines.append({"key": key, "id": item.id, "text": f"```openscad\n{out['code']}```\n", "seconds": round(seconds[item.id] + node_s, 5), "meta": {**info, "attempt": n}})
        else:
            lines.append({"key": key, "id": item.id, "text": "", "seconds": round(seconds[item.id] + node_s, 5), "error": "the generator's rules refuse every version of this part", "meta": info})
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in lines))
    tried = {n: sum(1 for _, k in made.values() if k == n) for n in (1, 2, 3)}
    ms = 1000 * sum(seconds.values()) / max(1, len(seconds))
    print(f"{len(made)} of {len(creates)} creates answered (by attempt {tried}), {ms:.1f} ms a guess -> {out_path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="tree")
    sub = p.add_subparsers(dest="command", required=True)
    t = sub.add_parser("train")
    t.add_argument("--out", default="data/ml/ml1")
    t.add_argument("--top-k", type=int, default=3)
    t.add_argument("--structure-c", type=float, default=20.0)
    t.add_argument("--tagger-c", type=float, default=2.0)
    t.add_argument("--fill", choices=["median", "nearest"], default="median", help="sizes the request leaves out: the structure's train median (ML-1) or the most similar train parts (ML-2)")
    a = sub.add_parser("answers")
    a.add_argument("--model", default="data/ml/ml1")
    a.add_argument("--split", default="practice", choices=["practice", "dev", "test", "real"])
    a.add_argument("--out", required=True)
    a.add_argument("--logged", action="store_true", help="the dev look is in ml/PICK_RULE.md, committed")
    a.add_argument("--final", action="store_true")
    args = p.parse_args(argv)
    return train(args) if args.command == "train" else answers(args)
