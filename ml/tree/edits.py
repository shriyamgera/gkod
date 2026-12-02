"""ML-3's edits: an instruction ("make the holes 5 mm") into the generator's own edit operation, with no language model.

For the part on screen, every operation it allows is listed: each named size set to, or moved by, each number in the
sentence; the whole part scaled; a feature removed; one hole or two; a feature added. A logistic regression scores every
one from the words of the sentence crossed with what the operation does, and the highest wins. Trained on v1 train edits
only. The generator (datagen `edit-code`) applies the operation, so the new code is always the site's own."""

from __future__ import annotations

import copy
import re
import statistics
from collections import defaultdict
from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import linear_sum_assignment
from sklearn.feature_extraction import DictVectorizer
from sklearn.linear_model import LogisticRegression

from tree.parts import sizes_of
from tree.requests import NUMBER, WORDS, numbers, tokens, words_around

RANGE = re.compile(r"^([A-Za-z_]\w*)\s*=\s*-?[\d.]+\s*;\s*//\s*\[(-?[\d.]+):(-?[\d.]+):(-?[\d.]+)\]", re.M)
CAPTION = re.compile(r"^// (.+)\n([A-Za-z_]\w*)\s*=", re.M)
NOT_ASKED = {"snap"}
RATIOS = {"half": 0.5, "double": 2.0, "twice": 2.0, "triple": 3.0}
PARTS_OF = {"quarters": 4, "quarter": 4, "thirds": 3, "third": 3, "fifths": 5}
# what the code's modules call each kind of feature, for "take out the standoffs"
CALLED = {
    "bosses": ("standoff",), "lip": ("rim", "lip", "edge"), "holes": ("hole", "screw"), "sockets": ("socket",), "tabs": ("tab", "ear"),
    "dividers": ("divider", "compartment"), "gussets": ("gusset",), "lips": ("lip",), "grips": ("grip", "notch"), "notch": ("notch",),
    "slots": ("slot",), "pocket": ("pocket",), "ribs": ("rib",), "flange": ("flange",), "flat": ("flat",), "slit": ("slit",), "grooves": ("groove",),
}


def size_kind(name: str) -> str:
    """What sort of edit a named size takes, by the generator's rule (datagen/src/edits/ops.ts, sizeKind)."""
    if name.endswith("_count"):
        return "count"
    if re.search(r"(^|_)(hole_d|bore_d|shaft_d)$", name):
        return "hole_d"
    if re.search(r"_(spacing|inset|spacing_x|spacing_y)$", name):
        return "move"
    return "size"


@dataclass
class Candidate:
    op: dict
    feats: dict = field(default_factory=dict)


def _tidy(v: float) -> float:
    return round(v * 1e6) / 1e6


