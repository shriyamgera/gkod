"""ML-1 from the command line.

  python -m tree train   --out data/ml/ml1                           fit on v1 train and v1-ext, check on practice
  python -m tree answers --model data/ml/ml1 --split practice --out data/ml/ml1-practice.jsonl
                                                                      answers for the benchmark's replay engine
  python -m tree hybrid  --ml data/ml/ml4-dev.jsonl --llm-records <scored row> --out ...
                                                                      the LLM and the classic model together (hybrid.py)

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
from tree.edits import EditModel, edit_text  # noqa: E402
from tree.hybrid import RULE, combine, read_answers, read_records  # noqa: E402
from tree.model import TreeModel, check_fit  # noqa: E402
from tree.parts import read_rows, sizes_of, structures  # noqa: E402

TRAIN = [
    (REPO / "data" / "sets" / "v1", "train/create.jsonl", REPO / "datagen" / "sets-v1.sha256"),
    (REPO / "data" / "sets" / "v1-ext", "train/create.jsonl", REPO / "datagen" / "sets-v1-ext.sha256"),
]
EDITS = (REPO / "data" / "sets" / "v1", "train/edit.jsonl", REPO / "datagen" / "sets-v1.sha256")
TRIES = 5
LIKE = 12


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
    edits = []
    if args.edits:
        files[f"{EDITS[0].name}/{EDITS[1]}"] = verify(*EDITS)
        edits = read_rows([EDITS[0] / EDITS[1]])
        if any(e.get("split") != "train" for e in edits):
            raise SystemExit("an edit row is not a train row")
        model.edits = EditModel().fit(edits)
    fit_s = time.perf_counter() - started
    print(f"trained on {len(rows)} parts and {len(edits)} edits, {len(structs)} structures, in {fit_s:.1f} s")
    practice = [i.row for i in load_split("practice")[0]]
    report = check_fit(model, practice)
    print("on the practice set: " + ", ".join(f"{k} {v:.1%}" if k != "rows" else f"{v} requests" for k, v in report.items()))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    joblib.dump(model, out / "model.joblib", compress=3)
    import scipy
    import sklearn

    meta = {
        "model": "ml4" if args.edits else "ml2" if args.fill == "nearest" else "ml1", "git": git_commit(), "train_files": files, "rows": len(rows), "edits": len(edits), "structures": len(structs),
        "params": {"top_k": args.top_k, "structure_c": args.structure_c, "tagger_c": args.tagger_c, "fill": args.fill},
        "versions": {"scikit-learn": sklearn.__version__, "scipy": scipy.__version__},
        "fit_seconds": round(fit_s, 1), "practice": report, "model_sha256": sha256_file(out / "model.joblib"),
    }
    (out / "meta.json").write_text(json.dumps(meta, indent=2) + "\n")
    print(f"wrote {out / 'model.joblib'}")
    return 0


def generator(command: str, jobs: list[dict]) -> dict[str, dict]:
    """The generator's answers for a batch of JSON lines (tree-code, edit-code or code-tree), by id."""
    if not jobs:
        return {}
    text = "".join(json.dumps(j, ensure_ascii=False) + "\n" for j in jobs)
    done = subprocess.run(["node", str(REPO / "datagen" / "bin" / "gkod-datagen.mjs"), command], input=text, capture_output=True, text=True, check=True)
    return {d["id"]: d for d in map(json.loads, done.stdout.splitlines())}


