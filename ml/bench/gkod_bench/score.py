"""Scores one answer, all by code: compiles, passes the print checks, stated sizes match (each stated fact checked on
the mesh where a measurer exists), shape overlap with the reference part, the size block for edits, whether the part
still compiles at both ends of every slider, and the headline: right part, which needs all of them at once (see
`right_part`).

"Stated sizes match" was called "meets the request" before 28 Nov. It is loose: a solid block of the right size passes
for a tray. Records keep the old keys (meets_request, meets_request_strict) as copies, so older readers still work.

What counts as measured:
- A fact with an axis (the part's real overall size along x, y, z, or x and y for a diameter) is checked on the
  answer's bounding box, within 0.5 mm, whichever way the answer lies: the prompt's overall sizes are matched to the
  box's three sides in the one order that fits the most of them, since no prompt says which side is x. The axes the
  reference part is drawn with (a hook or clip lies on its side) are kept as a second, stricter result.
- Stated hole counts (keys ending in hole_count, and slot_count with them when needed) are checked with the mesh's
  genus: the number of through holes. When it takes more than one count to make the total (the holes in each arm, or
  holes and slots), the genus measures only their sum, so one added fact, holes_total, is measured and the counts
  themselves are unmeasured. They are measured only when the reference part is one closed body whose genus
  is exactly the stated total, so the genus is known to count those holes and nothing else; otherwise they are
  marked unmeasured, with the reason. The answer's holes are the genus of all its closed surfaces added up, so a
  second piece or a hidden hollow cannot hide missing holes; an answer that is not closed fails them, since a part
  must be closed to print and the reference showed the holes can be counted.
- For a create, every other stated size in mm (a hole diameter, a slot width, a floor or a lip, a spacing) that is a
  named size of the reference part is read from the answer's code: the answer's named sizes, as the compiler lists them
  for the site's sliders. The answer passes when its named size of that name has the stated value (within
  CODE_TOLERANCE_MM), or, when it has no size of that name, when another of its named sizes has that value (for a
  diameter, a radius size with half of it). This reads the code, not the mesh: a size that is hard-coded, or named and
  then not used as named, is not seen. It is there because the overlap cannot see such sizes: a 3.5 mm hole drawn 2.8
  mm, or a 1.8 mm floor drawn 1.4 mm, still overlaps the reference by 0.99 or more. Edits leave it to the size block.
- Every other fact (flags such as countersunk or rounded corners, sizes of an edit) is unmeasured until a measurer
  exists.
"""

from __future__ import annotations

import itertools
import math
import re
import tempfile
import time
from pathlib import Path
from typing import Any

from gkod_bench.extract import extract_code
from gkod_bench.gkod import TIMEOUT_MESSAGE, Gkod
from gkod_bench.mesh import JOIN_MM, MeshInfo, measure
from gkod_bench.stl import read_stl
from gkod_bench.voxel import best_turn_iou