def stem(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def _percents(toks: list[str]) -> list[float]:
    return [float(t) for i, t in enumerate(toks[:-1]) if NUMBER.match(t) and toks[i + 1] == "%"]


def same_op(a: dict, b: dict) -> bool:
    """Two operations that make the same part. An added feature counts by its shape: its unstated sizes are guesses."""
    if a["kind"] == "scale" or b["kind"] == "scale":
        return a["kind"] == b["kind"] and abs(a["factor"] - b["factor"]) < 1e-9
    if a["kind"] == "remove" or b["kind"] == "remove":
        return a["kind"] == b["kind"] and a["index"] == b["index"]
    if a["kind"] == "add" or b["kind"] == "add":
        return a["kind"] == b["kind"] and shape_of(a["feature"]) == shape_of(b["feature"])
    if a.get("name") is None or b.get("name") is None:
        return a.get("name") == b.get("name") and (a.get("feature"), a.get("face"), a["to"]) == (b.get("feature"), b.get("face"), b["to"])
    return a["name"] == b["name"] and abs(a["to"] - b["to"]) < 1e-6


def shape_of(feature: dict) -> str:
    """An added feature without its sizes: its kind, face, pattern and flags."""
    bits = [feature["kind"], feature.get("face", ""), (feature.get("place") or {}).get("pattern", ""), "countersink" if feature.get("countersink") else "", feature.get("along", "")]
    return ":".join(bits).rstrip(":")


def fields_of(feature: dict) -> dict[str, float]:
    """The sizes of a feature by field, with its place's sizes as place.x."""
    out = {k: float(v) for k, v in feature.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
    out.update({f"place.{k}": float(v) for k, v in (feature.get("place") or {}).items() if isinstance(v, (int, float)) and not isinstance(v, bool)})
    return out


def with_fields(feature: dict, values: dict[str, float]) -> dict:
    out = copy.deepcopy(feature)
    for key, v in values.items():
        v = int(v) if float(v).is_integer() and key.split(".")[-1] in ("count", "holes", "columns", "rows") else v
        if key.startswith("place."):
            out["place"][key[6:]] = v
        else:
            out[key] = v
    return out


class Adds:
    """The features people ask to add: each shape seen in the train edits, with the median of each of its sizes, and a
    tagger that gives each number in the instruction to one of the feature's sizes. The sizes an instruction leaves out
    are guesses, as for new parts."""

    def __init__(self, edits: list[dict]):
        by: dict[str, list[dict]] = defaultdict(list)
        X, y = [], []
        for e in edits:
            if e["op"]["kind"] != "add":
                continue
            feature = e["op"]["feature"]
            by[shape_of(feature)].append(feature)
            toks = tokens(e["instruction"])
            nums, fields = numbers(toks), fields_of(feature)
            used: set[str] = set()
            for n in nums:
                label = next((k for k, v in fields.items() if k not in used and abs(v - n.value) < 1e-6), "none")
                used.add(label)
                X.append(self._number(toks, n, feature["kind"]))
                y.append(label)
        self.features: dict[str, dict] = {}
        for shape, feats in by.items():
            keys = [k for k in fields_of(feats[0]) if all(k in fields_of(f) for f in feats)]
            self.features[shape] = with_fields(feats[0], {k: statistics.median_low([fields_of(f)[k] for f in feats]) for k in keys})
        self.vec = DictVectorizer(sparse=True)
        # with one kind of label there is nothing to learn: every number is that size
        self.only = y[0] if len(set(y)) == 1 and y[0] != "none" else None
        self.tagger = LogisticRegression(C=4.0, max_iter=400).fit(self.vec.fit_transform(X), y) if len(set(y)) > 1 else None

    @staticmethod
    def _number(toks: list[str], n, kind: str) -> dict:
        around = words_around(toks, n.at)
        return {**around, "kind": kind, **{f"{kind}|{k}": v for k, v in around.items() if k in ("w-1", "w+1", "w+2")},
                "pair": f"{kind}|{around['w-1']} {around['w+1']}", "unit": n.unit or ("word" if n.word else "bare"), "group": f"{n.group_pos}/{n.group_len}"}

    def fill(self, instruction: str, feature: dict) -> dict:
        """The feature with the instruction's numbers put in their sizes (the best one-to-one match)."""
        toks = tokens(instruction)
        nums = numbers(toks)
        if self.tagger is None:
            return with_fields(feature, {self.only: nums[0].value}) if self.only in fields_of(feature) and nums else feature
        names = [k for k in fields_of(feature) if k in self.tagger.classes_]
        if not nums or not names:
            return feature
        logp = self.tagger.predict_log_proba(self.vec.transform([self._number(toks, n, feature["kind"]) for n in nums]))
        classes = list(self.tagger.classes_)
        none = classes.index("none") if "none" in classes else None
        score = np.full((len(nums), len(names) + len(nums)), -1e6)
        for r in range(len(nums)):
            for c, name in enumerate(names):
                score[r, c] = logp[r, classes.index(name)]
            score[r, len(names) + r] = logp[r, none] if none is not None else -8.0
        rows, cols = linear_sum_assignment(score, maximize=True)
        return with_fields(feature, {names[c]: nums[r].value for r, c in zip(rows, cols) if c < len(names)})


def candidates(instruction: str, tree: dict | None, code: str, adds: Adds) -> list[Candidate]:
    """Every operation the part allows that this instruction could mean, each with its features. With no tree (a part this
    model does not know) the sizes come from the code, and removing, adding or re-counting a feature are listed only so
    that they can win: such an instruction is then left to another model."""
    toks = tokens(instruction)
    nums = numbers(toks)
    percents = _percents(toks)
    plain = [n for n in nums if not (n.at + 1 < len(toks) and toks[n.at + 1] == "%")]
    sizes = sizes_of(code)
    ranges = {n: (float(lo), float(st), float(hi)) for n, lo, st, hi in RANGE.findall(code)}
    captions = {n: set(tokens(c)) for c, n in CAPTION.findall(code)}
    words = ["<n>" if NUMBER.match(t) or t in WORDS else t for t in toks]
    stems = {stem(t) for t in toks}
    grams = set(words) | {f"{a} {b}" for a, b in zip(words, words[1:])}
    out: dict[str, Candidate] = {}

    def add(key: str, op: dict, what: list[str], extra: dict | None = None) -> None:
        if key in out:
            return
        feats = {f"{w}|{g}": 1.0 for w in what for g in grams}
        feats.update({f"is:{w}": 1.0 for w in what})
        feats.update(extra or {})
        out[key] = Candidate(op, feats)

    for name, value in sizes.items():
        if name in NOT_ASKED:
            continue
        kind = size_kind(name)
        named = {stem(w) for w in name.split("_")}
        overlap = len(named & stems)
        near_caption = len({stem(w) for w in captions.get(name, set())} & stems)
        if kind == "count":
            # "add another hole", "one fewer"; n compartments are n - 1 dividers
            extra = [("another", value + 1), ("fewer", value - 1)]
            if name == "divider_count":
                extra += [("compartments", n.value - 1) for n in plain]
            for mode, to in extra:
                if to > 0 and abs(to - value) > 1e-9:
                    op = {"kind": kind, "name": name, "mode": "to", "from": value, "to": _tidy(to)}
                    add(f"{name}={_tidy(to)}:{mode}", op, [f"kind:{kind}", f"mode:{mode}", f"name:{name}"], {"overlap": float(overlap), "caption": float(near_caption), "numbers": float(len(plain))})
        for k, n in enumerate(plain):
            around = " ".join(words[max(0, n.at - 2) : n.at] + ["*"] + words[n.at + 1 : n.at + 3])
            for mode, to in (("to", n.value), ("by+", value + n.value), ("by-", value - n.value)):
                to = _tidy(to)
                if to <= 0 or abs(to - value) < 1e-9 or (kind == "count" and to != int(to)):
                    continue
                lo, step, hi = ranges.get(name, (0.0, 1.0, 1e9))
                fits = lo - 1e-9 <= to <= hi + 1e-9
                on_step = abs((to - lo) / step - round((to - lo) / step)) < 1e-6
                op = {"kind": kind, "name": name, "mode": "to" if mode == "to" else "by", "from": value, "to": to}
                add(f"{name}={to}", op, [f"kind:{kind}", f"mode:{mode}", f"name:{name}"], {
                    f"mode:{mode}|around:{around}": 1.0, "overlap": float(overlap), "caption": float(near_caption), "fits": float(fits), "on-step": float(on_step),
                    f"number:{k}/{len(plain)}": 1.0, f"unit:{n.unit or ('word' if n.word else 'bare')}|kind:{kind}": 1.0,
                })
    for p in percents:
        for mode, factor in (("up", 1 + p / 100), ("down", 1 - p / 100), ("to", p / 100)):
            if factor > 0:
                add(f"scale={_tidy(factor)}", {"kind": "scale", "factor": _tidy(factor)}, ["kind:scale", f"scale:{mode}"])
    for word, factor in RATIOS.items():
        if word in toks:
            add(f"scale={factor}", {"kind": "scale", "factor": factor}, ["kind:scale", "scale:word"])
    for n in nums:
        # "three quarters of the size"
        of = PARTS_OF.get(toks[n.at + 1]) if n.at + 1 < len(toks) else None
        if of and n.value < of:
            add(f"scale={_tidy(n.value / of)}", {"kind": "scale", "factor": _tidy(n.value / of)}, ["kind:scale", "scale:parts"])
    if tree is None:
        for kind in CALLED:
            add(f"remove={kind}", {"kind": "remove", "index": -1, "feature": {"kind": kind}}, ["kind:remove", f"remove:{kind}"], {"called": float(any(w in stems for w in CALLED[kind]))})
        for frm, to in ((2, 1), (1, 2)):
            add(f"holes:?={to}", {"kind": "count", "name": None, "feature": "holes", "face": None, "from": frm, "to": to}, ["kind:shape", f"shape:holes:{frm}-{to}"])
            add(f"gussets={to}", {"kind": "count", "name": None, "feature": "gussets", "from": frm, "to": to}, ["kind:shape", f"shape:gussets:{frm}-{to}"])
    for i, f in enumerate(tree["features"] if tree else []):
        what = [f"kind:remove", f"remove:{f['kind']}"] + ([f"remove:{f['kind']}:{f['face']}"] if "face" in f else [])
        called = float(any(w in stems for w in CALLED.get(f["kind"], ())))
        add(f"remove={i}", {"kind": "remove", "index": i, "feature": f}, what, {"remove-first": float(i == 0), "called": called})
        place = (f.get("place") or {}).get("pattern")
        if f["kind"] == "holes" and place in ("pair", "center"):
            frm, to = (2, 1) if place == "pair" else (1, 2)
            spacing = next((n.value for n in plain if n.value > 4 and not n.word), 20.0)
            op = {"kind": "count", "name": None, "feature": "holes", "face": f["face"], "from": frm, "to": to}
            if to == 2:
                op["spacing"] = spacing
            add(f"holes:{f['face']}={to}", op, ["kind:shape", f"shape:holes:{frm}-{to}", f"shape-face:{f['face']}"])
        if f["kind"] == "gussets":
            to = 1 if f["count"] == 2 else 2
            add(f"gussets={to}", {"kind": "count", "name": None, "feature": "gussets", "from": f["count"], "to": to}, ["kind:shape", f"shape:gussets:{f['count']}-{to}"])
    faces = {f.get("face") for f in (tree["features"] if tree else [])} | {None}
    for shape, feature in adds.features.items():
        kind, bits = feature["kind"], ["kind:add", f"add:{feature['kind']}", f"add:{shape}"]
        if "face" in feature:
            bits.append(f"add:{kind}:{feature['face']}")
        if "place" in feature:
            bits.append(f"add:{kind}:{feature['place']['pattern']}")
        add(f"add={shape}", {"kind": "add", "feature": feature}, bits, {"called": float(any(w in stems for w in CALLED.get(kind, ()))), f"family:{tree['family'] if tree else '?'}|{shape}": 1.0, "face-used": float(feature.get("face") in faces)})
    return list(out.values())


SIZE_LINE = re.compile(r"^(?P<name>[A-Za-z_]\w*)(?P<eq>\s*=\s*)(?P<value>-?[\d.]+)(?P<mid>\s*;\s*//\s*)\[(?P<lo>-?[\d.]+):(?P<step>-?[\d.]+):(?P<hi>-?[\d.]+)\]", re.M)


def _num(v: float) -> str:
    return f"{_tidy(v):g}" if abs(v) < 1e6 else str(v)


def edit_text(code: str, op: dict) -> str | None:
    """The code with the named sizes of a size or scale operation changed and nothing else. A slider range that does not
    hold the new value is widened to it, on its own step. None when the size is not in the code."""
    head, hidden, tail = code.partition("/* [Hidden] */")
    names = {m["name"] for m in SIZE_LINE.finditer(head)}
    if op["kind"] != "scale" and op.get("name") not in names:
        return None

    def change(m: re.Match) -> str:
        old = float(m["value"])
        lo, step, hi = float(m["lo"]), float(m["step"]), float(m["hi"])
        if op["kind"] == "scale":
            if m["name"].endswith("_count"):
                return m[0]
            new, lo, hi = old * op["factor"], lo * op["factor"], hi * op["factor"]
        elif m["name"] == op["name"]:
            new = op["to"]
        else:
            return m[0]
        lo, hi = min(lo, new), max(hi, new)
        return f"{m['name']}{m['eq']}{_num(new)}{m['mid']}[{_num(lo)}:{_num(step)}:{_num(hi)}]"

    return SIZE_LINE.sub(change, head) + hidden + tail


class EditModel:
    """Scores every candidate operation for an instruction; the best one is the edit."""

    def __init__(self, c: float = 1.0, max_iter: int = 300):
        self.vec = DictVectorizer(sparse=True)
        self.clf = LogisticRegression(C=c, max_iter=max_iter, solver="liblinear")
        self.adds: Adds | None = None

    def fit(self, edits: list[dict]) -> "EditModel":
        self.adds = Adds(edits)
        X, y, missed = [], [], 0
        for e in edits:
            cands = candidates(e["instruction"], e["a"]["tree"], e["a"]["code"], self.adds)
            labels = [same_op(c.op, e["op"]) for c in cands]
            if not any(labels):
                missed += 1
                continue
            X += [c.feats for c in cands]
            y += labels
        self.missed = missed
        self.clf.fit(self.vec.fit_transform(X), np.array(y, dtype=int))
        return self

    def on_code(self, instruction: str, code: str) -> dict | None:
        """The edit of a part this model does not know, when it only changes named sizes (or scales them all): those
        need no knowledge of the part. None when the likeliest reading is anything else."""
        ranked = self.rank(instruction, None, code)
        if not ranked:
            return None
        op = ranked[0][1]
        return op if op["kind"] == "scale" or op.get("name") else None

    def best(self, instruction: str, tree: dict, code: str, top: int = 1) -> list[dict]:
        """The likeliest operations, an added feature with the instruction's numbers in its sizes."""
        assert self.adds is not None
        out = []
        for _, op in self.rank(instruction, tree, code)[:top]:
            out.append({**op, "feature": self.adds.fill(instruction, op["feature"])} if op["kind"] == "add" else op)
        return out

    def rank(self, instruction: str, tree: dict | None, code: str) -> list[tuple[float, dict]]:
        assert self.adds is not None
        cands = candidates(instruction, tree, code, self.adds)
        if not cands:
            return []
        scores = self.clf.decision_function(self.vec.transform([c.feats for c in cands]))
        return sorted(((float(s), c.op) for s, c in zip(scores, cands)), key=lambda t: -t[0])
