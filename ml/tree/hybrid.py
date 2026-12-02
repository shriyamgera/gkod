"""The LLM and the classic model together (the owner's idea). Two rules, set before any dev look and not tuned:

- an edit: the classic model's answer when it knows the part on screen and can make the change, else the LLM's;
- a new part: the LLM's answer, unless it does not compile or fails a print check, and the classic model's passes both.

Only what the site knows when it answers is used: whether each answer compiles and passes the print checks (the site
runs both in the browser), and the classic model's own say on whether it knows the part. Never the reference, and never
a score that needs it."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path


def printable(record: dict | None) -> bool:
    """Whether the site would show this answer as a part that compiles and passes every print check."""
    s = (record or {}).get("scores") or {}
    return bool(s.get("compiles") and s.get("checks_pass"))


def choose(task: str, ml: dict, llm: dict | None, ml_record: dict | None) -> tuple[str, str]:
    """"ml" or "llm", and why. `ml` is the classic model's answer line, `llm` the LLM's scored record."""
    if task == "edit":
        if ml.get("text"):
            return "ml", "the classic model knows the part and made the change"
        return "llm", "the classic model has no answer: " + (ml.get("error") or "")
    if printable(llm):
        return "llm", "the LLM's part compiles and passes the print checks"
    if printable(ml_record):
        return "ml", "the LLM's part fails a check and the classic model's passes"
    return "llm", "neither part passes the checks"


def read_answers(path: Path) -> tuple[dict, dict[str, dict]]:
    lines = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    return lines[0]["header"], {line["id"]: line for line in lines[1:]}


def read_records(folder: Path) -> dict[str, dict]:
    return {p.stem: json.loads(p.read_text()) for p in sorted(folder.glob("*.json"))}


def combine(items: list, ml: dict[str, dict], llm: dict[str, dict], ml_records: dict[str, dict]) -> tuple[list[dict], dict]:
    """One answer line for every prompt, and how often each side was used and why."""
    out, why = [], Counter()
    for item in items:
        a, b = ml[item.id], llm.get(item.id)
        if b is None or b.get("status") != "done":
            raise ValueError(f"the LLM has no finished answer for {item.id}")
        source, reason = choose(item.task, a, b, ml_records.get(item.id))
        why[f"{item.task}: {source} ({reason.split(':')[0]})"] += 1
        if source == "ml":
            line = {"key": a["key"], "id": item.id, "text": a["text"], "seconds": a.get("seconds", 0.0), "meta": {"source": "ml", "why": reason}}
        else:
            line = {"key": a["key"], "id": item.id, "text": b["answer"] or "", "seconds": (b.get("timings") or {}).get("engine_s", 0.0), "meta": {"source": "llm", "why": reason}}
        out.append(line)
    return out, dict(why)