SIZE_TOLERANCE_MM = 0.5
# The shape overlap compares the two parts with $fn set to this (with -D, which overrides the file's own top-level
# $fn), so circles are drawn as finely in both and an answer is not marked down for a coarser circle setting: on a
# 1.6 mm wall, $fn = 32 alone took a right cup down to 0.93. 48 is the generator's own value, so every reference keeps
# the very mesh it was labelled with. A $fn given inside one call (cylinder(..., $fn = 6) for a hexagon) is kept.
OVERLAP_FN = 48
# The shape overlap (best turn) a right part needs. Picked against the picture review of the two baseline rows (27
# Nov), which is thin evidence: 10 of its 11 right answers overlap exactly 1 (four are code B word for word), so the
# cut rests on one right create at 0.9904 and one wrong answer at 0.9847 (the right holes in the wrong leg of an L),
# the highest wrong one that only the overlap fails. Two near misses still pass: square or chamfered corners where
# rounded ones were asked (0.9968 and 0.9911), which no overlap at this voxel size can see. Built variants of known
# label were checked as well (dev references moved, turned, with a coarser $fn, or with one stated size off by 20%).
# The counts are in ml/README.md and tests/fixtures/right_part_review.json.
RIGHT_PART_IOU = 0.99
# "Good part", a reported score beside right part that never picks anything: a create that does what was asked
# without needing the sizes the request leaves out. Every right-part check, with the shape overlap lowered to this.
# For an edit it is right part (the size block already checks what was asked). 0.9 is a round number first used on
# the owner's dashboard on 29 Nov, after run 1's dev-curve looks; it was not tuned on any result, and because it was
# set after those looks it only describes, it never picks (ml/PICK_RULE.md). On the 27 Nov picture review it passes
# every right answer and near miss and 5 of the 142 wrong ones: small features it cannot see (a missing rim or raised
# edge, holes in the wrong leg of an L, a cross slot shrunk to a nick).
GOOD_PART_IOU = 0.9
# the checks a right part must pass, in the order summaries list the failures
RIGHT_PART_GATES = ("compiles", "checks", "facts", "shape", "pieces", "holes", "sizes")
# edit values are written with a few decimals; scaled sizes are exact to 1e-6 in code B
VALUE_TOLERANCE = 1e-3
# a stated size read from the answer's named sizes: requests state sizes to 0.1 mm at most, and the value is in the
# request's words, so the code should have that very number; this allows for rounding only
CODE_TOLERANCE_MM = 0.05
# names of a diameter, and of a radius that can stand for one at half its value
DIAMETER_NAME = re.compile(r"(^|_)(d|dia|diameter)$")
RADIUS_NAME = re.compile(r"(^|_)(r|rad|radius)$")
MAX_SLIDERS = 30
REFERENCE_TRIES = 3
AXES = {"x": (0,), "y": (1,), "z": (2,), "xy": (0, 1)}
# the answer's axes for the request's x, y and z, the order as drawn first
ORDERS = list(itertools.permutations(range(3)))


def _counts(facts: list[dict], suffix: str) -> list[dict]:
    return [f for f in facts if f.get("unit") == "count" and f["key"].endswith(suffix)]


def plan_facts(facts: list[dict], reference: MeshInfo | None, reference_params: list[dict] | None = None) -> list[dict]:
    """How each stated fact will be measured, decided from the request and the reference part alone.
    `reference_params` (the reference's named sizes, given for creates) lets a stated size in mm that is one of them be
    read from the answer's code."""
    planned = [{**f, "how": None, "reason": "no measurer for this fact yet"} for f in facts]
    named = {p["name"] for p in reference_params or [] if isinstance(p.get("value"), int | float)}
    for p in planned:
        if p.get("axis") in AXES and p.get("unit") == "mm":
            p["how"], p["reason"] = "size", None
        elif p.get("unit") == "mm" and not p.get("axis") and p["key"] in named:
            p["how"], p["reason"] = "code", None
    holes = _counts(facts, "hole_count")
    groups = [holes, holes + _counts(facts, "slot_count")]
    keys_in_play = {f["key"] for f in groups[1]}
    if keys_in_play:
        genus = reference.genus if reference else None
        chosen = None
        if genus is not None:
            for group in groups:
                if group and sum(f["value"] for f in group) == genus:
                    chosen = group
                    break
        chosen_keys = [f["key"] for f in chosen] if chosen else []
        for p in planned:
            if p["key"] not in keys_in_play:
                continue
            if p["key"] in chosen_keys and len(chosen_keys) == 1:
                p["how"], p["reason"], p["expected_genus"] = "holes", None, genus
            elif p["key"] in chosen_keys:
                p["reason"] = f"only the total of {' and '.join(chosen_keys)} is measurable (holes_total)"
            elif genus is None:
                p["reason"] = "the reference part is not one closed body, so its genus does not count holes"
            else:
                p["reason"] = f"the reference part has {genus} through holes, not the stated total, so the genus cannot count these"
        if len(chosen_keys) > 1:
            # one genus measures only the sum: say so with one fact, so the right total in the wrong places (all the
            # holes in one arm, holes for a slot) passes once, not once for each key
            planned.append({"key": "holes_total", "value": genus, "unit": "count", "of": chosen_keys, "how": "holes", "reason": None, "expected_genus": genus})
    return planned