def edit_answers(model: TreeModel, items: list) -> dict[str, dict]:
    """The new code for each edit request, from only what its prompt shows: the part's code and the instruction. The
    part is found from its code among the training structures with the same sizes; the likeliest operations are tried in
    order until the generator can make one."""
    by_sizes: dict[tuple, list[dict]] = {}
    for s in model.structs.values():
        by_sizes.setdefault(tuple(sorted(s.names)), []).append(s.tree)
    shown = {i.id: (i.row["a"]["code"], i.row["instruction"]) for i in items}
    trees = generator("code-tree", [{"id": k, "code": code, "trees": by_sizes.get(tuple(sorted(sizes_of(code))), [])} for k, (code, _) in shown.items()])
    out: dict[str, dict] = {}
    jobs, started, scores = [], {}, {}
    for k, (code, instruction) in shown.items():
        tree = trees[k]["tree"]
        if tree is None:
            # a stranger: a change of named sizes is made in the code itself, anything else is left to another model
            t = time.perf_counter()
            op = model.edits.on_code(instruction, code)
            new = edit_text(code, op) if op else None
            score = next((s for s, _ in model.edits.rank(instruction, None, code)), None)
            took = time.perf_counter() - t
            if new is None:
                out[k] = {"ok": False, "reason": "the part on screen is not one this model knows, and this is not a change of its sizes", "seconds": took}
            else:
                out[k] = {"ok": True, "code": new if new.endswith("\n") else new + "\n", "attempt": 1, "op": op, "how": "sizes changed in the code", "score": score, "seconds": took}
            continue
        t = time.perf_counter()
        ops = model.edits.best(instruction, tree, code, TRIES)
        started[k] = time.perf_counter() - t
        scores[k] = [s for s, _ in model.edits.rank(instruction, tree, code)[:TRIES]]
        jobs += [{"id": f"{k}#{n}", "code": code, "trees": [tree], "op": op} for n, op in enumerate(ops)]
    made = generator("edit-code", jobs)
    for k in started:
        tried = [made[f"{k}#{n}"] for n in range(TRIES) if f"{k}#{n}" in made]
        n, first = next(((n, d) for n, d in enumerate(tried) if d["ok"]), (None, None))
        if first is None:
            out[k] = {"ok": False, "reason": tried[0]["reason"] if tried else "no operation fits", "seconds": started[k]}
        else:
            op = next(j["op"] for j in jobs if j["id"] == f"{k}#{n}")
            out[k] = {"ok": True, "code": first["code"], "attempt": n + 1, "op": op, "how": "the generator's edit", "score": scores[k][n], "seconds": started[k]}
    return out


def site_checks(lines: list[dict], workers: int = 6, gkod: Gkod | None = None) -> None:
    """Puts in each answer what the site itself would find: whether it compiles and passes the print checks. No
    reference part and no score is involved."""
    with_code = [x for x in lines if x["text"]]
    own = gkod is None
    gkod = gkod or Gkod(workers=workers)
    try:
        replies = gkod.compile_many([{"code": x["text"].removeprefix("```openscad\n").removesuffix("```\n")} for x in with_code])
    finally:
        if own:
            gkod.close()
    for x, r in zip(with_code, replies):
        x["meta"]["site"] = {"compiles": bool(r.get("ok")), "checks_pass": bool((r.get("checks") or {}).get("ok"))}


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

    # 1: the stated sizes and the guesses for the rest; then, where the generator's rules refuse that, the stated sizes on
    # the closest real parts of the structure, one after another; last, the template part as it is
    like = {i.id: model.structs[guesses[i.id].signature].like(guesses[i.id].stated, LIKE) for i in creates}
    tries = [lambda i: guesses[i.id].values]
    tries += [lambda i, n=n: like[i.id][n] if n < len(like[i.id]) else {} for n in range(LIKE)]
    tries += [lambda i: guesses[i.id].stated, lambda i: {}]
    made: dict[str, tuple[dict, int]] = {}
    started = time.perf_counter()
    left = creates
    for n, values in enumerate(tries, 1):
        out = generator("tree-code", [job(i, values(i)) for i in left])
        for i in left:
            if out[i.id]["ok"]:
                made[i.id] = (out[i.id], n)
        left = [i for i in left if i.id not in made]
    node_s = (time.perf_counter() - started) / max(1, len(creates))

    edited = edit_answers(model, [i for i in items if i.task == "edit"]) if getattr(model, "edits", None) else {}
    lines = [{"header": {"model": meta["model"], "git": meta["git"], "model_sha256": meta["model_sha256"], "params": meta["params"], "split": args.split}}]
    for item in items:
        key = turns_key(prompts[item.id])
        if item.task != "create" and item.id in edited:
            e = edited[item.id]
            if e["ok"]:
                lines.append({"key": key, "id": item.id, "text": f"```openscad\n{e['code']}```\n", "seconds": round(e["seconds"], 5), "meta": {"op": e["op"], "attempt": e["attempt"], "how": e["how"]}})
            else:
                lines.append({"key": key, "id": item.id, "text": "", "seconds": round(e["seconds"], 5), "error": e["reason"], "meta": {}})
            continue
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
    site_checks(lines[1:])
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in lines))
    tried = {"guessed": sum(1 for _, k in made.values() if k == 1), "on a similar part": sum(1 for _, k in made.values() if 2 <= k <= LIKE + 1), "stated sizes only": sum(1 for _, k in made.values() if k == LIKE + 2), "template": sum(1 for _, k in made.values() if k == LIKE + 3)}
    ms = 1000 * sum(seconds.values()) / max(1, len(seconds))
    print(f"{len(made)} of {len(creates)} creates answered (by attempt {tried}), {ms:.1f} ms a guess; {sum(e['ok'] for e in edited.values())} of {len(edited)} edits -> {out_path}")
    return 0


