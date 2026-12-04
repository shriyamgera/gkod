"""The frozen sets, as the benchmark reads them. The test split and the real-world set stay closed: nothing here opens
them unless it is called with final=True, which only the final run passes (as --final)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from gkod_bench.paths import EDIT_HASHES, EDIT_SETS, PRACTICE_HASHES, PRACTICE_SETS, REAL_HASHES, REAL_SETS, SETS, SETS_HASHES

FROZEN = "The test split is frozen until the final run. Only the final run passes --final to read it."
REAL_FROZEN = "The real-world set is scored only in the final run. Only the final run passes --final to read it."
# real: 200 Thingiverse parts made by people (gkod_bench/realset.py), create prompts only, tier "real"
# practice: fresh training-family create requests (datagen `sets practice`) the trained model answers for the
# self-check round; open, never used to pick, tier "practice"
# practice-edits: edits of the practice parts (datagen `sets edits`); open, to compare trained models without a dev look
SPLITS = ("dev", "test", "real", "practice", "practice-edits")
REAL_FILE = "real-1/test.jsonl"
PRACTICE_FILE = "practice/create.jsonl"
PRACTICE_EDIT_FILE = "practice/edit.jsonl"
TASKS = ("create", "edit")
TIERS = ("t1", "t2", "t3", "edit", "real", "practice")

# The fixed few-shot examples, all from the train split. For each family (or edit kind), in this order, the first
# row of train/<task>.jsonl that fits: a part with exactly one feature; an edit whose code A is at most 40 lines.
# They are fixed by rule, not picked by how well they work, and their ids go into every few-shot row's record.
FEWSHOT_CREATE_FAMILIES = ("spacer", "plate", "bracket")
FEWSHOT_EDIT_KINDS = ("size", "add", "remove")
FEWSHOT_EDIT_MAX_LINES = 40


class SplitClosed(PermissionError):
    pass


@dataclass(frozen=True)
class Item:
    """One prompt of a split: a part to make (create) or a change to make (edit)."""

    id: str
    task: str
    tier: str
    family: str
    row: dict


def check_open(split: str, final: bool = False) -> None:
    """Refuses the test split without final; refuses anything that is not a benchmark split."""
    if split == "test" and final is not True:
        raise SplitClosed(FROZEN)
    if split == "real" and final is not True:
        raise SplitClosed(REAL_FROZEN)
    if split not in SPLITS:
        raise ValueError(f"The benchmark reads the dev or test split, the real-world set, the practice requests or the practice edits, not {split!r}.")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def frozen_hashes(hashes: Path = SETS_HASHES) -> dict[str, str]:
    out = {}
    for line in hashes.read_text().splitlines():
        if line.strip():
            digest, name = line.split(maxsplit=1)
            out[name.strip()] = digest
    return out


def verify(sets_dir: Path, name: str, hashes: Path = SETS_HASHES) -> str:
    """The file's sha256, after checking it against the frozen list in the repo."""
    want = frozen_hashes(hashes).get(name)
    if want is None:
        raise ValueError(f"{name} is not in {hashes.name}.")
    got = sha256_file(sets_dir / name)
    if got != want:
        raise ValueError(f"{sets_dir / name} has sha256 {got}, not the frozen {want}. The set has changed; make it again.")
    return got


def _read_jsonl(path: Path) -> list[dict]:
    with path.open() as f:
        return [json.loads(line) for line in f if line.strip()]


def order_key(item_id: str) -> str:
    """A fixed order that mixes the tiers, so a run cut short with --limit still covers every tier."""
    return hashlib.sha256(item_id.encode()).hexdigest()