def _size_ok(got: list[float], value: float) -> bool:
    # STL corners are 32-bit floats, so 2.7 comes back as 2.70000005: the join tolerance keeps +0.5 and -0.5 alike
    return all(abs(g - value) <= SIZE_TOLERANCE_MM + JOIN_MM for g in got)


def orient(planned: list[dict], size: tuple[float, float, float]) -> tuple[int, int, int]:
    """The answer's axes for the request's x, y and z: the one order of the box's sides that fits the most stated
    overall sizes, then the smallest total error, then the order as drawn. One order serves every size of the prompt,
    so a part cannot be wide on one axis for one fact and on another for the next."""
    sized = [p for p in planned if p["how"] == "size"]
    best_key, best = None, ORDERS[0]
    for order in ORDERS:
        got = [[size[order[i]] for i in AXES[p["axis"]]] for p in sized]
        key = (-sum(_size_ok(g, p["value"]) for g, p in zip(got, sized)), round(sum(abs(x - p["value"]) for g, p in zip(got, sized) for x in g), 6))
        if best_key is None or key < best_key:
            best_key, best = key, order
    return best


def _number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def read_named_size(key: str, value: float, answer_params: list[dict]) -> dict:
    """A stated size read from the answer's named sizes (see the module notes): the size of the same name when there is
    one, else any size with that value, else, for a diameter, a radius size with half of it."""
    sizes = [p for p in answer_params if _number(p.get("value"))]
    if not sizes:
        return {"status": "fail", "reason": "the answer has no named sizes"}
    same = next((p for p in sizes if p["name"] == key), None)
    if same is not None:
        ok = abs(same["value"] - value) <= CODE_TOLERANCE_MM
        return {"status": "pass" if ok else "fail", "got": same["value"], "matched": key}
    by_value = sorted((p for p in sizes if abs(p["value"] - value) <= CODE_TOLERANCE_MM), key=lambda p: (abs(p["value"] - value), p["name"]))
    if by_value:
        return {"status": "pass", "got": by_value[0]["value"], "matched": by_value[0]["name"]}
    if DIAMETER_NAME.search(key):
        radii = sorted((p for p in sizes if RADIUS_NAME.search(p["name"]) and abs(2 * p["value"] - value) <= CODE_TOLERANCE_MM), key=lambda p: (abs(2 * p["value"] - value), p["name"]))
        if radii:
            return {"status": "pass", "got": radii[0]["value"], "matched": radii[0]["name"], "as_radius": True}
    return {"status": "fail", "reason": f"no named size {key} and none with the value {value:g}"}


