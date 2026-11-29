"""Why a row's answers miss the right part, counted by kind, from the saved records. Nothing is scored again.

- first miss: each answer that is not right counts once, under the first check it missed in RIGHT_PART_GATES order
  (an answer that does not compile counts only there), so the buckets add up to the misses.
- only miss: answers that missed exactly one check. "Only shape" is the near miss: it compiled, passed the print
  checks, every stated size, the pieces and the holes, and its overlap with the reference was still under the
  threshold.
- only shape, against the guess ceiling (creates): whether the reference made again with every unstated size at its
  train median reaches the threshold. If it does not, the request does not pin the shape down and a median guesser
  would miss it too; if it does, the model's own guesses were worse than the median.
- compile errors by kind (the compiler's message with line numbers, names and numbers taken out), failed print checks,
  failed stated facts by name, overlap bands of the answers that compiled, and right parts by family.

Reading dev failures to find kinds of mistakes is allowed by ml/PICK_RULE.md; fixes made from them must be general.
The test split stays closed without --final.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

from gkod_bench import ceiling as ceiling_mod
from gkod_bench.data import check_open
from gkod_bench.paths import RESULTS
from gkod_bench.run import read_records, row_dir, write_json
from gkod_bench.score import RIGHT_PART_GATES, RIGHT_PART_IOU, right_part
from gkod_bench.summary import TIER_ORDER

IOU_BANDS = ((RIGHT_PART_IOU, f"{RIGHT_PART_IOU:g}+"), (0.95, "0.95-0.99"), (0.8, "0.8-0.95"), (0.5, "0.5-0.8"), (0.0, "under 0.5"))


def error_kind(scores: dict) -> str:
    """The kind of a compile failure: the message without its line number, quoted names and numbers."""
    error = (scores.get("compile") or {}).get("error")
    if not error:
        extract = scores.get("extract") or {}
        if extract.get("ok") is False:
            return f"no code ({extract.get('problem') or 'unknown'})"
        return "no message"
    text = re.sub(r"^Line \d+:\s*", "", error.strip().splitlines()[0])
    text = re.sub(r"\"[^\"]*\"|'[^']*'", "X", text)
    text = re.sub(r"\d+(\.\d+)?", "N", text)
    return text[:80]


def band(iou: float) -> str:
    return next(name for low, name in IOU_BANDS if iou >= low)


def _ordered(counter: Counter, order: tuple[str, ...] | None = None) -> dict:
    if order is not None:
        return {k: counter[k] for k in order if counter[k]}
    return dict(sorted(counter.items(), key=lambda kv: (-kv[1], kv[0])))


def _block(records: list[dict], ceiling: dict | None) -> dict:
    first, only, errors, checks, facts, bands = Counter(), Counter(), Counter(), Counter(), Counter(), Counter()
    shape = {"answers": 0, "guess_reaches": 0, "guess_misses": 0, "not_in_ceiling": 0}
    right = 0
    for r in records:
        s = r["scores"]
        verdict = right_part(s)
        if verdict["ok"]:
            right += 1
            continue
        failed = verdict["failed"]
        first[failed[0]] += 1
        if len(failed) == 1:
            only[failed[0]] += 1
        if not s.get("compiles"):
            errors[error_kind(s)] += 1
            continue
        for name, ok in (s.get("checks") or {}).items():
            if not ok:
                checks[name] += 1
        for f in s.get("facts") or []:
            if f.get("status") == "fail":
                facts[f["key"]] += 1
        bands[band(s.get("iou") or 0.0)] += 1
        if failed == ["shape"] and r["task"] == "create":
            shape["answers"] += 1
            entry = (ceiling or {}).get("prompts", {}).get(r["id"])
            if entry is None:
                shape["not_in_ceiling"] += 1
            elif (entry.get("iou") or 0.0) >= RIGHT_PART_IOU:
                shape["guess_reaches"] += 1
            else:
                shape["guess_misses"] += 1
    return {
        "prompts": len(records),
        "right": right,
        "missed": len(records) - right,
        "first_miss": _ordered(first, RIGHT_PART_GATES),
        "only_miss": _ordered(only, RIGHT_PART_GATES),
        "only_shape_creates": shape,
        "compile_errors": _ordered(errors),
        "checks_failed": _ordered(checks),
        "facts_failed": _ordered(facts),
        "iou_of_compiled_misses": {name: bands[name] for _, name in IOU_BANDS if bands[name]},
    }


def failure_table(row: str, split: str = "dev", *, final: bool = False, results: Path = RESULTS) -> dict:
    check_open(split, final)
    records = [r for r in read_records(results, row, split) if r.get("status") == "done"]
    if not records:
        raise FileNotFoundError(f"{row} has no scored answers on {split}.")
    run_file = row_dir(results, row, split) / "run.json"
    run = json.loads(run_file.read_text()) if run_file.exists() else {}
    ceiling = ceiling_mod.load(results, split, (run.get("data") or {}).get("files") or {})
    families: dict[str, Counter] = {}
    for r in records:
        if r["task"] == "create":
            c = families.setdefault(r["family"], Counter())
            c["prompts"] += 1
            c["right"] += right_part(r["scores"])["ok"]
    out = {
        "row": row,
        "split": split,
        "iou_threshold": RIGHT_PART_IOU,
        "ceiling": "used" if ceiling else "none saved for these files (run gkod_bench summarize)",
        "overall": _block(records, ceiling),
        "tiers": {t: _block([r for r in records if r["tier"] == t], ceiling) for t in TIER_ORDER if any(r["tier"] == t for r in records)},
        "create_families": {f: dict(families[f]) for f in sorted(families)},
    }
    write_json(results / "failures" / row / f"{split}.json", out)
    return out


def _counts(d: dict) -> str:
    return ", ".join(f"{k} {v}" for k, v in d.items()) or "none"


def table(result: dict) -> str:
    """A short text report."""
    o = result["overall"]
    lines = [f"{result['row']} on {result['split']}: {o['right']} of {o['prompts']} right, {o['missed']} missed"]
    for tier, b in result["tiers"].items():
        sh = b["only_shape_creates"]
        extra = ""
        if sh["answers"]:
            extra = f"; only shape {sh['answers']} (median guess misses too {sh['guess_misses']}, median guess reaches {sh['guess_reaches']}"
            extra += f", no ceiling {sh['not_in_ceiling']})" if sh["not_in_ceiling"] else ")"
        lines.append(f"  {tier:5} {b['right']}/{b['prompts']} right; first miss: {_counts(b['first_miss'])}{extra}")
    lines.append(f"  compile errors: {_counts(o['compile_errors'])}")
    lines.append(f"  print checks failed: {_counts(o['checks_failed'])}")
    lines.append(f"  stated facts failed: {_counts(o['facts_failed'])}")
    lines.append(f"  overlap of compiled misses: {_counts(o['iou_of_compiled_misses'])}")
    fams = result["create_families"]
    lines.append("  creates right by family: " + ", ".join(f"{f} {c.get('right', 0)}/{c['prompts']}" for f, c in fams.items()))
    return "\n".join(lines)
