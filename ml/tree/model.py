"""ML-1's two models and its decoder.

- StructureClassifier: which structure (signature) the request asks for. TF-IDF of words and character n-grams, digits
  masked, into a logistic regression.
- NumberTagger: which named size each number in the request is for, from the words around it, its unit, its place in a
  "80 x 50 x 4" group and the structure. A logistic regression over size names (and "none").
- decode: for the few likeliest structures, the one-to-one assignment of numbers to that structure's sizes with the
  highest total log-probability; sizes nobody claims take the structure's train median.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from scipy.optimize import linear_sum_assignment
from sklearn.feature_extraction import DictVectorizer
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import FeatureUnion, make_pipeline

from tree.parts import CONVERTED, Structure, signature, sizes_of
from tree.requests import Number, masked, numbers, tokens, words_around

NONE = "none"


def structure_model(c: float = 20.0, max_iter: int = 400):
    return make_pipeline(
        FeatureUnion([
            ("words", TfidfVectorizer(preprocessor=masked, ngram_range=(1, 2), sublinear_tf=True, min_df=2, token_pattern=r"<n>|[^\s]+")),
            ("chars", TfidfVectorizer(preprocessor=masked, analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True, min_df=3)),
        ]),
        LogisticRegression(C=c, max_iter=max_iter),
    )


def features(toks: list[str], n: Number, sig: str, family: str) -> dict:
    around = words_around(toks, n.at)
    out: dict = {k: v for k, v in around.items()}
    out["pair-before"] = f"{around['w-2']} {around['w-1']}"
    out["pair-after"] = f"{around['w+1']} {around['w+2']}"
    out["both"] = f"{around['w-1']} | {around['w+1']}"
    out["unit"] = n.unit or ("word" if n.word else "bare")
    out["group"] = f"{n.group_pos}/{n.group_len}"
    out["family"] = family
    out["family-group"] = f"{family} {n.group_pos}/{n.group_len}"
    out["signature"] = sig
    out["signature-group"] = f"{sig} {n.group_pos}/{n.group_len}"
    out["size"] = str(round(math.log2(max(n.value, 0.25)) * 2) / 2)
    out["first-number"] = n.at == min((i for i, t in enumerate(toks) if t.replace(".", "", 1).isdigit()), default=n.at)
    return out


def align(row: dict, toks: list[str]) -> list[str]:
    """The label of every number in a training request: the fact that states its value (equal values in order), or
    "none". Counts and flags that are not sizes keep their fact's name, so the tagger learns to give them away."""
    nums = numbers(toks)
    labels = [NONE] * len(nums)
    for f in row["facts"]:
        if f["unit"] == "flag":
            continue
        for k, n in enumerate(nums):
            if labels[k] == NONE and abs(n.value - f["value"]) < 1e-6:
                labels[k] = f["key"]
                break
    return labels


class NumberTagger:
    def __init__(self, c: float = 2.0, max_iter: int = 400):
        self.vec = DictVectorizer(sparse=True)
        self.clf = LogisticRegression(C=c, max_iter=max_iter)

    def fit(self, rows: list[dict]) -> "NumberTagger":
        X, y = [], []
        for row in rows:
            toks = tokens(row["request"])
            sig, fam = signature(row["tree"]), row["family"]
            for n, label in zip(numbers(toks), align(row, toks)):
                X.append(features(toks, n, sig, fam))
                y.append(label)
        self.clf.fit(self.vec.fit_transform(X), y)
        return self

    def log_probs(self, toks: list[str], nums: list[Number], sig: str, family: str) -> np.ndarray:
        if not nums:
            return np.zeros((0, len(self.clf.classes_)))
        return self.clf.predict_log_proba(self.vec.transform([features(toks, n, sig, family) for n in nums]))


@dataclass
class Guess:
    signature: str
    structure_p: float
    values: dict[str, float]
    stated: dict[str, float]
    score: float