def check_facts(planned: list[dict], answer: MeshInfo | None, answer_params: list[dict] | None = None) -> list[dict]:
    """pass, fail or unmeasured for each fact. With no mesh every measurable fact fails: there is no part. An overall
    size is checked on the side of the answer's box that `orient` matched to its axis; `strict` keeps the result on
    the stated axis itself. A size read from code is checked on `answer_params`, the answer's named sizes."""
    order = orient(planned, answer.size) if answer is not None else ORDERS[0]
    out = []
    for p in planned:
        r = {k: p[k] for k in ("key", "value", "unit", "of") if k in p}
        if p.get("axis"):
            r["axis"] = p["axis"]
        how = p["how"]
        r["how"] = how
        if how is None:
            r.update(status="unmeasured", reason=p["reason"])
        elif answer is None:
            r.update(status="fail", reason="no mesh")
            if how == "size":
                r["strict"] = {"status": "fail"}
        elif how == "size":
            axes = [order[i] for i in AXES[p["axis"]]]
            got = [answer.size[i] for i in axes]
            r["got"] = [round(g, 3) for g in got]
            r["answer_axis"] = "".join("xyz"[i] for i in axes)
            r["status"] = "pass" if _size_ok(got, p["value"]) else "fail"
            strict = [answer.size[i] for i in AXES[p["axis"]]]
            r["strict"] = {"got": [round(g, 3) for g in strict], "status": "pass" if _size_ok(strict, p["value"]) else "fail"}
        elif how == "holes":
            r["expected_genus"] = p["expected_genus"]
            if not answer.closed:
                r.update(status="fail", reason="the answer is not closed, so its holes cannot be counted")
            elif answer.holes is None:
                r.update(status="fail", reason="the answer's surfaces touch at a corner or an edge, so its holes cannot be counted")
            else:
                r["got_genus"] = answer.holes
                r["status"] = "pass" if answer.holes == p["expected_genus"] else "fail"
        elif how == "code":
            r.update(read_named_size(p["key"], p["value"], answer_params or []))
        out.append(r)
    return out


def stated_sizes_match(compiled: bool, facts: list[dict]) -> bool | None:
    """False when there is no part or a measured fact fails; True when at least one fact was measured and all
    passed; None when nothing could be measured."""
    if not compiled:
        return False
    measured = [f for f in facts if f["status"] != "unmeasured"]
    if any(f["status"] == "fail" for f in measured):
        return False
    return True if measured else None


def stated_sizes_match_strict(compiled: bool, facts: list[dict]) -> bool | None:
    """stated_sizes_match with every overall size on the axis its fact names, as the reference part is drawn: width on
    x, depth on y, height on z, and a hook, clip, saddle or handle lying on its side. No prompt says this, so it is a
    second, stricter column, not a score."""
    return stated_sizes_match(compiled, [{**f, "status": f["strict"]["status"]} if "strict" in f else f for f in facts])


# the old names, for code written before 28 Nov
meets_request = stated_sizes_match
meets_request_strict = stated_sizes_match_strict


def stated_of(scores: dict) -> bool | None:
    """stated_sizes_match from a saved record, new or old (records before 28 Nov have only meets_request)."""
    return scores["stated_sizes_match"] if "stated_sizes_match" in scores else scores.get("meets_request")


def stated_strict_of(scores: dict) -> bool | None:
    return scores["stated_sizes_match_strict"] if "stated_sizes_match_strict" in scores else scores.get("meets_request_strict")


def good_part(scores: dict) -> dict:
    """The looser reported score (see GOOD_PART_IOU): right part's checks with the shape overlap at GOOD_PART_IOU for a
    create; right part itself for an edit. Never picks a checkpoint or a model."""
    if "edit" in scores:
        return right_part(scores)
    return right_part(scores, iou=GOOD_PART_IOU)


PRINTABLE_GATES = ("compiles", "checks", "named_sizes")


def printable_part(scores: dict) -> dict:
    """What code can check on a request that states no sizes (the real-world set): the answer compiles, passes all
    four print checks and has at least one named size for the sliders. Reported for every row; never picks. It says
    nothing about whether the part is the one asked for; that needs right part, or a look at the picture."""
    failed = []
    if not scores.get("compiles"):
        return {"ok": False, "failed": ["compiles"]}
    if not scores.get("checks_pass"):
        failed.append("checks")
    if not ((scores.get("compile") or {}).get("params") or 0) >= 1:
        failed.append("named_sizes")
    return {"ok": not failed, "failed": failed}


