"""gkod-bench run | summarize | rescore | compare | failures | fewshot | curve | subset | same-answers | realset"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from gkod_bench.data import FROZEN, SplitClosed, check_open, fewshot
from gkod_bench.paths import LOCAL_MODEL, RESULTS, SETS

ENGINES = ("local", "gemini", "claude-code", "replay", "vlm")


def default_row(args: argparse.Namespace) -> str:
    if args.engine == "replay":
        return f"replay-{Path(args.answers).stem}" if getattr(args, "answers", None) else "replay"
    if args.engine == "claude-code":
        return "claude-code-tools" + (f"-{args.model}" if args.model else "")
    if args.engine == "gemini":
        name = f"gemini-{args.model or 'gemini-3.1-flash-lite'}-{args.shots}shot".replace("gemini-gemini", "gemini")
        if getattr(args, "subset", None):
            name += f"-{args.subset}"
        if getattr(args, "temperature", None) is not None:
            name += f"-t{args.temperature:g}"
        if getattr(args, "picture", None):
            name += f"-pic-{picture_of(args).name}"
        return name
    if args.engine == "vlm":
        name = f"vlm-{Path(args.model).name}" + (f"-{Path(args.adapter).name}" if getattr(args, "adapter", None) else "") + f"-{args.shots}shot"
        if getattr(args, "subset", None):
            name += f"-{args.subset}"
        if getattr(args, "picture", None):
            name += f"-pic-{picture_of(args).name}"
        return name
    name = Path(args.model).name if args.model else LOCAL_MODEL.name
    trained = "-" + Path(args.adapter).name if args.adapter else ""
    subset = f"-{args.subset}" if getattr(args, "subset", None) else ""
    batch = f"-b{args.batch}" if getattr(args, "batch", 1) > 1 else ""
    rag = f"-rag{args.rag}" if getattr(args, "rag", 0) else ""
    steps = f"-steps-{args.steps}" if getattr(args, "steps", None) else ""
    return f"local-{name}{trained}-{args.shots}shot{steps}{rag}{subset}{batch}"


def make_engine(args: argparse.Namespace):
    if args.engine == "local":
        from gkod_bench.engines.local import LocalEngine

        temperature = 0.0 if args.temperature is None else args.temperature
        seed = 0 if args.seed is None else args.seed
        # batched sampling only for practice requests: their answers are training material, saved as made
        sampling_batch_ok = getattr(args, "split", None) == "practice"
        engine = LocalEngine(Path(args.model) if args.model else LOCAL_MODEL, adapter=args.adapter, max_tokens=args.max_tokens, temperature=temperature, seed=seed, batch_size=args.batch, sampling_batch_ok=sampling_batch_ok)
        if getattr(args, "steps", None):
            from gkod_bench.engines.steps import StepsEngine

            return StepsEngine(engine, args.steps)
        return engine
    if args.engine == "vlm":
        from gkod_bench.engines.vlm import VisionEngine

        if not args.model:
            raise SystemExit("--engine vlm needs --model (a vision model folder, e.g. ml/models/qwen3-vl-4b-instruct-8bit).")
        return VisionEngine(Path(args.model), max_tokens=args.max_tokens, adapter=Path(args.adapter) if args.adapter else None)
    if args.engine == "replay":
        from gkod_bench.engines.replay import ReplayEngine

        if not args.answers:
            raise SystemExit("--engine replay needs --answers (the file of saved answers).")
        return ReplayEngine(args.answers)
    if args.engine == "gemini":
        from gkod_bench.engines.gemini import DEFAULT_MODEL, GeminiEngine

        return GeminiEngine(args.model or DEFAULT_MODEL, rpm=args.rpm, retries=args.retries, temperature=args.temperature, seed=args.seed)
    from gkod_bench.engines.claude_code import ClaudeCodeEngine

    return ClaudeCodeEngine(model=args.model, effort=args.effort)


def picture_of(args: argparse.Namespace):
    """The picture source the run options ask for, or None."""
    if not getattr(args, "picture", None):
        return None
    from gkod_bench.pictures import PictureSource, parse_views

    return PictureSource(args.picture, views=parse_views(args.picture_views), size=args.picture_size, words=not getattr(args, 'picture_only', False))


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="gkod-bench", description="Run engines on the frozen sets and score every answer by code.")
    sub = p.add_subparsers(dest="command", required=True)

    def split_args(q: argparse.ArgumentParser) -> None:
        q.add_argument("--split", default="dev", choices=["dev", "test", "real", "practice", "practice-edits"])
        q.add_argument("--final", action="store_true", help="the final run only: opens the test split and the real-world set")
        q.add_argument("--results", type=Path, default=RESULTS)
        q.add_argument("--sets", type=Path, default=SETS)

    r = sub.add_parser("run", help="run a row on a split, resuming where it stopped")
    r.add_argument("--engine", required=True, choices=ENGINES)
    r.add_argument("--row", help="the row's name (default from the engine, model and shots)")
    split_args(r)
    r.add_argument("--shots", type=int, default=0, choices=[0, 3], help="0, or the 3 fixed train examples")
    r.add_argument("--rag", type=int, default=0, help="with --shots 3: each create gets the K train parts the GKod API's search finds as its examples")
    r.add_argument("--rag-api", default=None, help="the GKod API for --rag (default http://127.0.0.1:8000)")
    r.add_argument("--limit", type=int, help="run at most this many prompts now (the rest on a later run)")
    r.add_argument("--tiers", help="only these tiers, e.g. t1,t3 (a row keeps the tiers it began with)")
    r.add_argument("--model", help="local: model folder; gemini: model id; claude-code: model name")
    r.add_argument("--adapter", help="local or vlm: a trained LoRA adapter folder")
    r.add_argument("--steps", choices=["sketch", "body"], help="local: answer every create step by step (sketch: the flat outline, then the whole part; body: the outline, the main body, then the whole part)")
    r.add_argument("--answers", type=Path, help="replay: a JSON lines file of saved answers (ml/tree and the hybrids write them)")
    r.add_argument("--max-tokens", type=int, default=1024)
    r.add_argument("--temperature", type=float, help="local: 0 (greedy) unless given; gemini: sent only when given (the site sends none)")
    r.add_argument("--seed", type=int, help="local: 0 unless given; gemini: sent only when given")
    r.add_argument("--rpm", type=float, default=10.0, help="gemini: requests per minute")
    r.add_argument("--retries", type=int, default=4, help="gemini: times to send a request again that got no answer")
    r.add_argument("--effort", help="claude-code: effort level")
    r.add_argument("--workers", type=int, default=4, help="compiles at the same time while scoring")
    r.add_argument("--no-slider-ends", action="store_true", help="skip compiling at both ends of every slider")
    r.add_argument("--subset", help="only the prompts of a fixed subset (ml/bench/subsets/<name>.json), e.g. dev-curve, or hidden-families with --split practice")
    r.add_argument("--batch", type=int, default=1, help="local: answer this many prompts at once (greedy only; may differ from one at a time, so rows for picking keep 1)")
    r.add_argument("--picture", choices=["reference"], help="gemini or vlm: send every create with pictures; reference: the reference part drawn plain (the best case)")
    r.add_argument("--picture-views", default="iso", help="views to send with --picture, in order, e.g. iso or iso,side")
    r.add_argument("--picture-size", type=int, default=1024, help="picture width in pixels with --picture (at most 1024, the site's limit)")
    r.add_argument("--picture-only", action="store_true", help="with --picture: send the picture alone, with the site's words for a picture and no request")

    s = sub.add_parser("summarize", help="write the summary again from the saved records")
    s.add_argument("--row", required=True)
    split_args(s)

    rs = sub.add_parser("rescore", help="score the saved answers again with the current scorer")
    rs.add_argument("--row", required=True)
    split_args(rs)
    rs.add_argument("--workers", type=int, default=4)

    c = sub.add_parser("compare", help="two rows on the same prompts")
    c.add_argument("a")
    c.add_argument("b")
    split_args(c)

    fl = sub.add_parser("failures", help="why a row's answers miss the right part, counted by kind")
    fl.add_argument("row")
    split_args(fl)

    rl = sub.add_parser("realset", help="make the real-world test set from Thingiverse parts (once; prints counts only)")
    rl.add_argument("--dry-run", action="store_true", help="read and filter, print the counts, compile nothing, write nothing")
    rl.add_argument("--workers", type=int, default=3)

    f = sub.add_parser("fewshot", help="show the fixed few-shot examples")
    f.add_argument("--sets", type=Path, default=SETS)

    cv = sub.add_parser("curve", help="score every checkpoint of a training run on a dev subset: the learning curve")
    cv.add_argument("--run", required=True, type=Path, help="the training run's folder (train.py --out)")
    cv.add_argument("--subset", default="dev-curve")
    cv.add_argument("--model", type=Path, help="the base model folder (default: the one the run's run.json names)")
    cv.add_argument("--max-tokens", type=int, default=1024)
    cv.add_argument("--batch", type=int, default=1, help="answer this many prompts at once (off by default; answers may differ from one at a time)")
    cv.add_argument("--base-row", help="the row that stands for step 0 if it has the same settings (default: the untrained zero-shot row)")
    cv.add_argument("--no-base", action="store_true", help="leave out step 0, the untrained model")
    cv.add_argument("--max-checkpoints", type=int, help="score at most this many points now (the rest on a later run)")
    cv.add_argument("--even-if-running", action="store_true", help="score although run.json says training is still running (only if the trainer was killed)")
    cv.add_argument("--plot-only", action="store_true", help="score nothing: write curve.json and the plot from what is scored")
    cv.add_argument("--workers", type=int, default=4)
    cv.add_argument("--no-slider-ends", action="store_true")
    cv.add_argument("--results", type=Path, default=RESULTS)
    cv.add_argument("--sets", type=Path, default=SETS)

    sb = sub.add_parser("subset", help="check a fixed subset against its rule and show its spread")
    sb.add_argument("name", nargs="?", default="dev-curve", help="dev-curve, picture-test, hidden-families, run10-readings or run10-pick")
    sb.add_argument("--write", action="store_true", help="pick it again by its rule and write the file")
    sb.add_argument("--sets", type=Path, default=SETS)

    sa = sub.add_parser("same-answers", help="how many prompts two rows answered with the very same text")
    sa.add_argument("a")
    sa.add_argument("b")
    sa.add_argument("--results", type=Path, default=RESULTS)
    return p


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if hasattr(args, "split"):
            # before anything else: no engine is started and no file is read for a closed split
            check_open(args.split, args.final)
        if args.command == "run":
            from gkod_bench.run import run_row
            from gkod_bench.subsets import load as load_subset

            if args.batch > 1 and args.engine != "local":
                raise SystemExit("--batch is for the local engine only.")
            if getattr(args, "picture_only", False) and not args.picture:
                raise SystemExit("--picture-only goes with --picture.")
            if args.adapter and args.engine not in ("local", "vlm"):
                raise SystemExit("--adapter is for the local and vlm engines.")
            if args.steps and (args.engine != "local" or args.batch > 1 or args.shots or args.rag):
                raise SystemExit("--steps is for the local engine, zero-shot, one prompt at a time.")
            subset = load_subset(args.subset) if args.subset else None
            if subset and args.split != subset.split:
                raise SystemExit(f"{subset.name} is a subset of the {subset.split} split, not {args.split}.")
            tiers = tuple(t.strip() for t in args.tiers.split(",")) if args.tiers else None
            engine = make_engine(args)
            try:
                summary = run_row(
                    engine,
                    args.row or default_row(args),
                    args.split,
                    final=args.final,
                    shots=args.shots,
                    limit=args.limit,
                    tiers=tiers,
                    results=args.results,
                    sets_dir=args.sets,
                    workers=args.workers,
                    slider_ends=not args.no_slider_ends,
                    subset=subset,
                    picture=picture_of(args),
                    rag=args.rag,
                    rag_api=args.rag_api,
                )
            finally:
                engine.close()
            print(headline(summary))
        elif args.command == "summarize":
            from gkod_bench.run import summarize_row

            print(headline(summarize_row(args.row, args.split, final=args.final, results=args.results, sets_dir=args.sets)))
        elif args.command == "rescore":
            from gkod_bench.run import rescore_row

            print(headline(rescore_row(args.row, args.split, final=args.final, results=args.results, sets_dir=args.sets, workers=args.workers)))
        elif args.command == "compare":
            from gkod_bench.compare import compare_rows, table

            print(table(compare_rows(args.a, args.b, args.split, final=args.final, results=args.results)))
        elif args.command == "failures":
            from gkod_bench.failures import failure_table
            from gkod_bench.failures import table as failure_text

            print(failure_text(failure_table(args.row, args.split, final=args.final, results=args.results)))
        elif args.command == "realset":
            from gkod_bench import realset

            rows, note = realset.read_allowed(realset.hub_fetcher())
            if args.dry_run:
                print(json.dumps({"fetch": note, **realset.explore(rows)}, indent=1))
                return 0
            from gkod_bench.gkod import Gkod

            with Gkod(workers=args.workers) as gkod:
                result = realset.build(rows, lambda codes: gkod.compile_many([{"code": c} for c in codes]), note)
            digests = realset.write(result)
            print(json.dumps(result["report"], indent=1))
            print("\n".join(f"{d}  {n}" for n, d in digests.items()))
        elif args.command == "fewshot":
            for task in ("create", "edit"):
                _, record = fewshot(task, sets_dir=args.sets)
                print(json.dumps({task: record}))
        elif args.command == "curve":
            from gkod_bench.curve import headline as curve_headline
            from gkod_bench.curve import run_curve

            print(
                curve_headline(
                    run_curve(
                        args.run,
                        args.subset,
                        model=args.model,
                        max_tokens=args.max_tokens,
                        batch=args.batch,
                        include_base=not args.no_base,
                        base_row_name=args.base_row,
                        results=args.results,
                        sets_dir=args.sets,
                        workers=args.workers,
                        slider_ends=not args.no_slider_ends,
                        max_checkpoints=args.max_checkpoints,
                        even_if_running=args.even_if_running,
                        plot_only=args.plot_only,
                    )
                )
            )
        elif args.command == "subset":
            return subset_command(args)
        elif args.command == "same-answers":
            from gkod_bench.curve import same_answers

            print(json.dumps(same_answers(args.a, args.b, results=args.results), indent=1))
    except SplitClosed:
        print(FROZEN, file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("Stopped. Every finished prompt is saved; run the same command again to go on.", file=sys.stderr)
        return 130
    return 0


def subset_command(args: argparse.Namespace) -> int:
    """Prints the subset's spread and whether its file is what its rule picks from the dev files now."""
    from gkod_bench import subsets

    if args.name not in subsets.RULES:
        raise SystemExit(f"There is no rule for a subset called {args.name}.")
    # the practice-request subsets read their own hash-checked files; the dev ones read --sets
    fresh = subsets.RULES[args.name]() if args.name in subsets.PRACTICE_RULES else subsets.RULES[args.name](sets_dir=args.sets)
    if args.write:
        print(f"wrote {subsets.write(fresh)}")
    try:
        saved = subsets.load(args.name)
    except FileNotFoundError:
        print(f"{args.name}: no file yet; --write makes it")
        return 1
    same = list(saved.ids) == fresh["ids"] and saved.files == fresh["files"]
    print(json.dumps(fresh["spread"], indent=1))
    print(f"{args.name}: {len(saved.ids)} prompts; the file {'matches' if same else 'does NOT match'} its rule on the current files")
    return 0 if same else 1


