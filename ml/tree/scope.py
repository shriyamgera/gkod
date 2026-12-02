"""Which typed edits the classic model may answer on the site. The benchmark's edits ask for one thing each, in the
generator's words; people also write two changes in one sentence, say what not to do, or ask for things no operation
here means. The model would still rank some operation first, so the site asks it only when all of these hold:

- it knows every word of the sentence (from its training edits, or from the code's own size names and captions);
- the sentence asks for one thing and does not say what to leave alone;
- its best operation scores above zero, where the ranker is more sure than not that it is the one meant.

Anything else is the language model's. These rules are for the site: the dev rows were scored without them."""

from __future__ import annotations

import re

from tree.edits import CAPTION, EditModel
from tree.parts import sizes_of
from tree.requests import NUMBER, WORDS, tokens

MORE_THAN_ONE = {"and", "then", "also", "plus", "but", "while", "after", "before"}
LEAVE_ALONE = {"not", "don", "dont", "never", "except", "keep", "unless", "only"}
MIN_SCORE = 0.0


def known_words(model: EditModel) -> set[str]:
    """The single words the edit reader has weights for."""
    out = set()
    for name in model.vec.vocabulary_:
        gram = name.rsplit("|", 1)[-1] if "|" in name else ""
        if gram and " " not in gram and ":" not in gram:
            out.add(gram)
    return out


def out_of_scope(instruction: str, code: str, words: set[str]) -> str | None:
    """Why this sentence is not one for the classic model, or None."""
    toks = tokens(instruction)
    if not toks:
        return "there are no words"
    if len([s for s in re.split(r"[.!?;\n]+(?:\s|$)", instruction.strip()) if s.strip()]) > 1:
        return "it is more than one sentence"
    if hit := next((t for t in toks if t in MORE_THAN_ONE), None):
        return f"it may ask for more than one thing ({hit!r})"
    if hit := next((t for t in toks if t in LEAVE_ALONE), None):
        return f"it says what to leave alone ({hit!r})"
    own = {w for n in sizes_of(code) for w in n.split("_")} | {w for c, _ in CAPTION.findall(code) for w in tokens(c)}
    if hit := next((t for t in toks if t.isalpha() and not NUMBER.match(t) and t not in WORDS and t not in words and t not in own), None):
        return f"it has a word the classic model does not know ({hit!r})"
    return None
