"""Training rows for mlx-lm, from the frozen v1 train split only.

    ml/.venv/bin/python ml/train/build_rows.py --config ml/configs/run1-insurance.toml [--rows N] [--batch-size N] \
        --out data/train-rows/run1-insurance

Writes three files to --out:

- train.jsonl: one chat row a line, {"messages": [system, user, assistant]}. The system prompt and the user words are
  the site's own, read at run time from app/src/engine/prompts.ts through `gkod batch` (as the benchmark reads them),
  so the wording cannot drift. The assistant answer is the generator's code in one openscad block, the way the site
  reads an answer.
- valid.jsonl: the fixed validation rows (100 train rows no run trains on; never dev rows). No run trains on a row
  made from the same part either: a validation create's part is the source of some train edits, and a validation
  edit's source part is a train create, so those rows are held out of training (the meta lists them).
- meta.json: the row ids in file order with their token counts, the sha256 of every file read, the generator
  commits, the tokenizer, the selection report and every refusal with its reason.

A row is refused when it is not a train row, has no generator provenance or was made by a dirty generator, has a
failed or missing label, has a tree whose hash is in dev, shares text with the site's examples (app/src/examples/
*.scad), or is longer than the token limit (the whole chat, counted with the model's own tokenizer, on the CPU). Any
path under data/sets/v1/test is refused before it is opened.

Run 2 on (optional, from the config):

- `[rows.extra]` sets/hashes: extra train parts (`datagen sets extend`), checked against their committed hashes and
  by every guard above, plus one more: a tree already in the v1 train split is refused. They form `boost:<family>`
  groups, weighted by `[rows.boost]`, and are never validation rows.
- `[rows.wording]` file/hashes: an overlay of everyday requests (`datagen wording`). A training create with an
  overlay line is worded with it; validation rows always keep their v1 words, so validation losses stay comparable.
  An overlay line must be a clean train line for the same tree. A row too long in its everyday words keeps its v1
  words (counted in the meta).
- `[rows.steps]` plan/file/hashes: an overlay of first steps (`datagen steps`). A training create with a line becomes
  two rows: its request answered with the flat sketch (id `<id>#sketch`), and the same turns followed by the next step,
  answered with its own v1 code. The sketch rows come on top of the row count asked for. With `loss = "every answer"`
  a training create stays one row: all its steps in one chat, with the loss on every step's answer (answer_spans), so the
  run has the rows, the share of edits and the updates it would have without steps.

Row order: mlx-lm 0.32.2 sorts rows by `CacheDataset.itemlen`, which for chat rows is the length of the row's dict
(1 key), so every row ties and batches are runs of `batch_size` rows in file order. This file is therefore written in
length buckets one batch long: rows sorted by token count (ties by a seeded hash), cut into batches, and the batches
put in a seeded order. Same inputs, same bytes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

ML = Path(__file__).resolve().parents[1]
if str(ML) not in sys.path:
    sys.path.insert(0, str(ML))

from gkod_bench.data import load_split, sha256_file, verify  # noqa: E402
from gkod_bench.paths import REPO, SETS, SETS_HASHES  # noqa: E402
from gkod_bench.prompts import answer_of, request_of  # noqa: E402

from train.config import canonical_sha256, display, load_config, repo_path  # noqa: E402
from train.selection import fresh_group, group_of, groups_from_config, order_key, pick_rows, pick_valid  # noqa: E402

FORMAT = "gkod-train-rows/1"
EXAMPLES = REPO / "app" / "src" / "examples"
PROMPTS_TS = REPO / "app" / "src" / "engine" / "prompts.ts"
TASKS = ("create", "edit")
GENERATOR = "gkod-datagen"
COMMIT = re.compile(r"^[0-9a-f]{40}$")
# A row shares text with an example when this many lines in a row (blank lines skipped, spaces trimmed) are the same.
# Shorter runs are common generic lines ("}", "difference() {", "/* [Hidden] */"); on 27 Nov no v1 train row shared
# even 4 such lines with any example, and 3-line matches were only braces and "difference() { union() {".
EXAMPLE_WINDOW = 4
# Paths the build reads, by commit, for the meta's builder record.
BUILD_PATHS = ("ml/train", "ml/configs", "ml/bench/gkod_bench", "app/src/engine/prompts.ts", "datagen/src/splits/tokens.ts", "tools/src/batch.ts")

# Refusal reasons, as they appear in meta.json.
NOT_TRAIN = "not a train row"
NO_PROVENANCE = "no generator provenance"
DIRTY = "made by a dirty generator"
LABEL_MISSING = "a label is missing"
LABEL_FAILED = "a failed label"
NO_TREE = "no tree hash"
DEV_TREE = "its tree is in dev"
EXAMPLE_TEXT = "text from the site's examples"
TOO_LONG = "over the token limit"
REPEAT = "its tree is already in the v1 train split"
NOT_PRACTICE = "not a practice request"

# Step plans of `[rows.steps]`, and what a sketch row's id adds to its part's id.
# A plan's steps before the whole part, as the overlay names them.
STEP_PLANS = {"sketch": ("sketch",), "body": ("sketch", "body")}
SKETCH_SUFFIX = "#sketch"
# Which answers of a step-by-step row are learned: the last one (each step needs a row of its own), or every one.
LAST_ANSWER, EVERY_ANSWER = "last answer", "every answer"


class TestSplitRefused(PermissionError):
    pass


def test_dirs(sets_dir: Path) -> list[Path]:
    return [(Path(sets_dir) / "test").resolve(), (SETS / "test").resolve()]


def refuse_test_path(path: Path, sets_dir: Path = SETS) -> None:
    """Refuses any path under a test split folder, before anything opens it: data/sets/v1/test, <sets>/test, and
    any folder named `test` next to a `train` or `dev` folder. Links are followed first."""
    resolved = Path(path).resolve()
    for folder in test_dirs(sets_dir):
        if resolved == folder or resolved.is_relative_to(folder):
            raise TestSplitRefused(f"{path} is under the test split ({display(folder)}). Training never reads it.")
    for folder in (resolved, *resolved.parents):
        if folder.name == "test" and ((folder.parent / "train").is_dir() or (folder.parent / "dev").is_dir()):
            raise TestSplitRefused(f"{path} is under a test split folder ({display(folder)}). Training never reads it.")


# The guards


def provenance_problem(gen) -> str | None:
    if not isinstance(gen, dict) or gen.get("name") != GENERATOR or not isinstance(gen.get("commit"), str) or not COMMIT.match(gen["commit"]):
        return NO_PROVENANCE
    if gen.get("dirty") is not False:
        return DIRTY
    return None


REQUIRED_LABELS = {
    "create": (("compile", "ok"), ("checks", "ok"), ("params_ok",), ("facts_ok",)),
    "edit": (("compile", "ok"), ("checks", "ok"), ("params_ok",), ("facts_ok",), ("a_compile_ok",), ("sizes_ok",)),
}


def _failed_anywhere(value) -> bool:
    """Any `ok` or `..._ok` key under the labels that is not true."""
    if isinstance(value, dict):
        for key, inner in value.items():
            if (key == "ok" or key.endswith("_ok")) and isinstance(inner, bool) and inner is not True:
                return True
            if _failed_anywhere(inner):
                return True
    elif isinstance(value, list):
        return any(_failed_anywhere(v) for v in value)
    return False


def label_problem(task: str, labels) -> str | None:
    if not isinstance(labels, dict):
        return LABEL_MISSING
    for path in REQUIRED_LABELS[task]:
        value = labels
        for key in path:
            value = value.get(key) if isinstance(value, dict) else None
        if value is None:
            return LABEL_MISSING
        if value is not True:
            return LABEL_FAILED
    return LABEL_FAILED if _failed_anywhere(labels) else None


def trees_of(task: str, row: dict) -> list:
    if task == "create":
        return [row.get("tree_sha256")]
    return [(row.get("a") or {}).get("tree_sha256"), (row.get("b") or {}).get("tree_sha256")]


def row_problem(task: str, row: dict, dev_trees: set[str], split: str = "train") -> str | None:
    """Why a train row (or, with split="practice", a self-check row) cannot be a training row, or None. The token
    limit and the example text are checked after the row is worded."""
    if row.get("split") != split or (task == "edit" and row.get("source_tier") != "train"):
        return NOT_TRAIN if split == "train" else NOT_PRACTICE
    gens = [row.get("generator")] + ([(row.get("source") or {}).get("generator")] if task == "edit" else [])
    for gen in gens:
        if problem := provenance_problem(gen):
            return problem
    if problem := label_problem(task, row.get("labels")):
        return problem
    trees = trees_of(task, row)
    if any(not isinstance(t, str) or not t for t in trees):
        return NO_TREE
    if any(t in dev_trees for t in trees):
        return DEV_TREE
    return None


def _lines(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip()]


def example_windows(examples_dir: Path = EXAMPLES) -> tuple[set[tuple[str, ...]], dict[str, str]]:
    """Every run of EXAMPLE_WINDOW lines in the site's example files (a shorter file counts whole), and each file's
    sha256."""
    windows: set[tuple[str, ...]] = set()
    files = {}
    for path in sorted(Path(examples_dir).glob("*.scad")):
        text = path.read_text()
        files[path.name] = hashlib.sha256(text.encode()).hexdigest()
        lines = _lines(text)
        if 0 < len(lines) < EXAMPLE_WINDOW:
            windows.add(tuple(lines))
        for i in range(len(lines) - EXAMPLE_WINDOW + 1):
            windows.add(tuple(lines[i : i + EXAMPLE_WINDOW]))
    if not files:
        raise FileNotFoundError(f"no example files in {examples_dir}; the example check needs them")
    return windows, files


def shares_example_text(text: str, windows: set[tuple[str, ...]]) -> bool:
    lines = _lines(text)
    for size in {len(w) for w in windows}:
        for i in range(len(lines) - size + 1):
            if tuple(lines[i : i + size]) in windows:
                return True
    return False


# Words and tokens


def word_rows(gkod, items: list[tuple[str, dict]]) -> tuple[str, list[tuple[str, str]]]:
    """The site's system prompt, and the user words and the fenced answer for each row, from `gkod batch`."""
    jobs = [{"op": "prompt", "request": request_of(task, row), "answer": answer_of(task, row)} for task, row in items]
    replies = gkod.run(jobs)
    systems = set()
    out = []
    for (task, row), reply in zip(items, replies):
        if "system" not in reply or "answer" not in reply:
            raise RuntimeError(f"gkod batch could not word {row.get('id')}: {reply.get('error')}")
        systems.add(reply["system"])
        out.append((reply["user"], reply["answer"]))
    if len(systems) > 1:
        raise RuntimeError("the site gave more than one system prompt")
    return (systems.pop() if systems else ""), out


