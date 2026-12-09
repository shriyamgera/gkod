"""Fixed subsets of the dev split, for learning curves, and one of the practice requests: a list of prompt ids picked
by a written, seeded rule, saved in ml/bench/subsets/<name>.json with the sha256 of the files the ids were picked from.
There is no subset of the test split, and nothing here opens a test file.

dev-curve (rule v1, seed "dev-curve-v1"), 50 of the 400 dev prompts:

1. Each tier is a quarter of dev, so each gets a quarter of the 50: t1 13, t2 12, t3 12, edit 13. Tiers 2 and 3 get
   12 because 12 splits their 4 and 3 families evenly.
2. Inside a tier, the prompts are sorted by their group, then by sha256("dev-curve-v1:" + id). The group is the family
   for t1, t2 and t3, and (edit kind, the tier of the part edited, family) for edits.
3. From the n prompts of a tier, the ones at places floor((i + 0.5) * n / quota) are taken, for i = 0 .. quota - 1.
   Every group then gets its share of the quota, rounded down or up, and inside a group the seeded order decides.

The first 50 prompts in the benchmark's own order (the earlier plan) had only 5 of tier 2, so a spread is picked
instead. The ids are kept in the benchmark's order (sha256 of the id), the order a row runs them in.

picture-test (rule v1, seed "picture-test-v1"), 50 of the 300 dev create prompts, for engine tests with pictures,
never for picking a checkpoint: only the create prompts that are not in dev-curve (so dev-curve stays clean), t1 17,
t2 16 (4 per family), t3 17, picked inside each tier by the same systematic rule over (family, seeded order).

hidden-families (rule v1, seed "families-v1"), 240 practice create requests, no dev look: 60 each of the 4 training
families the family test leaves out of training (ml/README.md, "The family test"). The 15 training families are put in
the order of sha256(family + "families-v1"), and the first 4 are the hidden ones.

run10-readings and run10-pick (rule v1, no seed), the practice create requests for run 10 (ml/README.md, "Run 10",
items 5 and 6): its readings use the first 200 of the benchmark's own order (places 1 to 200) and its checkpoint is
picked on the next 50 (places 201 to 250), so the two never share a request. A fixed list, not --limit 200, so a row
that stops and resumes still asks exactly those 200.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from gkod_bench.data import Item, load_split, order_key
from gkod_bench.paths import SETS, SETS_HASHES, SUBSETS

SPLITS = ("dev", "practice")

DEV_CURVE_SEED = "dev-curve-v1"
DEV_CURVE_QUOTAS = {"t1": 13, "t2": 12, "t3": 12, "edit": 13}
DEV_CURVE_RULE = (
    "Each tier gets a quarter of the 50: t1 13, t2 12, t3 12, edit 13 (12 splits the 4 and 3 families of tiers 2 and 3 "
    "evenly). Inside a tier the prompts are sorted by group, then by sha256('dev-curve-v1:' + id); the group is the "
    "family for t1, t2 and t3, and (edit kind, tier of the part edited, family) for edits. Of the n prompts of a tier, "
    "the ones at places floor((i + 0.5) * n / quota), i = 0 .. quota - 1, are taken, so every group gets its share of "
    "the quota rounded down or up."
)


PICTURE_TEST_SEED = "picture-test-v1"
PICTURE_TEST_QUOTAS = {"t1": 17, "t2": 16, "t3": 17}
PICTURE_TEST_RULE = (
    "50 dev create prompts that are not in dev-curve, for engine tests with pictures (never for picking a checkpoint): "
    "t1 17, t2 16 (4 per family), t3 17. Inside a tier the create prompts left out of dev-curve are sorted by family, "
    "then by sha256('picture-test-v1:' + id); of the n prompts, the ones at places floor((i + 0.5) * n / quota), "
    "i = 0 .. quota - 1, are taken, so every family gets its share of the quota rounded down or up."
)

HIDDEN_SEED = "families-v1"
HIDDEN_FAMILIES = 4
HIDDEN_EACH = 60
HIDDEN_RULE = (
    "The families of the practice requests (the 15 training families) are sorted by sha256(family + 'families-v1'); the "
    "first 4 are hidden from training in the family test. Of each hidden family's practice requests, the first 60 by "
    "sha256('families-v1:' + id) are taken."
)


RUN10_PLACES = {"run10-readings": (1, 200), "run10-pick": (201, 250)}
RUN10_PICK_PLACES = RUN10_PLACES["run10-pick"]
RUN10_RULE = (
    "The practice create requests at places {first} to {last} (counted from 1) of the benchmark's own order (sha256 of "
    "the id). Run 10's readings use places 1 to 200 (run10-readings) and its checkpoint is picked on places 201 to 250 "
    "(run10-pick), so the checkpoint is never picked on a request it is scored on."
)


class SubsetMismatch(ValueError):
    pass


@dataclass(frozen=True)
class Subset:
    name: str
    split: str
    ids: tuple[str, ...]
    # the sha256 of each split file the ids were picked from
    files: dict

    def record(self) -> dict:
        """What a row saves in its run.json, so summaries and resumes know the prompts without the subset file."""
        return {"name": self.name, "split": self.split, "files": dict(self.files), "ids": list(self.ids)}

    def pick(self, items: list[Item], split: str, files: dict) -> list[Item]:
        """The subset's prompts, in the order given (the benchmark's), after checking they come from the same files."""
        if split != self.split:
            raise SubsetMismatch(f"{self.name} is a subset of the {self.split} split, not {split}.")
        if files != self.files:
            raise SubsetMismatch(f"The {split} files changed since {self.name} was picked ({self.files} then, {files} now). Pick it again.")
        wanted = set(self.ids)
        picked = [i for i in items if i.id in wanted]
        if len(picked) != len(wanted):
            missing = sorted(wanted - {i.id for i in picked})
            raise SubsetMismatch(f"{len(missing)} ids of {self.name} are not in the {split} split: {missing[:5]}")
        return picked


def path_of(name: str, folder: Path = SUBSETS) -> Path:
    if not name or "/" in name or name.startswith("."):
        raise ValueError(f"not a subset name: {name!r}")
    return folder / f"{name}.json"


def load(name: str, folder: Path = SUBSETS) -> Subset:
    path = path_of(name, folder)
    if not path.is_file():
        raise FileNotFoundError(f"There is no subset {name} ({path}).")
    data = json.loads(path.read_text())
    if data.get("name") != name:
        raise SubsetMismatch(f"{path} holds the subset {data.get('name')!r}, not {name!r}.")
    if data.get("split") not in SPLITS:
        raise SubsetMismatch(f"Subsets are of the dev split or the practice requests only; {path} names {data.get('split')!r}.")
    ids = tuple(data["ids"])
    if len(set(ids)) != len(ids):
        raise SubsetMismatch(f"{path} lists an id twice.")
    return Subset(name=name, split=data["split"], ids=ids, files=dict(data["files"]))


def _group(item: Item) -> tuple:
    if item.task == "edit":
        return (item.row["op"]["kind"], item.row.get("source_tier") or "", item.family)
    return (item.family,)


def _key(item_id: str, seed: str) -> str:
    return hashlib.sha256(f"{seed}:{item_id}".encode()).hexdigest()


def spread_pick(items: list[Item], quota: int, seed: str) -> list[Item]:
    """`quota` of the items, spread over their groups by the rule above (systematic picks over the sorted list)."""
    ordered = sorted(items, key=lambda i: (_group(i), _key(i.id, seed)))
    n = len(ordered)
    if quota > n:
        raise ValueError(f"cannot pick {quota} of {n} prompts")
    return [ordered[int((k + 0.5) * n / quota)] for k in range(quota)]


def choose_dev_curve(items: list[Item], quotas: dict = DEV_CURVE_QUOTAS, seed: str = DEV_CURVE_SEED) -> list[str]:
    """The dev-curve ids from the dev split's items, in the benchmark's order."""
    picked: list[Item] = []
    for tier, quota in quotas.items():
        picked += spread_pick([i for i in items if i.tier == tier], quota, seed)
    return [i.id for i in sorted(picked, key=lambda i: order_key(i.id))]


def choose_picture_test(items: list[Item], exclude: set[str], quotas: dict = PICTURE_TEST_QUOTAS, seed: str = PICTURE_TEST_SEED) -> list[str]:
    """The picture-test ids: create prompts not in `exclude` (dev-curve's ids), spread by the rule, in the benchmark's order."""
    picked: list[Item] = []
    for tier, quota in quotas.items():
        picked += spread_pick([i for i in items if i.tier == tier and i.task == "create" and i.id not in exclude], quota, seed)
    return [i.id for i in sorted(picked, key=lambda i: order_key(i.id))]


def family_order(families, seed: str = HIDDEN_SEED) -> list[str]:
    """The families in the family test's fixed order: the hidden ones first, then the ones training adds, in turn."""
    return sorted(set(families), key=lambda f: hashlib.sha256(f"{f}{seed}".encode()).hexdigest())


def choose_hidden_families(items: list[Item], hidden: int = HIDDEN_FAMILIES, each: int = HIDDEN_EACH, seed: str = HIDDEN_SEED) -> list[str]:
    """The hidden-families ids from the practice requests, in the benchmark's order."""
    picked: list[Item] = []
    for family in family_order(i.family for i in items)[:hidden]:
        own = sorted((i for i in items if i.family == family), key=lambda i: _key(i.id, seed))
        if len(own) < each:
            raise ValueError(f"{family} has {len(own)} practice requests, not {each}")
        picked += own[:each]
    return [i.id for i in sorted(picked, key=lambda i: order_key(i.id))]


def choose_run10_pick(items: list[Item], places: tuple[int, int] = RUN10_PICK_PLACES) -> list[str]:
    """The ids at the given places (from 1, both ends kept) of the benchmark's order: run10-pick by default."""
    first, last = places
    ordered = sorted(items, key=lambda item: order_key(item.id))
    if first < 1 or last < first or last > len(ordered):
        raise ValueError(f"places {first} to {last} do not fit {len(ordered)} requests")
    return [i.id for i in ordered[first - 1:last]]


def spread_of(items: list[Item], ids: list[str], tiers=DEV_CURVE_QUOTAS) -> dict:
    """How the picked ids spread over tiers, families and edit kinds (for the file and the printout)."""
    chosen = [i for i in items if i.id in set(ids)]
    out: dict = {}
    for tier in tiers:
        group = [i for i in chosen if i.tier == tier]
        entry = {"prompts": len(group), "families": _count(i.family for i in group)}
        if tier == "edit":
            entry["kinds"] = _count(i.row["op"]["kind"] for i in group)
            entry["tier_of_part"] = _count(i.row.get("source_tier") or "?" for i in group)
        out[tier] = entry
    return out


def _count(values) -> dict:
    counts: dict = {}
    for v in values:
        counts[v] = counts.get(v, 0) + 1
    return dict(sorted(counts.items()))


def make_dev_curve(sets_dir: Path = SETS, hashes: Path = SETS_HASHES) -> dict:
    """The dev-curve file's contents, worked out again from the hash-checked dev files."""
    items, files = load_split("dev", False, sets_dir, hashes)
    ids = choose_dev_curve(items)
    return {
        "name": "dev-curve",
        "split": "dev",
        "rule_version": 1,
        "seed": DEV_CURVE_SEED,
        "rule": DEV_CURVE_RULE,
        "quotas": DEV_CURVE_QUOTAS,
        "files": files,
        "ids": ids,
        "spread": spread_of(items, ids),
    }


def make_picture_test(sets_dir: Path = SETS, hashes: Path = SETS_HASHES, folder: Path = SUBSETS) -> dict:
    """The picture-test file's contents, from the hash-checked dev files, leaving out the committed dev-curve's ids."""
    items, files = load_split("dev", False, sets_dir, hashes)
    curve = load("dev-curve", folder)
    if curve.files != files:
        raise SubsetMismatch(f"dev-curve was picked from other dev files ({curve.files}) than these ({files}).")
    ids = choose_picture_test(items, set(curve.ids))
    return {
        "name": "picture-test",
        "split": "dev",
        "rule_version": 1,
        "seed": PICTURE_TEST_SEED,
        "rule": PICTURE_TEST_RULE,
        "quotas": PICTURE_TEST_QUOTAS,
        "leaves_out": "dev-curve",
        "files": files,
        "ids": ids,
        "spread": spread_of(items, ids, PICTURE_TEST_QUOTAS),
    }


def make_hidden_families() -> dict:
    """The hidden-families file's contents, from the hash-checked practice requests."""
    items, files = load_split("practice")
    ids = choose_hidden_families(items)
    return {
        "name": "hidden-families",
        "split": "practice",
        "rule_version": 1,
        "seed": HIDDEN_SEED,
        "rule": HIDDEN_RULE,
        "family_order": family_order(i.family for i in items),
        "files": files,
        "ids": ids,
        "spread": spread_of(items, ids, ("practice",)),
    }


def make_run10(name: str) -> dict:
    """The run10-readings or run10-pick file's contents, from the hash-checked practice requests."""
    items, files = load_split("practice")
    first, last = RUN10_PLACES[name]
    ids = choose_run10_pick(items, (first, last))
    return {
        "name": name,
        "split": "practice",
        "rule_version": 1,
        "rule": RUN10_RULE.format(first=first, last=last),
        "places": [first, last],
        "files": files,
        "ids": ids,
        "spread": spread_of(items, ids, ("practice",)),
    }


# the subsets that have a rule, and the function that picks each again from its files
RULES = {"dev-curve": make_dev_curve, "picture-test": make_picture_test, "hidden-families": make_hidden_families,
         "run10-readings": lambda: make_run10("run10-readings"), "run10-pick": lambda: make_run10("run10-pick")}
PRACTICE_RULES = ("hidden-families", "run10-readings", "run10-pick")


def write(data: dict, folder: Path = SUBSETS) -> Path:
    path = path_of(data["name"], folder)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1) + "\n")
    return path