def headline(summary: dict) -> str:
    o = summary.get("overall")
    head = f"{summary['row']} on {summary['split']}: {summary['done']} of {summary['prompts']} prompts scored"
    if not o:
        return head
    def pct(r: dict) -> str:
        if r["rate"] is None:
            return "n/a"
        return f"{r['rate']:.1%} [{r['ci95'][0]:.1%}, {r['ci95'][1]:.1%}]"
    def ceiling(g: dict) -> str:
        c = g.get("guess_ceiling")
        return f", guess ceiling {pct(c)} of creates" if c and "rate" in c else ""

    lines = [
        head,
        f"  right part    {pct(o['right_part'])}{ceiling(o)}",
        *([f"  good part     {pct(o['good_part'])} (overlap {o['good_part']['iou_threshold']:g} for creates; reported, never picks)"] if "good_part" in o else []),
        *([f"  printable     {pct(o['printable_part'])} (compiles, print checks, a named size; reported, never picks)"] if "printable_part" in o else []),
        f"  compiles      {pct(o['compiles'])}",
        f"  print checks  {pct(o['checks_pass'])}",
        f"  stated sizes  {pct(o['stated_sizes_match'])} match ({o['stated_sizes_match']['prompts_with_nothing_measured']} with nothing measured)",
        f"  iou           {o['iou']['mean']:.3f} mean",
    ]
    for tier, g in summary["tiers"].items():
        extra = f", sizes kept {pct(g['edit_sizes_ok'])}" if "edit_sizes_ok" in g else ""
        lines.append(f"  {tier:5} right part {pct(g['right_part'])}{ceiling(g)}, compiles {pct(g['compiles'])}, stated sizes match {pct(g['stated_sizes_match'])}{extra}")
    return "\n".join(lines)


if __name__ == "__main__":
    sys.exit(main())