def chat(system: str, user: str, answer: str) -> list[dict]:
    return [{"role": "system", "content": system}, {"role": "user", "content": user}, {"role": "assistant", "content": answer}]


def count_tokens(tokenizer, messages: list[dict]) -> tuple[int, int]:
    """(prompt tokens, all tokens) exactly as mlx-lm 0.32.2's ChatDataset.process with mask_prompt counts them: the
    whole chat through the chat template, and the chat without the answer plus the assistant opening."""
    total = len(tokenizer.apply_chat_template(messages, tools=None, return_dict=False))
    prompt = len(tokenizer.apply_chat_template(messages[:-1], tools=None, add_generation_prompt=True, return_dict=False))
    return prompt, total


def answer_spans(tokenizer, messages: list[dict]) -> list[list[int]]:
    """Where each of the chat's answers is, as [first token, last token] counted from 0: from the token after the assistant
    opening to the answer's end token and the newline after it. For a chat with one answer it is mlx-lm's own masked
    prompt: [prompt tokens, all tokens - 1]."""

    def tokens(part: list[dict], opening: bool = False) -> list[int]:
        return list(tokenizer.apply_chat_template(part, tools=None, return_dict=False, **({"add_generation_prompt": True} if opening else {})))

    whole, spans = tokens(messages), []
    for k, message in enumerate(messages):
        if message["role"] != "assistant":
            continue
        before, after = tokens(messages[:k], opening=True), tokens(messages[: k + 1])
        # a template that writes an earlier turn another way than the last one would put the loss on the wrong tokens
        if whole[: len(after)] != after or after[: len(before)] != before:
            raise ValueError("the chat template does not write an answer the same way in the middle of a chat as at its end")
        spans.append([len(before), len(after) - 1])
    return spans