def right_part(scores: dict, iou: float | None = None) -> dict:
    """The strict score: the answer is the part that was asked for. True only when it compiles, passes all four print
    checks, passes every measured stated fact, overlaps the reference part by at least RIGHT_PART_IOU (best turn), has
    as many separate pieces (shells) as the reference and as many through holes (genus, added up over its surfaces),
    and, for an edit, has the right size block. Works on any saved record's scores, so older records count too.
    `failed` names every check it missed, in RIGHT_PART_GATES order; an answer with no part fails only "compiles".
    `iou` lowers or raises the overlap for good_part; the headline always uses RIGHT_PART_IOU."""
    if not scores.get("compiles"):
        return {"ok": False, "failed": ["compiles"]}
    mesh = scores.get("mesh") or {}
    ref = (scores.get("reference") or {}).get("mesh") or {}
    failed = []
    if not scores.get("checks_pass"):
        failed.append("checks")
    if any(f["status"] == "fail" for f in scores.get("facts") or []):
        failed.append("facts")
    if not (scores.get("iou") or 0.0) >= (RIGHT_PART_IOU if iou is None else iou):
        failed.append("shape")
    if mesh.get("shells") != ref.get("shells"):
        failed.append("pieces")
    # every reference so far is one closed body whose holes can be counted; if one ever is not, this check is left out
    if ref.get("holes") is not None and mesh.get("holes") != ref["holes"]:
        failed.append("holes")
    if "edit" in scores and not scores["edit"].get("sizes_ok"):
        failed.append("sizes")
    return {"ok": not failed, "failed": failed}


def _close(a: Any, b: Any) -> bool:
    return isinstance(a, int | float) and isinstance(b, int | float) and math.isclose(a, b, rel_tol=0, abs_tol=VALUE_TOLERANCE)


def size_block(answer_params: list[dict], row: dict, b_params: list[dict]) -> dict:
    """The answer's named sizes against code B: kept sizes have the same name, value and caption; changed sizes
    have their new value; removed sizes are gone; each added size is there as a new size (a name code A did not
    have) with its value. Names of added sizes are free, so one is matched by its own name first, then by value."""
    ans = {p["name"]: p for p in answer_params}
    b = {p["name"]: p for p in b_params}
    facts = row["facts"]
    a_names = {x["name"] for key in ("kept", "changed", "removed") for x in facts[key]}
    kept = []
    for k in facts["kept"]:
        got = ans.get(k["name"])
        caption = b.get(k["name"], {}).get("caption")
        ok = got is not None and _close(got["value"], k["value"]) and got.get("caption") == caption
        kept.append({"name": k["name"], "ok": ok, **({"got": got["value"], "got_caption": got.get("caption")} if got and not ok else {})})
    changed = []
    for c in facts["changed"]:
        got = ans.get(c["name"])
        ok = got is not None and _close(got["value"], c["to"])
        changed.append({"name": c["name"], "to": c["to"], "ok": ok, **({"got": got["value"] if got else None} if not ok else {})})
    removed = [{"name": r["name"], "ok": r["name"] not in ans} for r in facts["removed"]]
    new = [p for p in answer_params if p["name"] not in a_names]
    used: set[str] = set()
    added = []
    for x in facts["added"]:
        options = sorted((p for p in new if p["name"] not in used and _close(p["value"], x["value"])), key=lambda p: p["name"] != x["name"])
        got = options[0] if options else None
        if got:
            used.add(got["name"])
        added.append({"name": x["name"], "value": x["value"], "ok": got is not None, **({"as": got["name"]} if got and got["name"] != x["name"] else {})})
    every = kept + changed + removed + added
    return {
        "sizes_ok": all(x["ok"] for x in every),
        "kept": {"n": len(kept), "ok": sum(x["ok"] for x in kept)},
        "changed": {"n": len(changed), "ok": sum(x["ok"] for x in changed)},
        "removed": {"n": len(removed), "ok": sum(x["ok"] for x in removed)},
        "added": {"n": len(added), "ok": sum(x["ok"] for x in added)},
        "wrong": [x for x in every if not x["ok"]],
    }


