"""The messages every engine gets: the site's system prompt and the site's words for the request, read from the site's
own code through `gkod batch` (app/src/engine/prompts.ts). Few-shot rows put the fixed train examples first, as
earlier turns: the site's words for each example's request, then its code as one block, the way training rows
write their answers. A create with pictures (a picture row, see pictures.py) gets the site's words for a create with
a picture attached, and the pictures go with the messages for the engine to send."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

from pathlib import Path

from gkod_bench.data import Item
from gkod_bench.gkod import Gkod
from gkod_bench.paths import REPO


@dataclass(frozen=True)
class Messages:
    system: str
    # the turns in order (examples first, if any), ending with the request
    turns: list[dict] = field(default_factory=list)
    shots: tuple[str, ...] = ()
    # pictures sent after the request's words, in order: each {view, path, mime_type, sha256, width, height}
    images: tuple[dict, ...] = ()
    # a step-by-step create: the words of the turns still to come, asked one by one after each answer (engines/steps.py)
    next: tuple[str, ...] = ()

    @property
    def user(self) -> str:
        return self.turns[-1]["content"]

    def record(self) -> dict:
        out = {
            "system_sha256": hashlib.sha256(self.system.encode()).hexdigest(),
            "user": self.user,
            "shots": list(self.shots),
            "turns": len(self.turns),
        }
        if self.images:
            out["images"] = [{**image, "path": _shown(image["path"])} for image in self.images]
        if self.next:
            out["next"] = list(self.next)
        return out


def _shown(path: str) -> str:
    """A picture's path as a record keeps it: inside the repo, relative to it."""
    p = Path(path)
    return str(p.relative_to(REPO)) if p.is_relative_to(REPO) else str(p)


def request_of(task: str, row: dict, image: bool = False, words: bool = True) -> dict:
    if task == "create":
        if not words and not image:
            raise ValueError("A create with no words needs a picture.")
        return {"kind": "create", "prompt": row["request"] if words else "", **({"image": True} if image else {})}
    return {"kind": "edit", "instruction": row["instruction"], "code": row["a"]["code"]}


def answer_of(task: str, row: dict) -> str:
    return row["code"] if task == "create" else row["b"]["code"]


def build(gkod: Gkod, items: list[Item], shots: dict[str, list[dict]] | None = None, pictures: dict[str, list[dict]] | None = None,
          per_item: dict[str, list[dict]] | None = None, steps: str | None = None, picture_words: bool = True) -> dict[str, Messages]:
    """Messages for every item, keyed by id. `shots` maps a task to its fixed examples (empty for zero-shot).
    `pictures` maps a create item's id to the pictures that go with it (a picture row, zero-shot only). `per_item`
    maps a create item's id to its own examples (found by search, see rag.py), used in place of the fixed ones.
    `steps` words every create as the first turn of that step plan, zero-shot and with no picture."""
    shots = shots or {}
    pictures = pictures or {}
    per_item = per_item or {}
    if pictures and shots:
        raise ValueError("A picture goes with a zero-shot create only.")
    if steps and (shots or pictures or per_item):
        raise ValueError("A step-by-step create is zero-shot, with no picture.")
    for item in items:
        if pictures.get(item.id) and item.task != "create":
            raise ValueError(f"{item.id} is an edit; only a create takes a picture.")
    jobs = [
        {"op": "prompt", "request": request_of(item.task, item.row, image=bool(pictures.get(item.id)), words=picture_words or not pictures.get(item.id)), **({"steps": steps} if steps and item.task == "create" else {})}
        for item in items
    ]
    shot_jobs = {task: [{"op": "prompt", "request": request_of(task, r), "answer": answer_of(task, r)} for r in rows] for task, rows in shots.items()}
    flat = [j for js in shot_jobs.values() for j in js]
    item_jobs = {iid: [{"op": "prompt", "request": request_of("create", r), "answer": answer_of("create", r)} for r in rows] for iid, rows in per_item.items()}
    replies = gkod.run(jobs + flat + [j for js in item_jobs.values() for j in js])
    for reply in replies:
        if "system" not in reply:
            raise RuntimeError(f"gkod batch could not word a prompt: {reply.get('error')}")
    systems = {r["system"] for r in replies}
    if len(systems) != 1:
        raise RuntimeError("the site gave more than one system prompt")
    system = systems.pop()
    shot_turns: dict[str, list[dict]] = {}
    at = len(jobs)
    for task, js in shot_jobs.items():
        turns = []
        for reply in replies[at : at + len(js)]:
            turns += [{"role": "user", "content": reply["user"]}, {"role": "assistant", "content": reply["answer"]}]
        shot_turns[task] = turns
        at += len(js)
    item_turns: dict[str, list[dict]] = {}
    for iid, js in item_jobs.items():
        turns = []
        for reply in replies[at : at + len(js)]:
            turns += [{"role": "user", "content": reply["user"]}, {"role": "assistant", "content": reply["answer"]}]
        item_turns[iid] = turns
        at += len(js)
    out = {}
    for item, reply in zip(items, replies[: len(jobs)]):
        own = item.id in per_item
        ids = tuple(r["id"] for r in (per_item[item.id] if own else shots.get(item.task, [])))
        out[item.id] = Messages(
            system=system,
            turns=[*(item_turns[item.id] if own else shot_turns.get(item.task, [])), {"role": "user", "content": reply["user"]}],
            shots=ids,
            images=tuple(pictures.get(item.id) or ()),
            next=tuple(reply.get("next") or ()),
        )
    return out