def load_tokenizer(model_dir: Path):
    """The model's tokenizer as mlx-lm loads it for training (no weights are read)."""
    from mlx_lm.utils import load_tokenizer as mlx_load_tokenizer

    return mlx_load_tokenizer(Path(model_dir))


def tokenizer_record(model_dir: Path) -> dict:
    record = {"model": Path(model_dir).name}
    for name in ("tokenizer.json", "tokenizer_config.json", "vocab.json", "merges.txt"):
        path = Path(model_dir) / name
        if path.is_file():
            record[name] = sha256_file(path)
    return record


# Order


def padded(length: int, max_seq_length: int) -> int:
    """The width mlx-lm pads a batch to: one more than the next multiple of 32, at most max_seq_length."""
    return min(1 + 32 * ((length + 31) // 32), max_seq_length)


def bucket_order(ids: list[str], lengths: dict[str, int], batch_size: int, salt: str, longest_first: bool = False) -> list[str]:
    """Rows sorted by length (ties by sha256(id + salt)), cut into batches of batch_size, the batches in a seeded
    order (or longest first, for the memory probe)."""
    rows = sorted(ids, key=lambda i: (lengths[i], order_key(i, salt)))
    batches = [rows[i : i + batch_size] for i in range(0, len(rows), batch_size)]
    if longest_first:
        batches.sort(key=lambda b: (-max(lengths[i] for i in b), order_key("|".join(b), salt)))
    else:
        batches.sort(key=lambda b: order_key("|".join(b), salt))
    return [i for b in batches for i in b]


def token_summary(ids: list[str], tokens: dict[str, tuple[int, int]], batch_size: int, max_seq_length: int) -> dict:
    prompt = sum(tokens[i][0] for i in ids)
    total = sum(tokens[i][1] for i in ids)
    batches = [ids[k : k + batch_size] for k in range(0, len(ids), batch_size)]
    padded_total = sum(len(b) * padded(max(tokens[i][1] for i in b), max_seq_length) for b in batches)
    return {
        "prompt": prompt,
        "answer": total - prompt,
        "total": total,
        "longest": max((tokens[i][1] for i in ids), default=0),
        "padded_total": padded_total,
        "batches": len(batches),
    }


def part_of(task: str, row: dict) -> str:
    """The part a row is about: a create's own id, or the id of the train create an edit was made from."""
    return row["id"] if task == "create" else (row.get("source") or {}).get("id") or row["id"]


def package_versions() -> dict:
    """The versions of the packages that render the chat template and count the tokens."""
    from importlib import metadata

    out = {"python": sys.version.split()[0]}
    for name in ("transformers", "tokenizers", "jinja2", "mlx-lm"):
        try:
            out[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            out[name] = None
    return out


def git_commit(paths: tuple[str, ...] = BUILD_PATHS) -> str:
    try:
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True, timeout=10).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--", *paths], cwd=REPO, capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return f"{head}{' (uncommitted changes)' if dirty else ''}" if head else "unknown"


# The build


def read_train(sets_dir: Path, hashes: Path, check_hashes: bool) -> tuple[list[tuple[str, dict]], dict[str, str]]:
    items: list[tuple[str, dict]] = []
    files = {}
    for task in TASKS:
        name = f"train/{task}.jsonl"
        path = Path(sets_dir) / name
        refuse_test_path(path, sets_dir)
        files[name] = verify(Path(sets_dir), name, hashes) if check_hashes else sha256_file(path)
        with path.open() as f:
            items += [(task, json.loads(line)) for line in f if line.strip()]
    return items, files


def read_dev_trees(sets_dir: Path, hashes: Path, check_hashes: bool) -> tuple[set[str], dict[str, str]]:
    for task in TASKS:
        refuse_test_path(Path(sets_dir) / f"dev/{task}.jsonl", sets_dir)
    items, files = load_split("dev", sets_dir=Path(sets_dir), hashes=hashes, check_hashes=check_hashes)
    trees = set()
    for item in items:
        trees.update(t for t in trees_of(item.task, item.row) if t)
    return trees, files


def read_extra(rows_cfg: dict, sets_dir: Path) -> tuple[list[tuple[str, dict]], dict[str, str]]:
    """Extra train parts from `[rows.extra]`, checked against their own committed hashes."""
    extra = rows_cfg.get("extra")
    if not extra:
        return [], {}
    folder, hashes = repo_path(extra["sets"]), repo_path(extra["hashes"])
    path = folder / "train" / "create.jsonl"
    refuse_test_path(path, sets_dir)
    files = {f"{display(folder)}/train/create.jsonl": verify(folder, "train/create.jsonl", hashes)}
    with path.open() as f:
        return [("create", json.loads(line)) for line in f if line.strip()], files


def read_fresh_edits(rows_cfg: dict, sets_dir: Path) -> tuple[list[tuple[str, dict]], dict[str, str]]:
    """More train edits from `[rows.edit_set]` (datagen `sets edits`), checked against their own committed hashes."""
    cfg = rows_cfg.get("edit_set")
    if bool(cfg) != bool(rows_cfg.get("fresh")):
        raise ValueError("[rows.edit_set] (the file) and [rows.fresh] (how many of each kind) go together")
    if not cfg:
        return [], {}
    folder, hashes = repo_path(cfg["sets"]), repo_path(cfg["hashes"])
    path = folder / "train" / "edit.jsonl"
    refuse_test_path(path, sets_dir)
    files = {f"{display(folder)}/train/edit.jsonl": verify(folder, "train/edit.jsonl", hashes)}
    with path.open() as f:
        return [("edit", json.loads(line)) for line in f if line.strip()], files


def pass_problem(record: dict | None, item_id: str, practice_sha: str) -> str | None:
    """Why a practice answer is not a verified answer, or None. Verified means our scorer called it the right part."""
    if record is None:
        return "no answer"
    if record.get("id") != item_id or record.get("split") != "practice" or record.get("data_sha256") != practice_sha:
        return "not this practice request"
    if record.get("status") != "done" or record.get("engine_error"):
        return "no finished answer"
    scores = record.get("scores")
    if not isinstance(scores, dict) or scores.get("right_part") is not True:
        return "not the right part"
    if not isinstance(record.get("code"), str) or not record["code"].strip():
        return "no code"
    return None


def read_selfcheck(config: dict, sets_dir: Path) -> tuple[list[tuple[str, dict]], dict[str, str], dict[str, str], dict | None]:
    """The self-check round's rows from `[selfcheck]`: every practice request once, with the first verified answer
    among the passes (in the order given), or with the generator's own code when no pass has one. A pass must be a
    finished practice row of the pinned adapter on this very practice file."""
    cfg = config.get("selfcheck")
    if not cfg:
        return [], {}, {}, None
    folder, hashes = repo_path(cfg["sets"]), repo_path(cfg["hashes"])
    path = folder / "practice" / "create.jsonl"
    refuse_test_path(path, sets_dir)
    practice_sha = verify(folder, "practice/create.jsonl", hashes)
    with path.open() as f:
        practice = [json.loads(line) for line in f if line.strip()]
    answers = repo_path(cfg["answers"])
    passes = list(cfg["passes"])
    if not passes:
        raise ValueError("[selfcheck] passes is empty")
    files = {f"{display(folder)}/practice/create.jsonl": practice_sha}
    records: dict[str, dict[str, dict]] = {}
    for name in passes:
        # the benchmark's layout: <results>/<row>/<split>/run.json, and the answers in <results>/raw/<row>/<split>/
        row_dir = answers / "raw" / name / "practice"
        refuse_test_path(row_dir, sets_dir)
        run_file = answers / name / "practice" / "run.json"
        if not run_file.is_file():
            raise ValueError(f"the practice pass {name} has no run.json in {display(answers)}")
        run = json.loads(run_file.read_text())
        settings = run.get("engine") or {}
        if settings.get("engine") != "local" or settings.get("adapter_sha256") != cfg["adapter_sha256"]:
            raise ValueError(f"the practice pass {name} is not the pinned adapter's (adapter sha256 {settings.get('adapter_sha256')})")
        if ((run.get("data") or {}).get("files") or {}).get("practice/create.jsonl") != practice_sha:
            raise ValueError(f"the practice pass {name} answered another practice file")
        files[f"{display(run_file)}"] = sha256_file(run_file)
        records[name] = {}
        for item in practice:
            p = row_dir / f"{item['id']}.json"
            records[name][item["id"]] = json.loads(p.read_text()) if p.is_file() else None
        missing = sum(1 for r in records[name].values() if r is None)
        if missing:
            raise ValueError(f"the practice pass {name} has no answer for {missing} of {len(practice)} requests; finish it first")
    out: list[tuple[str, dict]] = []
    kinds: dict[str, str] = {}
    by_pass = {name: 0 for name in passes}
    first_from = {name: 0 for name in passes}
    why_not: dict[str, int] = {}
    for item in practice:
        chosen = None
        for name in passes:
            problem = pass_problem(records[name][item["id"]], item["id"], practice_sha)
            if problem is None:
                by_pass[name] += 1
                chosen = chosen or name
            elif name == passes[0]:
                why_not[problem] = why_not.get(problem, 0) + 1
        if chosen:
            first_from[chosen] += 1
            out.append(("create", {**item, "code": records[chosen][item["id"]]["code"], "selfcheck": {"kind": "verified", "pass": chosen}}))
            kinds[item["id"]] = "verified"
        else:
            out.append(("create", {**item, "selfcheck": {"kind": "generator"}}))
            kinds[item["id"]] = "generator"
    report = {
        "practice_rows": len(practice),
        "passes": passes,
        "adapter_sha256": cfg["adapter_sha256"],
        "verified_in_pass": by_pass,
        "verified_taken_from": first_from,
        "verified": sum(1 for k in kinds.values() if k == "verified"),
        "generator": sum(1 for k in kinds.values() if k == "generator"),
        "first_pass_misses": dict(sorted(why_not.items())),
    }
    return out, kinds, files, report


def read_wording(rows_cfg: dict, sets_dir: Path) -> tuple[dict[str, dict], dict[str, str]]:
    """The everyday wording overlay from `[rows.wording]`, by row id, checked against its committed hashes."""
    wording = rows_cfg.get("wording")
    if not wording:
        return {}, {}
    path, hashes = repo_path(wording["file"]), repo_path(wording["hashes"])
    refuse_test_path(path, sets_dir)
    files = {display(path): verify(path.parent, path.name, hashes)}
    overlay = {}
    with path.open() as f:
        for line in f:
            if line.strip():
                o = json.loads(line)
                if o.get("id") in overlay:
                    raise ValueError(f"the wording overlay has {o.get('id')} twice")
                overlay[o["id"]] = o
    return overlay, files


def read_plans(rows_cfg: dict, sets_dir: Path) -> tuple[dict[str, dict], dict[str, str]]:
    """The Plan-first overlay from `[rows.plan]` (datagen `plans`), by row id, checked against its committed hashes."""
    plans = rows_cfg.get("plan")
    if not plans:
        return {}, {}
    path, hashes = repo_path(plans["file"]), repo_path(plans["hashes"])
    refuse_test_path(path, sets_dir)
    files = {display(path): verify(path.parent, path.name, hashes)}
    overlay = {}
    with path.open() as f:
        for line in f:
            if line.strip():
                o = json.loads(line)
                if o.get("id") in overlay:
                    raise ValueError(f"the plan overlay has {o.get('id')} twice")
                overlay[o["id"]] = o
    return overlay, files


def plan_problem(o: dict, row: dict) -> str | None:
    """Why a plan line cannot give this row its answer, or None. The planned code must be the row's own code with
    exactly two plan comment lines under the title line, nothing else changed."""
    if o.get("split") != "train":
        return "the plan line is not a train line"
    if provenance_problem(o.get("generator")):
        return "the plan line has no clean generator provenance"
    if o.get("tree_sha256") != row.get("tree_sha256"):
        return "the plan line is for another tree"
    code = o.get("code")
    lines = code.split("\n") if isinstance(code, str) else []
    if len(lines) < 3 or not lines[1].startswith("// Plan: ") or not lines[2].startswith("// Sizes the request leaves open: "):
        return "the plan line has no plan under the title"
    if "\n".join(lines[:1] + lines[3:]) != row.get("code"):
        return "the plan line changes more than the plan comments"
    return None


def read_steps(rows_cfg: dict, sets_dir: Path) -> tuple[dict[str, dict], dict[str, str]]:
    """The step-by-step overlay from `[rows.steps]` (datagen `steps`), by row id, checked against its committed hashes."""
    steps = rows_cfg.get("steps")
    if not steps:
        return {}, {}
    if steps.get("plan") not in STEP_PLANS:
        raise ValueError(f"[rows.steps] plan must be one of {', '.join(STEP_PLANS)}")
    if steps.get("loss", LAST_ANSWER) not in (LAST_ANSWER, EVERY_ANSWER):
        raise ValueError(f"[rows.steps] loss must be {LAST_ANSWER!r} or {EVERY_ANSWER!r}")
    if len(STEP_PLANS[steps["plan"]]) > 1 and steps.get("loss", LAST_ANSWER) == LAST_ANSWER:
        raise ValueError(f"[rows.steps] plan {steps['plan']} needs loss = {EVERY_ANSWER!r}: a row for each of its steps is not built")
    path, hashes = repo_path(steps["file"]), repo_path(steps["hashes"])
    refuse_test_path(path, sets_dir)
    files = {display(path): verify(path.parent, path.name, hashes)}
    overlay = {}
    with path.open() as f:
        for line in f:
            if line.strip():
                o = json.loads(line)
                if o.get("id") in overlay:
                    raise ValueError(f"the steps overlay has {o.get('id')} twice")
                overlay[o["id"]] = o
    return overlay, files


SIZE_LINE = re.compile(r"^[A-Za-z_]\w* = -?[\d.]+; // \[")


def steps_problem(o: dict, row: dict, plan: str = "sketch") -> str | None:
    """Why a steps line cannot give this row its early steps, or None. Every size in the sketch and in the main body
    must be a line of the row's own code."""
    if o.get("split") != "train":
        return "the steps line is not a train line"
    if provenance_problem(o.get("generator")):
        return "the steps line has no clean generator provenance"
    if o.get("tree_sha256") != row.get("tree_sha256"):
        return "the steps line is for another tree"
    sketch = o.get("sketch")
    sizes = [line for line in sketch.split("\n") if SIZE_LINE.match(line)] if isinstance(sketch, str) else []
    if not sizes or "linear_extrude(1) " not in sketch:
        return "the steps line has no sketch"
    if not set(sizes) <= set(row["code"].split("\n")):
        return "the sketch has a size the part does not have"
    if "body" in STEP_PLANS[plan]:
        body = o.get("body")
        sizes = [line for line in body.split("\n") if SIZE_LINE.match(line)] if isinstance(body, str) else []
        if not sizes or "\nmodule " not in body:
            return "the steps line has no main body"
        if not set(sizes) <= set(row["code"].split("\n")):
            return "the main body has a size the part does not have"
    return None


def overlay_problem(o: dict, row: dict) -> str | None:
    """Why an overlay line cannot word this row, or None."""
    if o.get("split") != "train" or o.get("pieces") != "train":
        return "the overlay line is not a train line with train pieces"
    if provenance_problem(o.get("generator")):
        return "the overlay line has no clean generator provenance"
    if o.get("tree_sha256") != row.get("tree_sha256"):
        return "the overlay line is for another tree"
    if not isinstance(o.get("request"), str) or not o["request"].strip():
        return "the overlay line has no request"
    return None


def build(
    config: dict,
    rows: int,
    out: Path,
    batch_size: int,
    *,
    tokenizer,
    gkod,
    sets_dir: Path = SETS,
    hashes: Path = SETS_HASHES,
    examples_dir: Path = EXAMPLES,
    check_hashes: bool = True,
    longest_first: bool = False,
    tokenizer_info: dict | None = None,
    log=print,
) -> dict:
    out = Path(out)
    refuse_test_path(out, sets_dir)
    if out.resolve().is_relative_to(Path(sets_dir).resolve()):
        raise ValueError(f"--out must not be inside the frozen sets ({display(Path(sets_dir))})")
    train_cfg = config.get("train", {})
    rows_cfg = config.get("rows", {})
    valid_cfg = config.get("valid", {})
    effective = int(train_cfg.get("effective_batch", 8))
    max_tokens = int(rows_cfg.get("max_tokens", 2048))
    max_seq_length = int(train_cfg.get("max_seq_length", 2048))
    if max_tokens > max_seq_length:
        raise ValueError(f"rows.max_tokens ({max_tokens}) is over train.max_seq_length ({max_seq_length}); mlx-lm would cut such rows")
    if batch_size < 1 or effective % batch_size:
        raise ValueError(f"--batch-size must divide the effective batch ({effective})")
    salt = rows_cfg.get("salt")
    if not salt or not valid_cfg.get("salt"):
        raise ValueError("the config needs rows.salt and valid.salt")

    items, train_files = read_train(sets_dir, hashes, check_hashes)
    v1_trees = {row.get("tree_sha256") for task, row in items if task == "create"} | {
        (row.get(side) or {}).get("tree_sha256") for task, row in items if task == "edit" for side in ("a", "b")
    }
    extra_items, extra_files = read_extra(rows_cfg, sets_dir)
    extra_ids = {row.get("id") for _, row in extra_items}
    selfcheck_items, selfcheck_kinds, selfcheck_files, selfcheck_report = read_selfcheck(config, sets_dir)
    # a practice tree is never one the model trained on before (datagen `sets practice` keeps clear of v1 and v1-ext)
    seen_trees = v1_trees | {row.get("tree_sha256") for _, row in extra_items}
    fresh_items, fresh_files = read_fresh_edits(rows_cfg, sets_dir)
    fresh_ids = {row.get("id") for _, row in fresh_items}
    items = items + extra_items + selfcheck_items + fresh_items
    overlay, wording_files = read_wording(rows_cfg, sets_dir)
    plans, plan_files = read_plans(rows_cfg, sets_dir)
    steps, steps_files = read_steps(rows_cfg, sets_dir)
    if steps and (overlay or plans):
        raise ValueError("[rows.steps] with [rows.wording] or [rows.plan] is not built yet")
    if overlay and plans:
        raise ValueError("[rows.wording] and [rows.plan] together are not built yet: everyday words over a planned answer need their own check")
    ids = [row.get("id") for _, row in items]
    if len(set(ids)) != len(ids) or not all(isinstance(i, str) and i for i in ids):
        raise ValueError("the train split has missing or repeated row ids")
    dev_trees, dev_files = read_dev_trees(sets_dir, hashes, check_hashes)
    windows, example_files = example_windows(examples_dir)
    log(f"read {len(items)} train rows and {len(dev_trees)} dev trees")

    refused: dict[str, list[str]] = {}
    kept: list[tuple[str, dict]] = []
    for task, row in items:
        if problem := row_problem(task, row, dev_trees, "practice" if row["id"] in selfcheck_kinds else "train"):
            refused.setdefault(problem, []).append(row["id"])
        elif row["id"] in extra_ids and row.get("tree_sha256") in v1_trees:
            refused.setdefault(REPEAT, []).append(row["id"])
        elif row["id"] in selfcheck_kinds and row.get("tree_sha256") in seen_trees:
            refused.setdefault(REPEAT, []).append(row["id"])
        elif row["id"] in fresh_ids and row["b"]["tree_sha256"] in seen_trees:
            refused.setdefault(REPEAT, []).append(row["id"])
        else:
            kept.append((task, row))

    system, worded = word_rows(gkod, kept)
    messages: dict[str, list[dict]] = {}
    tokens: dict[str, tuple[int, int]] = {}
    groups: dict[str, str] = {}
    for (task, row), (user, answer) in zip(kept, worded):
        rid = row["id"]
        if shares_example_text(user, windows) or shares_example_text(answer, windows):
            refused.setdefault(EXAMPLE_TEXT, []).append(rid)
            continue
        msgs = chat(system, user, answer)
        prompt, total = count_tokens(tokenizer, msgs)
        if total > max_tokens:
            refused.setdefault(TOO_LONG, []).append(rid)
            continue
        messages[rid] = msgs
        tokens[rid] = (prompt, total)
        if rid in selfcheck_kinds:
            groups[rid] = f"selfcheck:{selfcheck_kinds[rid]}"
        elif rid in extra_ids:
            groups[rid] = f"boost:{row['family']}"
        elif rid in fresh_ids:
            groups[rid] = fresh_group(row, rows_cfg.get("fresh", {}))
        else:
            groups[rid] = group_of(task, row)
    log(f"{len(messages)} rows pass every check; refused: " + (", ".join(f"{k} {len(v)}" for k, v in sorted(refused.items())) or "none"))

    candidates: dict[str, list[str]] = {}
    for rid, group in groups.items():
        candidates.setdefault(group, []).append(rid)
    valid_ids = pick_valid(candidates, int(valid_cfg.get("create", 75)), int(valid_cfg.get("edit", 25)), valid_cfg["salt"])
    taken = set(valid_ids)
    # rows made from a validation row's part would be near copies of it in training (an edit's code A is its source
    # part's code), so they are held out too
    parts = {row["id"]: part_of(task, row) for task, row in kept if row["id"] in messages}
    valid_parts = {parts[i] for i in valid_ids}
    held_out = sorted(i for i in messages if i not in taken and parts[i] in valid_parts)
    blocked = taken | set(held_out)
    open_rows = {g: [i for i in v if i not in blocked] for g, v in candidates.items()}
    families = sorted({g.split(":", 1)[1] for g in candidates if g.startswith("create:")})
    weighted = groups_from_config(rows_cfg, families)
    train_ids, report = pick_rows(open_rows, weighted, rows, salt, effective)
    if taken & set(train_ids) or valid_parts & {parts[i] for i in train_ids}:
        raise AssertionError("a validation row, or a row made from its part, was picked for training")

    # everyday words for the training creates that have them (never for validation rows)
    by_id = {row["id"]: (task, row) for task, row in kept}
    everyday, overlay_refused, too_long_everyday = [], {}, []
    wanted = [i for i in train_ids if i in overlay and by_id[i][0] == "create"]
    for i in wanted:
        if problem := overlay_problem(overlay[i], by_id[i][1]):
            overlay_refused.setdefault(problem, []).append(i)
    wanted = [i for i in wanted if not any(i in v for v in overlay_refused.values())]
    if wanted:
        _, reworded = word_rows(gkod, [("create", {**by_id[i][1], "request": overlay[i]["request"]}) for i in wanted])
        for i, (user, answer) in zip(wanted, reworded):
            if shares_example_text(user, windows):
                overlay_refused.setdefault(EXAMPLE_TEXT, []).append(i)
                continue
            msgs = chat(system, user, answer)
            prompt, total = count_tokens(tokenizer, msgs)
            if total > max_tokens:
                too_long_everyday.append(i)
                continue
            messages[i] = msgs
            tokens[i] = (prompt, total)
            everyday.append(i)
    if overlay_refused:
        log("everyday words not used: " + ", ".join(f"{k} {len(v)}" for k, v in sorted(overlay_refused.items())))

    # Plan-first answers for the training creates (never for validation rows, which keep their v1 answers)
    planned, plan_refused, too_long_plan = [], {}, []
    wanted = [i for i in train_ids if i in plans and by_id[i][0] == "create"]
    for i in wanted:
        if problem := plan_problem(plans[i], by_id[i][1]):
            plan_refused.setdefault(problem, []).append(i)
    wanted = [i for i in wanted if not any(i in v for v in plan_refused.values())]
    if wanted:
        _, reworded = word_rows(gkod, [("create", {**by_id[i][1], "code": plans[i]["code"]}) for i in wanted])
        for i, (user, answer) in zip(wanted, reworded):
            msgs = chat(system, user, answer)
            prompt, total = count_tokens(tokenizer, msgs)
            if total > max_tokens:
                too_long_plan.append(i)
                continue
            messages[i] = msgs
            tokens[i] = (prompt, total)
            planned.append(i)
    if plan_refused:
        log("plans not used: " + ", ".join(f"{k} {len(v)}" for k, v in sorted(plan_refused.items())))

    # Step-by-step creates (never for validation rows, which keep their v1 answers). With the loss on the last answer,
    # each becomes two rows: the request in the first step's words, answered with the flat sketch; and the same turns,
    # then the next step's words, answered with the row's own v1 code. mlx-lm takes the loss on a row's last answer only,
    # so each step is learned once. With the loss on every answer, each stays one row that has all its steps.
    stepped, steps_refused, too_long_steps, sketch_ids = [], {}, [], []
    step_plan = rows_cfg["steps"]["plan"] if steps else None
    every_answer = bool(steps) and rows_cfg["steps"].get("loss", LAST_ANSWER) == EVERY_ANSWER
    wanted = [i for i in train_ids if i in steps and by_id[i][0] == "create"]
    for i in wanted:
        if problem := steps_problem(steps[i], by_id[i][1], step_plan):
            steps_refused.setdefault(problem, []).append(i)
    wanted = [i for i in wanted if not any(i in v for v in steps_refused.values())]
    if wanted:
        early = STEP_PLANS[step_plan]
        replies = gkod.run([{"op": "prompt", "request": request_of("create", by_id[i][1]), "answer": steps[i][step], "steps": step_plan} for i in wanted for step in early])
        for n, i in enumerate(wanted):
            mine = replies[n * len(early) : (n + 1) * len(early)]
            later = mine[0].get("next") or []
            if len(later) != len(early):
                raise RuntimeError(f"gkod batch could not word the steps of {i}: {mine[0].get('error')}")
            if any(shares_example_text(reply["answer"], windows) for reply in mine):
                steps_refused.setdefault(EXAMPLE_TEXT, []).append(i)
                continue
            first = chat(system, mine[0]["user"], mine[0]["answer"])
            whole = list(first)
            for k, words in enumerate(later):
                whole += [{"role": "user", "content": words}, {"role": "assistant", "content": mine[k + 1]["answer"]} if k + 1 < len(early) else messages[i][-1]]
            if every_answer:
                spans, (_, total) = answer_spans(tokenizer, whole), count_tokens(tokenizer, whole)
                if total > max_tokens:
                    too_long_steps.append(i)
                    continue
                messages[i] = whole
                tokens[i] = (total - sum(b - a + 1 for a, b in spans), total)
                stepped.append(i)
                continue
            sizes = count_tokens(tokenizer, first), count_tokens(tokenizer, whole)
            if max(total for _, total in sizes) > max_tokens:
                too_long_steps.append(i)
                continue
            sketch_id = f"{i}{SKETCH_SUFFIX}"
            messages[sketch_id], messages[i] = first, whole
            tokens[sketch_id], tokens[i] = sizes
            groups[sketch_id] = f"sketch:{by_id[i][1]['family']}"
            stepped.append(i)
            sketch_ids.append(sketch_id)
        # whole updates only: a few sketch rows are left out, the last ones by the run's own seeded order
        sketch_ids = sorted(sketch_ids, key=lambda i: order_key(i, salt))[: len(sketch_ids) // effective * effective]
        train_ids = [*train_ids, *sketch_ids]
    if steps_refused:
        log("steps not used: " + ", ".join(f"{k} {len(v)}" for k, v in sorted(steps_refused.items())))

    train_order = bucket_order(train_ids, {i: tokens[i][1] for i in train_ids}, batch_size, salt, longest_first)
    valid_order = bucket_order(valid_ids, {i: tokens[i][1] for i in valid_ids}, batch_size, valid_cfg["salt"])

    out.mkdir(parents=True, exist_ok=True)
    files = {}
    for name, order in (("train.jsonl", train_order), ("valid.jsonl", valid_order)):
        text = "".join(json.dumps({"messages": messages[i]}, ensure_ascii=False) + "\n" for i in order)
        (out / name).write_text(text, encoding="utf-8")
        files[name] = hashlib.sha256(text.encode("utf-8")).hexdigest()

    commits = sorted(
        {row["generator"]["commit"] for task, row in kept if row["id"] in messages}
        | {row["source"]["generator"]["commit"] for task, row in kept if task == "edit" and row["id"] in messages}
    )
    meta = {
        "format": FORMAT,
        "name": config.get("name"),
        "method": config.get("method"),
        "config": {"files": config.get("files", []), "rows": rows_cfg, "valid": valid_cfg, "sha256": canonical_sha256({"rows": rows_cfg, "valid": valid_cfg})},
        "asked_rows": rows,
        "batch_size": batch_size,
        "effective_batch": effective,
        "max_tokens": max_tokens,
        "max_seq_length": max_seq_length,
        "order": "longest first (probe only)" if longest_first else "length buckets one batch long, seeded",
        "sources": {**train_files, **dev_files, **extra_files, **fresh_files, **wording_files, **selfcheck_files, **plan_files, **steps_files},
        "extra": {"rows_read": len(extra_items), "rows_in_train": sum(1 for i in train_ids if i in extra_ids)} if extra_items else None,
        "fresh_edits": {"rows_read": len(fresh_items), "rows_in_train": sum(1 for i in train_ids if i in fresh_ids)} if fresh_items else None,
        "selfcheck": {**selfcheck_report, "in_train": {k: sum(1 for i in train_ids if selfcheck_kinds.get(i) == k) for k in ("verified", "generator")}} if selfcheck_report else None,
        "wording": {
            "overlay_rows": len(overlay),
            "everyday_in_train": len(everyday),
            "kept_v1_words_too_long": len(too_long_everyday),
            "refused": {k: len(v) for k, v in sorted(overlay_refused.items())},
            "everyday_ids": sorted(everyday),
        }
        if overlay
        else None,
        "plan": {
            "overlay_rows": len(plans),
            "planned_in_train": len(planned),
            "kept_v1_answer_too_long": len(too_long_plan),
            "refused": {k: len(v) for k, v in sorted(plan_refused.items())},
            "planned_ids": sorted(planned),
        }
        if plans
        else None,
        "steps": {
            "plan": rows_cfg["steps"]["plan"],
            **({"loss": EVERY_ANSWER} if every_answer else {}),
            "overlay_rows": len(steps),
            "parts_in_steps": len(stepped),
            "sketch_rows": len(sketch_ids),
            "kept_v1_answer_too_long": len(too_long_steps),
            "refused": {k: len(v) for k, v in sorted(steps_refused.items())},
            "stepped_ids": sorted(stepped),
        }
        if steps
        else None,
        "hashes_file": {"file": display(Path(hashes)), "sha256": sha256_file(Path(hashes))},
        "examples": example_files,
        "generator_commits": commits,
        "system_sha256": hashlib.sha256(system.encode()).hexdigest(),
        "prompts_ts_sha256": sha256_file(PROMPTS_TS) if PROMPTS_TS.is_file() else None,
        "tokenizer": tokenizer_info or {},
        "builder_commit": git_commit(),
        "refused": {k: len(v) for k, v in sorted(refused.items())},
        "refused_ids": {k: sorted(v) for k, v in sorted(refused.items())},
        "held_out_with_valid": {"rows": len(held_out), "ids": held_out, "why": "made from the same part as a validation row"},
        "versions": package_versions(),
        "candidates": {g: len(v) for g, v in sorted(candidates.items())},
        "selection": report,
        "files": files,
    }
    for name, order in (("train", train_order), ("valid", valid_order)):
        meta[name] = {
            "rows": len(order),
            "groups": {g: sum(1 for i in order if groups[i] == g) for g in sorted({groups[i] for i in order})},
            "tokens": token_summary(order, tokens, batch_size, max_seq_length),
            # one entry per row, in file order: [id, group, prompt tokens, answer tokens]; in a step-by-step row with the
            # loss on every answer, its earlier answers count as answer tokens
            "rows_detail": [[i, groups[i], tokens[i][0], tokens[i][1] - tokens[i][0]] for i in order],
        }
    (out / "meta.json").write_text(json.dumps(meta, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    t = meta["train"]["tokens"]
    log(f"held out of training: {len(held_out)} rows made from the same part as a validation row")
    if extra_items:
        log(f"extra parts in training: {meta['extra']['rows_in_train']} of {len(extra_items)}")
    if fresh_items:
        log(f"more edits in training: {meta['fresh_edits']['rows_in_train']} of {len(fresh_items)}")
    if overlay:
        log(f"training creates in everyday words: {len(everyday)} ({len(too_long_everyday)} kept their v1 words, too long)")
    if steps:
        how = "one row each, the loss on every answer" if every_answer else f"{len(sketch_ids)} rows for the sketch step"
        log(f"training creates in steps: {len(stepped)} ({how}; {len(too_long_steps)} kept their v1 answer, too long)")
    log(
        f"wrote {len(train_order)} train rows ({t['total']:,} tokens, {t['answer']:,} answer tokens, padded {t['padded_total']:,}) "
        f"and {len(valid_order)} validation rows to {display(out)}"
    )
    if report["short"]:
        log("groups short of their share: " + ", ".join(f"{g} {n}" for g, n in report["short"].items()))
    return meta


def parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="build_rows", description="Build mlx-lm chat rows from the frozen v1 train split.")
    p.add_argument("--config", required=True, type=Path, help="a run config in ml/configs")
    p.add_argument("--rows", type=int, help="training rows (rounded down to whole updates); the config's [rows] count by default")
    p.add_argument("--batch-size", type=int, help="rows per forward pass, for the length buckets (the config's by default)")
    p.add_argument("--out", required=True, type=Path, help="folder for train.jsonl, valid.jsonl and meta.json")
    p.add_argument("--sets", type=Path, default=SETS, help="the frozen sets folder (data/sets/v1)")
    p.add_argument("--longest-first", action="store_true", help="put the longest batches first (for the memory probe only)")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    for path in (args.sets / "train", args.sets / "dev", args.out):
        refuse_test_path(path, args.sets)
    config = load_config(args.config)
    rows = args.rows if args.rows is not None else config.get("rows", {}).get("count")
    if not rows:
        sys.stderr.write("build_rows: give --rows, or set [rows] count in the config\n")
        return 2
    batch_size = args.batch_size or int(config.get("train", {}).get("batch_size", 1))
    model_dir = repo_path(config["model"]["path"])
    from gkod_bench.gkod import Gkod

    tokenizer = load_tokenizer(model_dir)
    with Gkod(workers=1) as gkod:
        build(config, rows, repo_path(args.out), batch_size, tokenizer=tokenizer, gkod=gkod, sets_dir=args.sets, longest_first=args.longest_first, tokenizer_info=tokenizer_record(model_dir))
    return 0


if __name__ == "__main__":
    sys.exit(main())