class TreeModel:
    """ML-1 as one object: fit on training parts, then guess a structure and size values for a request."""

    def __init__(self, structs: dict[str, Structure], top_k: int = 3, structure_c: float = 20.0, tagger_c: float = 2.0, fill: str = "median"):
        if fill not in ("median", "nearest"):
            raise ValueError("fill is median (the structure's train medians) or nearest (the most similar train parts)")
        self.fill = fill
        self.structs = structs
        self.top_k = top_k
        self.structure = structure_model(structure_c)
        self.tagger = NumberTagger(tagger_c)

    def fit(self, rows: list[dict]) -> "TreeModel":
        self.structure.fit([r["request"] for r in rows], [signature(r["tree"]) for r in rows])
        self.tagger.fit(rows)
        return self

    def _assign(self, toks: list[str], nums: list[Number], s: Structure) -> tuple[float, dict[str, float]]:
        logp = self.tagger.log_probs(toks, nums, s.signature, s.family)
        classes = list(self.tagger.clf.classes_)
        # this structure's sizes, and the facts that state one under another name
        targets = [(i, c, None) for i, c in enumerate(classes) if c in s.medians]
        targets += [(i, c, CONVERTED[c]) for i, c in enumerate(classes) if c in CONVERTED and CONVERTED[c][0] in s.medians]
        taken = {i for i, _, _ in targets}
        sinks = [i for i in range(len(classes)) if i not in taken]
        k, t = len(nums), len(targets)
        if not k:
            return 0.0, {}
        big = -1e6
        score = np.full((k, t + k), big)
        for r in range(k):
            for c, (i, _, _) in enumerate(targets):
                score[r, c] = logp[r, i]
            # its own column for "not one of this structure's sizes"
            score[r, t + r] = max((logp[r, i] for i in sinks), default=big)
        rows, cols = linear_sum_assignment(score, maximize=True)
        stated = {}
        for r, c in zip(rows, cols):
            if c < t:
                _, name, conv = targets[c]
                value = nums[r].value
                if conv:
                    stated.setdefault(conv[0], value + conv[1])
                else:
                    stated[name] = value
        return float(score[rows, cols].sum()), stated

    def guess(self, request: str) -> Guess:
        toks = tokens(request)
        nums = numbers(toks)
        p = self.structure.predict_proba([request])[0]
        best: Guess | None = None
        for i in np.argsort(p)[::-1][: self.top_k]:
            s = self.structs[self.structure.classes_[i]]
            fit, stated = self._assign(toks, nums, s)
            total = math.log(max(p[i], 1e-12)) + fit
            if best is None or total > best.score:
                filled = s.nearest(stated) if getattr(self, "fill", "median") == "nearest" else dict(s.medians)
                best = Guess(s.signature, float(p[i]), {**filled, **stated}, stated, total)
        assert best is not None
        return best


def check_fit(model: TreeModel, rows: list[dict]) -> dict:
    """How well the two guesses do on parts with known trees: the structure, and each stated size of the code."""
    right_structure = stated_total = stated_right = all_right = 0
    for row in rows:
        g = model.guess(row["request"])
        truth = sizes_of(row["code"])
        ok_sig = g.signature == signature(row["tree"])
        right_structure += ok_sig
        facts = {}
        for f in row["facts"]:
            if f["key"] in truth:
                facts[f["key"]] = f["value"]
            elif f["key"] in CONVERTED and CONVERTED[f["key"]][0] in truth:
                facts[CONVERTED[f["key"]][0]] = f["value"] + CONVERTED[f["key"]][1]
        hits = sum(1 for k, v in facts.items() if abs(g.values.get(k, 1e9) - v) < 1e-6)
        stated_total += len(facts)
        stated_right += hits
        all_right += ok_sig and hits == len(facts)
    n = max(1, len(rows))
    return {"rows": len(rows), "structure": right_structure / n, "stated_sizes": stated_right / max(1, stated_total), "structure_and_all_stated_sizes": all_right / n}