def _slider_ends(gkod: Gkod, code: str, params: list[dict]) -> dict:
    sizes = params[:MAX_SLIDERS]
    jobs, ends = [], []
    for p in sizes:
        for end in ("min", "max"):
            jobs.append({"code": code, "defines": {p["name"]: p[end]}, "check": False})
            ends.append((p["name"], end, p[end]))
    replies = gkod.compile_many(jobs) if jobs else []
    failed = [{"name": n, "end": e, "value": v, "error": r.get("error")} for (n, e, v), r in zip(ends, replies) if not r.get("ok")]
    return {
        "sizes": len(sizes),
        "skipped_sizes": max(0, len(params) - MAX_SLIDERS),
        "ends": len(ends),
        "compiled": len(ends) - len(failed),
        # an answer with no named sizes has no sliders at all, which is a miss, not a pass
        "all_ok": bool(sizes) and not failed,
        "failed": failed,
    }


def reference_code(row: dict, task: str) -> tuple[str, str | None]:
    """The code the answer is compared with, and the STL sha256 the set recorded for it."""
    if task == "edit":
        return row["b"]["code"], row["labels"].get("stl_sha256")
    return row["code"], row["labels"].get("stl_sha256")


def _overlap_meshes(gkod: Gkod, code: str, ref_code: str, ref: dict, ans_stl: Path, ref_tri, tmp: Path) -> tuple[Any, Any, int | None]:
    """The answer's and the reference's meshes for the overlap, both compiled with $fn = OVERLAP_FN, and that $fn.
    When either does not compile that way (a part too slow at the finer setting), both are taken as drawn and the
    $fn is None."""
    ans_fn_stl, ref_fn_stl = tmp / "answer-fn.stl", tmp / "reference-fn.stl"
    ans_fn, ref_fn = gkod.compile_many(
        [
            {"code": code, "defines": {"$fn": OVERLAP_FN}, "stl": ans_fn_stl, "check": False},
            {"code": ref_code, "defines": {"$fn": OVERLAP_FN}, "stl": ref_fn_stl, "check": False},
        ]
    )
    if not (ans_fn.get("ok") and ref_fn.get("ok")):
        return read_stl(ans_stl), ref_tri, None
    ref_out = ref_tri if ref_fn.get("stl_sha256") == ref.get("stl_sha256") else read_stl(ref_fn_stl)
    return read_stl(ans_fn_stl), ref_out, OVERLAP_FN