def load_split(split: str, final: bool = False, sets_dir: Path = SETS, hashes: Path = SETS_HASHES, check_hashes: bool = True,
               real_dir: Path | None = None, real_hashes: Path | None = None,
               practice_dir: Path | None = None, practice_hashes: Path | None = None) -> tuple[list[Item], dict]:
    """Every prompt of a split in the fixed order, and the sha256 of each file read. The guard runs before any
    file is touched."""
    check_open(split, final)
    if split == "real":
        # read at call time, so a test can point the module at its own set
        return _load_real(real_dir or REAL_SETS, real_hashes or REAL_HASHES, check_hashes)
    if split == "practice":
        return _load_practice(practice_dir or PRACTICE_SETS, practice_hashes or PRACTICE_HASHES, check_hashes, "create")
    if split == "practice-edits":
        return _load_practice(practice_dir or EDIT_SETS, practice_hashes or EDIT_HASHES, check_hashes, "edit")
    items: list[Item] = []
    files = {}
    for task in TASKS:
        name = f"{split}/{task}.jsonl"
        files[name] = verify(sets_dir, name, hashes) if check_hashes else sha256_file(sets_dir / name)
        for row in _read_jsonl(sets_dir / name):
            if row.get("split") != split:
                raise ValueError(f"{name} holds a row of the {row.get('split')!r} split ({row.get('id')}).")
            items.append(Item(id=row["id"], task=task, tier=row["tier"], family=row["family"], row=row))
    items.sort(key=lambda item: order_key(item.id))
    return items, files


def file_of(split: str, task: str) -> str:
    """The set file a split's prompts of a task come from, as named in its hash list."""
    if split == "real":
        return REAL_FILE
    return PRACTICE_EDIT_FILE if split == "practice-edits" else f"{split}/{task}.jsonl"


def _load_practice(practice_dir: Path, practice_hashes: Path, check_hashes: bool, task: str) -> tuple[list[Item], dict]:
    """The practice requests (create prompts of the training families) or the practice edits (edits of those parts),
    from their own set, checked against its committed hashes."""
    name = PRACTICE_FILE if task == "create" else PRACTICE_EDIT_FILE
    digest = verify(practice_dir, name, practice_hashes) if check_hashes else sha256_file(practice_dir / name)
    items = []
    for row in _read_jsonl(practice_dir / name):
        if row.get("split") != "practice" or row.get("tier") != "practice":
            raise ValueError(f"{name} holds a row that is not a practice request ({row.get('id')}).")
        items.append(Item(id=row["id"], task=task, tier="practice", family=row["family"], row=row))
    items.sort(key=lambda item: order_key(item.id))
    return items, {name: digest}


def _load_real(real_dir: Path, real_hashes: Path, check_hashes: bool) -> tuple[list[Item], dict]:
    """The real-world set: create prompts with no stated facts. Its reference's sha256 is kept under `reference`;
    the scorer reads it from `labels`, as for the generated rows."""
    digest = verify(real_dir, REAL_FILE, real_hashes) if check_hashes else sha256_file(real_dir / REAL_FILE)
    items = []
    for row in _read_jsonl(real_dir / REAL_FILE):
        if row.get("split") != "real" or row.get("task") != "create":
            raise ValueError(f"{REAL_FILE} holds a row that is not a real-world create prompt ({row.get('id')}).")
        row = {**row, "labels": {"stl_sha256": (row.get("reference") or {}).get("stl_sha256")}}
        items.append(Item(id=row["id"], task="create", tier="real", family=row["family"], row=row))
    items.sort(key=lambda item: order_key(item.id))
    return items, {REAL_FILE: digest}


def fewshot(task: str, sets_dir: Path = SETS, hashes: Path = SETS_HASHES, check_hashes: bool = True) -> tuple[list[dict], dict]:
    """The three fixed train examples for a task, and a record of where they came from."""
    name = f"train/{task}.jsonl"
    digest = verify(sets_dir, name, hashes) if check_hashes else sha256_file(sets_dir / name)
    rows = _read_jsonl(sets_dir / name)
    picked = []
    if task == "create":
        for family in FEWSHOT_CREATE_FAMILIES:
            picked.append(next(r for r in rows if r["family"] == family and len(r["tree"]["features"]) == 1))
    elif task == "edit":
        for kind in FEWSHOT_EDIT_KINDS:
            picked.append(next(r for r in rows if r["op"]["kind"] == kind and len(r["a"]["code"].splitlines()) <= FEWSHOT_EDIT_MAX_LINES))
    else:
        raise ValueError(f"unknown task {task!r}")
    for r in picked:
        if r.get("split") != "train":
            raise ValueError(f"few-shot example {r['id']} is not from the train split")
    record = {"file": name, "sha256": digest, "ids": [r["id"] for r in picked], "families": [r["family"] for r in picked]}
    return picked, record
