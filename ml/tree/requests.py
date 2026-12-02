"""A request as tokens, and the numbers in it with the words around them."""

from __future__ import annotations

import re
from dataclasses import dataclass

TOKEN = re.compile(r"\d+(?:\.\d+)?|[a-z]+|[^\w\s]")
NUMBER = re.compile(r"^\d+(?:\.\d+)?$")
WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "single": 1, "pair": 2, "double": 2, "couple": 2, "both": 2,
}
# "80 x 50", "80 by 50", "80 × 50": dimensions given together, in an order
JOIN = {"x", "by", "×"}
WINDOW = 4


@dataclass(frozen=True)
class Number:
    """One number in a request: its value in mm (or its count), where it is, and whether it was a word."""

    value: float
    at: int
    word: bool
    unit: str
    group_pos: int
    group_len: int


def tokens(request: str) -> list[str]:
    return TOKEN.findall(request.lower().replace("×", "x"))


def numbers(toks: list[str]) -> list[Number]:
    """The numbers of a request in order. "80mm" is the same as "80 mm"; centimetres are turned into millimetres."""
    raw: list[tuple[int, float, bool, str]] = []
    for i, t in enumerate(toks):
        if NUMBER.match(t):
            unit = toks[i + 1] if i + 1 < len(toks) and toks[i + 1] in ("mm", "cm", "m") else ""
            raw.append((i, float(t) * (10.0 if unit == "cm" else 1000.0 if unit == "m" else 1.0), False, unit))
        elif t in WORDS:
            raw.append((i, float(WORDS[t]), True, ""))
    # runs of numbers joined by x or by (skipping their units) are one group: 80 x 50 x 4 mm
    group_of: dict[int, tuple[int, int]] = {}
    run: list[int] = []
    for k, (i, _, word, _) in enumerate(raw):
        if run and not word and not raw[run[-1]][2] and _joined(toks, raw[run[-1]][0], i):
            run.append(k)
        else:
            for pos, j in enumerate(run):
                group_of[j] = (pos, len(run))
            run = [k]
    for pos, j in enumerate(run):
        group_of[j] = (pos, len(run))
    return [Number(v, i, word, unit, *group_of.get(k, (0, 1))) for k, (i, v, word, unit) in enumerate(raw)]


def _joined(toks: list[str], a: int, b: int) -> bool:
    between = [t for t in toks[a + 1 : b] if t not in ("mm", "cm", "m")]
    return len(between) == 1 and between[0] in JOIN


def words_around(toks: list[str], at: int) -> dict[str, str]:
    """The words within four tokens of a number, each with its offset; other numbers become <n>."""
    out = {}
    for off in range(-WINDOW, WINDOW + 1):
        if off == 0:
            continue
        j = at + off
        if 0 <= j < len(toks):
            w = toks[j]
            out[f"w{off:+d}"] = "<n>" if NUMBER.match(w) or w in WORDS else w
        else:
            out[f"w{off:+d}"] = "<end>"
    return out


def masked(request: str) -> str:
    """The request with every digit number as <n>, for the structure classifier (its sizes don't say what it is)."""
    return " ".join("<n>" if NUMBER.match(t) else t for t in tokens(request))