def hybrid(args: argparse.Namespace) -> int:
    if args.split == "dev" and not args.logged:
        raise SystemExit("A dev look is logged in ml/PICK_RULE.md (committed) before it is made. Pass --logged once it is.")
    check_open(args.split, args.final)
    items, _ = load_split(args.split, args.final)
    header, ml = read_answers(Path(args.ml))
    if header.get("split") != args.split:
        raise SystemExit(f"{args.ml} holds {header.get('split')} answers, not {args.split}")
    lines, why = combine(items, ml, read_records(Path(args.llm_records)))
    head = {"header": {"model": "hybrid", "rule": RULE,
                       "ml": {**header, "file": Path(args.ml).name}, "llm_records": str(args.llm_records), "git": git_commit(), "split": args.split, "used": why}}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in [head, *lines]))
    print(f"{len(lines)} answers -> {out}")
    for k, n in sorted(why.items(), key=lambda kv: -kv[1]):
        print(f"  {n:5}  {k}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="tree")
    sub = p.add_subparsers(dest="command", required=True)
    t = sub.add_parser("train")
    t.add_argument("--out", default="data/ml/ml1")
    t.add_argument("--edits", action="store_true", help="also learn edits from the v1 train edits (ML-3)")
    t.add_argument("--top-k", type=int, default=3)
    t.add_argument("--structure-c", type=float, default=20.0)
    t.add_argument("--tagger-c", type=float, default=2.0)
    t.add_argument("--fill", choices=["median", "nearest"], default="median", help="sizes the request leaves out: the structure's train median (ML-1) or the most similar train parts (ML-2)")
    a = sub.add_parser("answers")
    a.add_argument("--model", default="data/ml/ml1")
    a.add_argument("--split", default="practice", choices=["practice", "practice-edits", "dev", "test", "real"])
    a.add_argument("--out", required=True)
    a.add_argument("--logged", action="store_true", help="the dev look is in ml/PICK_RULE.md, committed")
    a.add_argument("--final", action="store_true")
    h = sub.add_parser("hybrid")
    h.add_argument("--ml", required=True, help="the classic model's answers file")
    h.add_argument("--llm-records", required=True, help="the folder of the LLM row's scored records")
    h.add_argument("--split", default="practice", choices=["practice", "practice-edits", "dev", "test", "real"])
    h.add_argument("--out", required=True)
    h.add_argument("--logged", action="store_true", help="the dev look is in ml/PICK_RULE.md, committed")
    h.add_argument("--final", action="store_true")
    args = p.parse_args(argv)
    return {"train": train, "answers": answers, "hybrid": hybrid}[args.command](args)