def score_answer(gkod: Gkod, row: dict, task: str, answer_text: str | None, slider_ends: bool = True) -> dict:
    """Every score for one answer. `answer_text` None means the engine gave no answer at all."""
    started = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="gkod-bench-") as tmp:
        ref_stl = Path(tmp) / "reference.stl"
        ans_stl = Path(tmp) / "answer.stl"
        ref_code, ref_sha = reference_code(row, task)
        # the reference passed every label when the set was made, so a failure here is the machine (a stall); try again
        for _ in range(REFERENCE_TRIES):
            ref = gkod.compile(ref_code, stl=ref_stl, check=False)
            if ref.get("ok"):
                break
        else:
            raise RuntimeError(f"the reference part of {row['id']} did not compile: {ref.get('error')}")
        ref_tri = read_stl(ref_stl)
        ref_info = measure(ref_tri)
        reference = {"stl_sha256_ok": ref.get("stl_sha256") == ref_sha, "mesh": ref_info.as_dict()}

        extracted = extract_code(answer_text) if answer_text is not None else {"ok": False, "problem": "no-answer", "message": "the engine gave no answer"}
        code = extracted.get("code") if extracted["ok"] else None
        scores: dict[str, Any] = {
            "extract": {"ok": extracted["ok"], "problem": extracted.get("problem")},
            "code": code,
            "reference": reference,
        }
        compiled = None
        if code is not None:
            compiled = gkod.compile(code, stl=ans_stl, check=True)
            if not compiled.get("ok") and compiled.get("error") == TIMEOUT_MESSAGE:
                # once more, so a stall of the machine does not count against the code; slow code fails twice
                again = gkod.compile(code, stl=ans_stl, check=True)
                again["first_try"] = {"error": compiled.get("error"), "ms": compiled.get("ms")}
                compiled = again
        ok = bool(compiled and compiled.get("ok"))
        scores["compiles"] = ok
        scores["compile"] = None if compiled is None else {
            "error": compiled.get("error"),
            "ms": compiled.get("ms"),
            "triangles": compiled.get("triangles"),
            "params": len(compiled.get("params") or []),
            **({"first_try": compiled["first_try"]} if "first_try" in compiled else {}),
        }
        checks = compiled.get("checks") if ok else None
        scores["checks_pass"] = bool(checks and checks.get("ok"))
        scores["checks"] = {c["id"]: c["ok"] for c in checks["results"]} if checks else None
        scores["check_details"] = [c for c in checks["results"] if not c["ok"]] if checks else None

        info = measure(read_stl(ans_stl)) if ok else None
        scores["mesh"] = info.as_dict() if info else None

        stated = row["facts"]["stated"] if task == "edit" else row["facts"]
        # stated sizes are read from the code for creates only; an edit's sizes are the size block's job
        planned = plan_facts(stated, ref_info, ref.get("params") if task == "create" else None)
        facts = check_facts(planned, info, compiled.get("params") if ok else None)
        scores["facts"] = facts
        scores["facts_measured"] = sum(f["status"] != "unmeasured" for f in facts)
        scores["facts_passed"] = sum(f["status"] == "pass" for f in facts)
        scores["facts_unmeasured"] = sum(f["status"] == "unmeasured" for f in facts)
        scores["stated_sizes_match"] = stated_sizes_match(ok, facts)
        scores["stated_sizes_match_strict"] = stated_sizes_match_strict(ok, facts)
        # the old names, as copies, so readers written before 28 Nov still work
        scores["meets_request"] = scores["stated_sizes_match"]
        scores["meets_request_strict"] = scores["stated_sizes_match_strict"]
        # the answer's axes that the request's x, y and z sizes were read on ("xyz" when it lies as drawn)
        scores["size_orientation"] = "".join("xyz"[i] for i in orient(planned, info.size)) if info else None

        if ok:
            ans_tri, ref_overlap_tri, fn = _overlap_meshes(gkod, code, ref_code, ref, ans_stl, ref_tri, Path(tmp))
            overlap = best_turn_iou(ans_tri, ref_overlap_tri)
            scores["iou"] = overlap["iou"] if overlap["iou"] is not None else 0.0
            scores["iou_as_drawn"] = overlap["iou_as_drawn"] if overlap["iou_as_drawn"] is not None else 0.0
            scores["iou_detail"] = {**overlap, "fn": fn}
        else:
            scores["iou"] = 0.0
            scores["iou_as_drawn"] = 0.0
            scores["iou_detail"] = None

        params = compiled.get("params") if ok else None
        if task == "edit":
            b_params = ref.get("params") or []
            block = size_block(params, row, b_params) if ok else None
            same_code = code is not None and code.strip() == row["a"]["code"].strip()
            same_mesh = None
            if ok:
                # code A sent back, or code that makes code A's part, never passes, even when no named size changes
                for _ in range(REFERENCE_TRIES):
                    a = gkod.compile(row["a"]["code"], check=False)
                    if a.get("ok"):
                        break
                a_sha = a.get("stl_sha256") if a.get("ok") else None
                same_mesh = a_sha is not None and a_sha != ref.get("stl_sha256") and compiled.get("stl_sha256") == a_sha
            scores["edit"] = {
                "sizes_ok": bool(block and block["sizes_ok"]) and not same_code and not same_mesh,
                "size_block": block,
                "same_as_a": same_code,
                "same_mesh_as_a": same_mesh,
            }
        scores["slider_ends"] = _slider_ends(gkod, code, params or []) if ok and slider_ends else None
    verdict = right_part(scores)
    scores["right_part"] = verdict["ok"]
    scores["right_part_failed"] = verdict["failed"]
    scores["score_s"] = round(time.perf_counter() - started, 3)
    return scores
