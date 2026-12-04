"""The row builder on a hand-made set, with the site's real wording through `gkod batch` and a stand-in tokenizer.
The last test uses the model's real tokenizer when it is on disk (the Mac), never the model's weights."""

import builtins
import hashlib
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import train_fakes as tf  # noqa: E402

from gkod_bench.gkod import Gkod, GkodError  # noqa: E402
from gkod_bench.paths import LOCAL_MODEL, SETS  # noqa: E402

from train import build_rows as br  # noqa: E402

TOKENIZER = tf.FakeTokenizer()


@pytest.fixture(scope="module")
def gkod():
    try:
        g = Gkod(workers=1)
    except GkodError as err:
        pytest.skip(f"gkod batch is not available: {err}")
    yield g
    g.close()


def build(made, out, gkod, rows=12, batch_size=2, config=None, **kw):
    return br.build(
        config or tf.config(),
        rows,
        out,
        batch_size,
        tokenizer=kw.pop("tokenizer", TOKENIZER),
        gkod=gkod,
        sets_dir=made["sets"],
        hashes=made["hashes"],
        examples_dir=made["examples"],
        log=lambda *_: None,
        **kw,
    )


def read(out: Path, name: str) -> list[dict]:
    return [json.loads(line) for line in (out / name).read_text().splitlines()]


def test_rows_are_the_sites_words_and_one_code_block(tmp_path, gkod):
    made = tf.make_set(tmp_path)
    build(made, tmp_path / "out", gkod)
    rows = read(tmp_path / "out", "train.jsonl")
    prompts_ts = (br.PROMPTS_TS).read_text()
    for row in rows:
        assert list(row) == ["messages"]
        system, user, answer = row["messages"]
        assert [m["role"] for m in row["messages"]] == ["system", "user", "assistant"]
        assert system["content"].startswith("You write OpenSCAD code") and "Keep the code under 150 lines." in system["content"]
        assert system["content"].splitlines()[0] in prompts_ts
        assert user["content"].startswith(("Make this part: ", "Here is the current OpenSCAD code for the part:"))
        assert answer["content"].startswith("```openscad\n") and answer["content"].endswith("\n```")
        assert answer["content"].count("```") == 2


def test_the_guards_refuse_each_bad_row_and_keep_the_rest(tmp_path, gkod):
    made = tf.make_set(tmp_path)
    meta = build(made, tmp_path / "out", gkod)
    assert meta["refused_ids"] == {k: sorted(v) for k, v in sorted(made["refused"].items())}
    used = {d[0] for d in meta["train"]["rows_detail"]} | {d[0] for d in meta["valid"]["rows_detail"]}
    refused = {i for v in made["refused"].values() for i in v}
    assert not used & refused
    # every good row is a candidate: 36 creates and 18 edits
    assert sum(meta["candidates"].values()) == 54
    # each guard on its own, called directly
    edit = tf.edit_row("e1-x", "add", 1)
    edit["source_tier"] = "t1"
    assert br.row_problem("edit", edit, set()) == br.NOT_TRAIN
    create = tf.create_row("s1-x", "plate", 1)
    create["tree_sha256"] = ""
    assert br.row_problem("create", create, set()) == br.NO_TREE
    edit = tf.edit_row("e1-y", "add", 1)
    edit["source"]["generator"] = None
    assert br.row_problem("edit", edit, set()) == br.NO_PROVENANCE


def test_validation_rows_are_never_trained_on_and_never_dev(tmp_path, gkod):
    made = tf.make_set(tmp_path)
    meta = build(made, tmp_path / "out", gkod)
    train_ids = [d[0] for d in meta["train"]["rows_detail"]]
    valid_ids = [d[0] for d in meta["valid"]["rows_detail"]]
    assert len(valid_ids) == 4 and not set(train_ids) & set(valid_ids)
    assert all(i.startswith(("s1-", "e1-")) for i in train_ids + valid_ids)
    assert meta["valid"]["groups"] == {"create:plate": 1, "create:spacer": 1, "create:tray": 1, "edit:add": 1}
    assert len(train_ids) == 12 and meta["train"]["groups"] == {
        "create:plate": 2,
        "create:spacer": 2,
        "create:tray": 2,
        "edit:add": 2,
        "edit:remove": 2,
        "edit:size": 2,
    }


def test_no_training_row_is_made_from_a_validation_rows_part(tmp_path, gkod):
    made = tf.make_set(tmp_path)
    meta = build(made, tmp_path / "out", gkod, rows=24)
    rows = {}
    for task in ("create", "edit"):
        for line in (made["sets"] / "train" / f"{task}.jsonl").read_text().splitlines():
            row = json.loads(line)
            rows[row["id"]] = (task, row)
    train_ids = [d[0] for d in meta["train"]["rows_detail"]]
    valid_ids = [d[0] for d in meta["valid"]["rows_detail"]]
    valid_parts = {br.part_of(*rows[i]) for i in valid_ids}
    assert not valid_parts & {br.part_of(*rows[i]) for i in train_ids}
    # the held-out rows are listed, and each one shares its part with a validation row
    held = meta["held_out_with_valid"]
    assert held["rows"] == len(held["ids"]) > 0
    assert all(br.part_of(*rows[i]) in valid_parts and i not in valid_ids and i not in train_ids for i in held["ids"])
    assert meta["versions"]["python"] and "transformers" in meta["versions"]


def test_the_same_inputs_give_the_same_bytes(tmp_path, gkod):
    made = tf.make_set(tmp_path)
    build(made, tmp_path / "a", gkod)
    build(made, tmp_path / "b", gkod)
    for name in ("train.jsonl", "valid.jsonl", "meta.json"):
        assert (tmp_path / "a" / name).read_bytes() == (tmp_path / "b" / name).read_bytes(), name
    other = build(made, tmp_path / "c", gkod, config=tf.config(salt="another salt"))
    assert (tmp_path / "c" / "train.jsonl").read_bytes() != (tmp_path / "a" / "train.jsonl").read_bytes()
    assert other["valid"]["rows_detail"] == json.loads((tmp_path / "a" / "meta.json").read_text())["valid"]["rows_detail"]


def test_rows_are_in_length_buckets_one_batch_long(tmp_path, gkod):
    made = tf.make_set(tmp_path)
    meta = build(made, tmp_path / "out", gkod, rows=12, batch_size=4)
    lengths = [p + a for _, _, p, a in meta["train"]["rows_detail"]]
    batches = [lengths[k : k + 4] for k in range(0, 12, 4)]
    # inside a batch the rows are sorted by length, and no batch overlaps another's range of lengths
    spans = sorted((min(b), max(b)) for b in batches)
    assert all(b == sorted(b) for b in batches)
    assert all(spans[k][1] <= spans[k + 1][0] for k in range(len(spans) - 1))
    # longest first is only for the memory probe
    probe = build(made, tmp_path / "probe", gkod, rows=12, batch_size=4, longest_first=True)
    first = [p + a for _, _, p, a in probe["train"]["rows_detail"]][:4]
    assert max(first) == max(lengths)
    assert meta["train"]["tokens"]["total"] == sum(lengths)


def test_the_meta_records_where_everything_came_from(tmp_path, gkod):
    made = tf.make_set(tmp_path)
    meta = build(made, tmp_path / "out", gkod)
    assert set(meta["sources"]) == {"train/create.jsonl", "train/edit.jsonl", "dev/create.jsonl", "dev/edit.jsonl"}
    for name, digest in meta["sources"].items():
        assert digest == hashlib.sha256((made["sets"] / name).read_bytes()).hexdigest()
    assert meta["generator_commits"] == [tf.COMMIT]
    assert meta["files"]["train.jsonl"] == hashlib.sha256((tmp_path / "out" / "train.jsonl").read_bytes()).hexdigest()
    assert meta["examples"] == {"example.scad": hashlib.sha256(tf.EXAMPLE.encode()).hexdigest()}
    assert meta["system_sha256"] and meta["builder_commit"]
    assert meta["batch_size"] == 2 and meta["effective_batch"] == 4 and meta["max_tokens"] == 1500


def test_a_changed_set_file_is_refused(tmp_path, gkod):
    made = tf.make_set(tmp_path)
    with (made["sets"] / "train" / "create.jsonl").open("a") as f:
        f.write(json.dumps(tf.create_row("s1-extra", "plate", 99)) + "\n")
    with pytest.raises(ValueError, match="not the frozen"):
        build(made, tmp_path / "out", gkod)


def test_nothing_under_the_test_split_is_ever_opened(tmp_path, gkod, monkeypatch):
    made = tf.make_set(tmp_path)
    opened = []
    real_open = builtins.open

    def spy(file, *args, **kwargs):
        opened.append(Path(str(file)).resolve() if isinstance(file, (str, Path)) else file)
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", spy)
    monkeypatch.setattr(io, "open", spy)
    build(made, tmp_path / "out", gkod)
    monkeypatch.undo()
    test_dir = (made["sets"] / "test").resolve()
    assert opened, "the spy saw no file opened"
    assert not [p for p in opened if isinstance(p, Path) and p.is_relative_to(test_dir)]


def test_test_paths_are_refused_before_they_are_opened(tmp_path, gkod):
    made = tf.make_set(tmp_path)
    for path in (SETS / "test" / "create.jsonl", SETS / "test", SETS / "dev" / ".." / "test" / "edit.jsonl"):
        with pytest.raises(br.TestSplitRefused):
            br.refuse_test_path(path)
    with pytest.raises(br.TestSplitRefused):
        br.refuse_test_path(made["sets"] / "test" / "create.jsonl", made["sets"])
    br.refuse_test_path(SETS / "train" / "create.jsonl")
    # a sets folder inside the test split: its train files are refused, not opened (they do not even exist)
    with pytest.raises(br.TestSplitRefused):
        build({**made, "sets": made["sets"] / "test"}, tmp_path / "out", gkod)
    # a link that leads into the test split is refused too
    linked = tmp_path / "linked"
    (linked / "train").mkdir(parents=True)
    (linked / "train" / "create.jsonl").symlink_to(made["sets"] / "test" / "create.jsonl")
    with pytest.raises(br.TestSplitRefused):
        br.refuse_test_path(linked / "train" / "create.jsonl", made["sets"])
    with pytest.raises(br.TestSplitRefused):
        build(made, made["sets"] / "test" / "rows", gkod)
    with pytest.raises(br.TestSplitRefused):
        br.main(["--config", "ml/configs/run1-insurance.toml", "--rows", "8", "--out", str(tmp_path / "x"), "--sets", str(SETS / "test")])


def test_the_label_and_provenance_rules():
    good = tf.create_row("s1-a", "plate", 1)
    assert br.row_problem("create", good, set()) is None
    bad = json.loads(json.dumps(good))
    bad["labels"]["compile"]["ok"] = False
    assert br.row_problem("create", bad, set()) == br.LABEL_FAILED
    bad = json.loads(json.dumps(good))
    bad["generator"]["commit"] = "not a commit"
    assert br.row_problem("create", bad, set()) == br.NO_PROVENANCE
    bad = json.loads(json.dumps(good))
    bad["generator"]["dirty"] = None
    assert br.row_problem("create", bad, set()) == br.DIRTY
    edit = tf.edit_row("e1-a", "add", 1)
    assert br.row_problem("edit", edit, set()) is None
    edit["labels"]["sizes_ok"] = False
    assert br.row_problem("edit", edit, set()) == br.LABEL_FAILED
    del edit["labels"]["sizes_ok"]
    assert br.row_problem("edit", edit, set()) == br.LABEL_MISSING
    assert br.row_problem("create", good, {good["tree_sha256"]}) == br.DEV_TREE


def test_example_text_is_found_by_runs_of_lines_not_by_common_lines(tmp_path):
    examples = tmp_path / "ex"
    examples.mkdir()
    (examples / "a.scad").write_text(tf.EXAMPLE)
    windows, files = br.example_windows(examples)
    assert br.shares_example_text("x = 1;\n" + tf.EXAMPLE, windows)
    lines = [line for line in tf.EXAMPLE.splitlines() if line.strip()]
    assert br.shares_example_text("\n\n".join("   " + line for line in lines[2:6]), windows)
    # three lines in a row are not enough, and a generic line alone never is
    assert not br.shares_example_text("\n".join(lines[2:5]), windows)
    assert not br.shares_example_text("}\ndifference() {\n}\n", windows)
    real_windows, real_files = br.example_windows()
    assert set(real_files) >= {"wall_hook.scad", "cable_clip.scad", "phone_stand.scad", "test_cube.scad"}
    assert br.shares_example_text((br.EXAMPLES / "wall_hook.scad").read_text(), real_windows)


def test_padding_matches_mlx_lm():
    assert br.padded(1, 2048) == 33 and br.padded(32, 2048) == 33 and br.padded(33, 2048) == 65
    assert br.padded(2040, 2048) == 2048


@pytest.mark.skipif(not (LOCAL_MODEL / "tokenizer.json").exists(), reason="the model's tokenizer is only on the Mac")
def test_with_the_real_tokenizer_the_prompt_is_the_benchmarks_prompt_byte_for_byte(tmp_path, gkod):
    pytest.importorskip("mlx_lm")
    from gkod_bench.data import Item
    from gkod_bench.engines.local import LocalEngine
    from gkod_bench.prompts import build as bench_messages
    from mlx_lm.tuner.datasets import ChatDataset

    tokenizer = br.load_tokenizer(LOCAL_MODEL)
    made = tf.make_set(tmp_path, broken=False)
    meta = build(made, tmp_path / "out", gkod, tokenizer=tokenizer)
    rows = read(tmp_path / "out", "train.jsonl")
    by_id = {}
    for task in ("create", "edit"):
        for line in (made["sets"] / "train" / f"{task}.jsonl").read_text().splitlines():
            row = json.loads(line)
            by_id[row["id"]] = Item(id=row["id"], task=task, tier=row["tier"], family=row["family"], row=row)
    detail = meta["train"]["rows_detail"]
    items = [by_id[d[0]] for d in detail]
    bench = bench_messages(gkod, items)
    engine = SimpleNamespace(tokenizer=tokenizer)
    dataset = ChatDataset(rows, tokenizer, mask_prompt=True)
    for row, (rid, _, prompt_tokens, answer_tokens), item in zip(rows, detail, items):
        prompt_text = LocalEngine.prompt_text(engine, bench[rid])
        ours = tokenizer.apply_chat_template(row["messages"][:-1], add_generation_prompt=True, tokenize=False)
        assert ours == prompt_text
        full = tokenizer.apply_chat_template(row["messages"], tokenize=False)
        assert full.startswith(prompt_text)
        tokens, offset = dataset.process(row)
        assert tokens[:offset] == tokenizer.apply_chat_template(row["messages"][:-1], add_generation_prompt=True, return_dict=False)
        assert (offset, len(tokens) - offset) == (prompt_tokens, answer_tokens)
        # the answer is what the loss is taken on, and it ends with the end-of-turn token
        assert tokenizer.decode(tokens[offset:]).startswith("```openscad\n")
        assert tokens[-2] == tokenizer.convert_tokens_to_ids("<|im_end|>")


def _extra_and_overlay(tmp_path: Path, made: dict) -> tuple[dict, list[str], dict]:
    """An extension folder (with one part that repeats a v1 tree) and an everyday wording overlay over every train
    create (one line for another tree), each with its own hashes file."""
    train = read(made["sets"], "train/create.jsonl")
    extra = [tf.create_row(f"s105-{f[:2]}{n:03d}", f, 200 + n) for f in ("plate", "tray") for n in range(6)]
    repeat = tf.create_row("s105-repeat", "plate", 300)
    repeat["tree_sha256"] = train[0]["tree_sha256"]
    tf.write_jsonl(tmp_path / "ext" / "train" / "create.jsonl", extra + [repeat])
    ext_hashes = tmp_path / "ext.sha256"
    ext_hashes.write_text(f"{hashlib.sha256((tmp_path / 'ext' / 'train' / 'create.jsonl').read_bytes()).hexdigest()}  train/create.jsonl\n")
    overlay = []
    for row in train + extra:
        if row["split"] == "train" and "tree_sha256" in row:
            overlay.append({"id": row["id"], "split": "train", "pieces": "train", "tree_sha256": row["tree_sha256"], "request": f"need a {row['family']} EVERYDAY {row['id']}", "generator": dict(tf.GEN)})
    overlay[1]["tree_sha256"] = "0" * 64
    tf.write_jsonl(tmp_path / "wording" / "rows.jsonl", overlay)
    w_hashes = tmp_path / "wording.sha256"
    w_hashes.write_text(f"{hashlib.sha256((tmp_path / 'wording' / 'rows.jsonl').read_bytes()).hexdigest()}  rows.jsonl\n")
    rows_cfg = {
        "extra": {"sets": str(tmp_path / "ext"), "hashes": str(ext_hashes)},
        "wording": {"file": str(tmp_path / "wording" / "rows.jsonl"), "hashes": str(w_hashes)},
        "boost": {"plate": 1, "tray": 1},
    }
    return rows_cfg, [r["id"] for r in extra], {o["id"]: o for o in overlay}


def test_extra_parts_train_in_boost_groups_and_everyday_words_never_reach_validation(tmp_path, gkod):
    made = tf.make_set(tmp_path)
    rows_cfg, extra_ids, overlay = _extra_and_overlay(tmp_path, made)
    meta = build(made, tmp_path / "out", gkod, rows=24, config=tf.config(**rows_cfg))
    assert meta["refused_ids"][br.REPEAT] == ["s105-repeat"]
    picked = {i for i, *_ in meta["train"]["rows_detail"]}
    boosted = [i for i, g, *_ in meta["train"]["rows_detail"] if g.startswith("boost:")]
    assert boosted and set(boosted) <= set(extra_ids)
    valid = {i for i, *_ in meta["valid"]["rows_detail"]}
    assert not valid & set(extra_ids)
    everyday = set(meta["wording"]["everyday_ids"])
    assert everyday and everyday <= picked and not everyday & valid
    assert meta["wording"]["refused"] == ({"the overlay line is for another tree": 1} if list(overlay)[1] in picked else {})
    train_users = [r["messages"][1]["content"] for r in read(tmp_path / "out", "train.jsonl")]
    assert sum("EVERYDAY" in u for u in train_users) == len(everyday)
    for row in read(tmp_path / "out", "valid.jsonl"):
        assert "EVERYDAY" not in row["messages"][1]["content"]


def _edit_set(tmp_path: Path, made: dict) -> tuple[dict, list[str]]:
    """More train edits in a folder of their own: good ones, one that gives a v1 tree again, and a practice edit."""
    train = read(made["sets"], "train/create.jsonl")
    good = [tf.edit_row(f"e109-{kind[:2]}{n:03d}", kind, 400 + n) for kind in ("remove", "count") for n in range(8)]
    repeat = tf.edit_row("e109-repeat", "remove", 500)
    repeat["b"]["tree_sha256"] = train[0]["tree_sha256"]
    practice = tf.edit_row("e110-000001", "remove", 501)
    practice["split"] = practice["source_tier"] = "practice"
    tf.write_jsonl(tmp_path / "more" / "train" / "edit.jsonl", [*good, repeat, practice])
    hashes = tmp_path / "more.sha256"
    hashes.write_text(f"{hashlib.sha256((tmp_path / 'more' / 'train' / 'edit.jsonl').read_bytes()).hexdigest()}  train/edit.jsonl\n")
    return {"edit_set": {"sets": str(tmp_path / "more"), "hashes": str(hashes)}, "fresh": {"remove": 4, "count": 2}}, [r["id"] for r in good]


def test_more_edits_train_in_fresh_groups_and_never_validate(tmp_path, gkod):
    made = tf.make_set(tmp_path)
    rows_cfg, good = _edit_set(tmp_path, made)
    plain = build(made, tmp_path / "plain", gkod, rows=24, config=tf.config())
    meta = build(made, tmp_path / "out", gkod, rows=24, config=tf.config(**rows_cfg))
    assert meta["refused_ids"][br.REPEAT] == ["e109-repeat"] and "e110-000001" in meta["refused_ids"][br.NOT_TRAIN]
    fresh = {i: g for i, g, *_ in meta["train"]["rows_detail"] if g.startswith("fresh:")}
    assert fresh and set(fresh) <= set(good) and set(fresh.values()) == {"fresh:remove", "fresh:count"}
    assert meta["fresh_edits"] == {"rows_read": 18, "rows_in_train": len(fresh)}
    # the validation rows are the same with and without them, so the runs' losses compare
    assert [i for i, *_ in meta["valid"]["rows_detail"]] == [i for i, *_ in plain["valid"]["rows_detail"]]
    assert plain["fresh_edits"] is None


def test_more_edits_need_both_their_file_and_their_counts_and_the_committed_hash(tmp_path, gkod):
    made = tf.make_set(tmp_path)
    rows_cfg, _ = _edit_set(tmp_path, made)
    for key in ("edit_set", "fresh"):
        with pytest.raises(ValueError, match="go together"):
            build(made, tmp_path / "half", gkod, rows=24, config=tf.config(**{key: rows_cfg[key]}))
    with (tmp_path / "more" / "train" / "edit.jsonl").open("a") as f:
        f.write(json.dumps(tf.edit_row("e109-late", "remove", 600)) + "\n")
    with pytest.raises(ValueError, match="has changed"):
        build(made, tmp_path / "changed", gkod, rows=24, config=tf.config(**rows_cfg))


def test_the_extension_and_the_overlay_are_checked_against_their_hashes(tmp_path, gkod):
    made = tf.make_set(tmp_path)
    rows_cfg, _, _ = _extra_and_overlay(tmp_path, made)
    with (tmp_path / "wording" / "rows.jsonl").open("a") as f:
        f.write("\n")
    with pytest.raises(ValueError, match="sha256"):
        build(made, tmp_path / "out", gkod, rows=24, config=tf.config(**rows_cfg))


ADAPTER = "a" * 64


def _practice(tmp_path: Path, made: dict) -> tuple[dict, dict]:
    """A practice set of 6 requests and two finished passes of the pinned adapter: p0 right in the first pass, p1 only
    in the second, p2 in neither, p3 in both, p4 right in the first and failed in the second, p5 repeats a v1 tree."""
    train = read(made["sets"], "train/create.jsonl")
    practice = []
    for n in range(6):
        row = tf.create_row(f"s106-{n:06d}", "plate", 400 + n)
        row.update(split="practice", tier="practice")
        practice.append(row)
    practice[5]["tree_sha256"] = train[0]["tree_sha256"]
    tf.write_jsonl(tmp_path / "practice" / "practice" / "create.jsonl", practice)
    sha = hashlib.sha256((tmp_path / "practice" / "practice" / "create.jsonl").read_bytes()).hexdigest()
    (tmp_path / "practice.sha256").write_text(f"{sha}  practice/create.jsonl\n")
    right = {"first": {0, 3, 4, 5}, "second": {1, 3, 5}}
    for name in ("first", "second"):
        folder = tmp_path / "answers" / "raw" / name / "practice"
        folder.mkdir(parents=True)
        # as the benchmark writes them: run.json beside the summary, the answers under raw/
        (tmp_path / "answers" / name / "practice").mkdir(parents=True)
        (tmp_path / "answers" / name / "practice" / "run.json").write_text(
            json.dumps({"engine": {"engine": "local", "adapter_sha256": ADAPTER}, "data": {"files": {"practice/create.jsonl": sha}}}))
        for n, row in enumerate(practice):
            rec = {"id": row["id"], "split": "practice", "data_sha256": sha, "status": "done", "engine_error": None,
                   "scores": {"right_part": n in right[name]}, "code": f"// MODEL {name} {n}\ncube([{40 + n}, 20, 4]);\n"}
            (folder / f"{row['id']}.json").write_text(json.dumps(rec))
    source = {"sets": str(tmp_path / "practice"), "hashes": str(tmp_path / "practice.sha256"), "answers": str(tmp_path / "answers"),
              "passes": ["first", "second"], "adapter_sha256": ADAPTER}
    return source, {"verified": 1, "generator": 1}


def test_self_check_rows_take_the_first_verified_answer_or_the_generators_code(tmp_path, gkod):
    made = tf.make_set(tmp_path)
    source, weights = _practice(tmp_path, made)
    config = tf.config(selfcheck=weights)
    config["selfcheck"] = source
    meta = build(made, tmp_path / "out", gkod, rows=40, config=config)
    sc = meta["selfcheck"]
    assert meta["refused_ids"][br.REPEAT] == ["s106-000005"]
    assert sc["verified"] == 5 and sc["generator"] == 1 and sc["verified_in_pass"] == {"first": 4, "second": 3}
    assert sc["verified_taken_from"] == {"first": 4, "second": 1}
    groups = {i: g for i, g, *_ in meta["train"]["rows_detail"]}
    assert groups["s106-000000"] == "selfcheck:verified" and groups["s106-000002"] == "selfcheck:generator"
    valid = {i for i, *_ in meta["valid"]["rows_detail"]}
    assert not any(i.startswith("s106-") for i in valid)
    answers = {r["messages"][1]["content"]: r["messages"][2]["content"] for r in read(tmp_path / "out", "train.jsonl")}
    text = "\n".join(answers.values())
    assert "// MODEL first 0" in text and "// MODEL second 1" in text and "// MODEL second 3" not in text
    # p2 passed in neither pass, so its answer is the generator's code (its request is "a plate 442 mm wide")
    assert "// MODEL" not in next(a for u, a in answers.items() if "442 mm" in u)
    assert "// MODEL first 4" in next(a for u, a in answers.items() if "444 mm" in u)


def test_a_practice_pass_of_another_adapter_or_unfinished_is_refused(tmp_path, gkod):
    made = tf.make_set(tmp_path)
    source, weights = _practice(tmp_path, made)
    config = tf.config(selfcheck=weights)
    config["selfcheck"] = {**source, "adapter_sha256": "b" * 64}
    with pytest.raises(ValueError, match="not the pinned adapter"):
        build(made, tmp_path / "out", gkod, rows=40, config=config)
    (tmp_path / "answers" / "raw" / "second" / "practice" / "s106-000002.json").unlink()
    config["selfcheck"] = source
    with pytest.raises(ValueError, match="finish it first"):
        build(made, tmp_path / "out2", gkod, rows=40, config=config)


def _plans(tmp_path: Path, made: dict) -> dict:
    """A plan overlay for every train create (two plan lines under the title), one of which changes the code too."""
    train = [r for r in read(made["sets"], "train/create.jsonl") if r["split"] == "train" and "tree_sha256" in r]
    lines = []
    for n, row in enumerate(train):
        first, rest = row["code"].split("\n", 1)
        code = f"{first}\n// Plan: make plate().\n// Sizes the request leaves open: none.\n{rest}"
        if n == 1:
            code = code.replace("cube", "sphere", 1) if "cube" in code else code + "\n// changed"
        lines.append({"id": row["id"], "split": "train", "plan": "plan-1", "tree_sha256": row["tree_sha256"], "code": code, "generator": dict(tf.GEN)})
    tf.write_jsonl(tmp_path / "plans" / "rows.jsonl", lines)
    hashes = tmp_path / "plans.sha256"
    hashes.write_text(f"{hashlib.sha256((tmp_path / 'plans' / 'rows.jsonl').read_bytes()).hexdigest()}  rows.jsonl\n")
    return {"plan": {"file": str(tmp_path / "plans" / "rows.jsonl"), "hashes": str(hashes)}, "_changed": lines[1]["id"]}


def test_plan_first_answers_reach_training_creates_only_and_never_validation(tmp_path, gkod):
    made = tf.make_set(tmp_path)
    rows_cfg = _plans(tmp_path, made)
    changed = rows_cfg.pop("_changed")
    meta = build(made, tmp_path / "out", gkod, rows=24, config=tf.config(**rows_cfg))
    planned = set(meta["plan"]["planned_ids"])
    picked = {i for i, *_ in meta["train"]["rows_detail"]}
    valid = {i for i, *_ in meta["valid"]["rows_detail"]}
    assert planned and planned <= picked and not planned & valid and changed not in planned
    if changed in picked:
        assert meta["plan"]["refused"] == {"the plan line changes more than the plan comments": 1}
    train_answers = [r["messages"][2]["content"] for r in read(tmp_path / "out", "train.jsonl")]
    assert sum("// Plan: make plate()." in a for a in train_answers) == len(planned)
    for row in read(tmp_path / "out", "valid.jsonl"):
        assert "// Plan:" not in row["messages"][2]["content"]


def test_plans_and_everyday_words_together_are_refused(tmp_path, gkod):
    made = tf.make_set(tmp_path)
    rows_cfg = _plans(tmp_path, made)
    rows_cfg.pop("_changed")
    words, _, _ = _extra_and_overlay(tmp_path, made)
    with pytest.raises(ValueError, match="not built yet"):
        build(made, tmp_path / "out", gkod, rows=24, config=tf.config(plan=rows_cfg["plan"], wording=words["wording"]))


def _steps(tmp_path: Path, made: dict, plan: str = "sketch", wrong: str = "sketch") -> dict:
    """A steps overlay for every train create, one of which has a size the part does not have in its sketch (or body)."""
    train = [r for r in read(made["sets"], "train/create.jsonl") if r["split"] == "train" and "tree_sha256" in r]
    lines = []
    for n, row in enumerate(train):
        width = next(line for line in row["code"].split("\n") if line.startswith("width = "))
        own, odd = width, "width = 7; // [1:1:9]"
        width = odd if n == 1 and wrong == "sketch" else own
        sketch = f"// Sketch {row['id']}\n\n// Width (mm)\n{width}\n\nmodule outline() {{\n  square([width, 10]);\n}}\n\nlinear_extrude(1) outline();\n"
        line = {"id": row["id"], "split": "train", "steps": f"{plan}-1", "tree_sha256": row["tree_sha256"], "sketch": sketch, "generator": dict(tf.GEN)}
        if plan == "body":
            width = odd if n == 1 and wrong == "body" else own
            line["body"] = f"// Body {row['id']}\n\n// Width (mm)\n{width}\n\nmodule plate() {{\n  cube([width, 10, 4]);\n}}\n\nplate();\n"
        lines.append(line)
    tf.write_jsonl(tmp_path / "steps" / "rows.jsonl", lines)
    hashes = tmp_path / "steps.sha256"
    hashes.write_text(f"{hashlib.sha256((tmp_path / 'steps' / 'rows.jsonl').read_bytes()).hexdigest()}  rows.jsonl\n")
    return {"steps": {"plan": plan, "file": str(tmp_path / "steps" / "rows.jsonl"), "hashes": str(hashes)}, "_wrong": lines[1]["id"]}


def test_a_create_in_steps_is_a_sketch_row_and_a_row_that_carries_the_sketch(tmp_path, gkod):
    made = tf.make_set(tmp_path)
    plain = build(made, tmp_path / "plain", gkod, rows=24, config=tf.config())
    rows_cfg = _steps(tmp_path, made)
    wrong = rows_cfg.pop("_wrong")
    out = tmp_path / "out"
    meta = build(made, out, gkod, rows=24, config=tf.config(**rows_cfg))
    stepped = set(meta["steps"]["stepped_ids"])
    ids = [i for i, *_ in meta["train"]["rows_detail"]]
    sketches = [i for i in ids if i.endswith("#sketch")]
    # the same parts as without steps, and one more row for each sketch (whole updates only)
    assert {i for i in ids if not i.endswith("#sketch")} == {i for i, *_ in plain["train"]["rows_detail"]}
    assert stepped and wrong not in stepped and {i.removesuffix("#sketch") for i in sketches} <= stepped
    assert len(ids) % meta["effective_batch"] == 0 and len(stepped) - len(sketches) < meta["effective_batch"]
    rows = dict(zip(ids, (r["messages"] for r in read(out, "train.jsonl"))))
    before = dict(zip((i for i, *_ in plain["train"]["rows_detail"]), (r["messages"] for r in read(tmp_path / "plain", "train.jsonl"))))
    for i in ids:
        if i.endswith("#sketch"):
            first, whole = rows[i], rows[i.removesuffix("#sketch")]
            assert [m["role"] for m in first] == ["system", "user", "assistant"]
            assert "Step 1:" in first[1]["content"] and "linear_extrude(1) outline();" in first[2]["content"]
            # the second row is the first one's turns, then the next step, answered with the part's own code
            assert whole[:3] == first and whole[3]["content"].startswith("Step 2:") and whole[4] == before[i.removesuffix("#sketch")][-1]
        elif i not in stepped:
            assert rows[i] == before[i]
    # the validation rows are the same, so every run's validation loss compares
    assert (out / "valid.jsonl").read_bytes() == (tmp_path / "plain" / "valid.jsonl").read_bytes()
    detail = {i: (p, a) for i, _, p, a in meta["train"]["rows_detail"]}
    for i, messages in rows.items():
        assert sum(detail[i]) == br.count_tokens(TOKENIZER, messages)[1]


def test_steps_with_plans_or_an_unknown_step_plan_are_refused(tmp_path, gkod):
    made = tf.make_set(tmp_path)
    steps, plans = _steps(tmp_path, made)["steps"], _plans(tmp_path, made)["plan"]
    with pytest.raises(ValueError, match="not built yet"):
        build(made, tmp_path / "out", gkod, rows=24, config=tf.config(steps=steps, plan=plans))
    with pytest.raises(ValueError, match="plan must be one of"):
        build(made, tmp_path / "out", gkod, rows=24, config=tf.config(steps={**steps, "plan": "nope"}))


@pytest.mark.parametrize("plan", ["sketch", "body"])
def test_with_the_loss_on_every_answer_a_create_in_steps_stays_one_row(tmp_path, gkod, plan):
    made = tf.make_set(tmp_path)
    plain = build(made, tmp_path / "plain", gkod, rows=24, config=tf.config())
    rows_cfg = _steps(tmp_path, made, plan, wrong=plan)
    wrong = rows_cfg.pop("_wrong")
    rows_cfg["steps"]["loss"] = "every answer"
    out = tmp_path / "out"
    meta = build(made, out, gkod, rows=24, config=tf.config(**rows_cfg))
    stepped = set(meta["steps"]["stepped_ids"])
    assert meta["steps"]["loss"] == "every answer" and meta["steps"]["sketch_rows"] == 0
    assert stepped and wrong not in stepped and sum(meta["steps"]["refused"].values()) <= 1
    # the same rows as without steps: as many, the same parts, the same share of edits
    ids = [i for i, *_ in meta["train"]["rows_detail"]]
    assert sorted(ids) == sorted(i for i, *_ in plain["train"]["rows_detail"]) and meta["train"]["groups"] == plain["train"]["groups"]
    rows = dict(zip(ids, (r["messages"] for r in read(out, "train.jsonl"))))
    before = dict(zip((i for i, *_ in plain["train"]["rows_detail"]), (r["messages"] for r in read(tmp_path / "plain", "train.jsonl"))))
    detail = {i: (p, a) for i, _, p, a in meta["train"]["rows_detail"]}
    for i in ids:
        if i not in stepped:
            assert rows[i] == before[i] and detail[i] == (br.count_tokens(TOKENIZER, rows[i])[0], sum(detail[i]) - br.count_tokens(TOKENIZER, rows[i])[0])
            continue
        roles = ["system", *["user", "assistant"] * (2 if plan == "sketch" else 3)]
        assert [m["role"] for m in rows[i]] == roles and rows[i][-1] == before[i][-1]
        assert "Step 1:" in rows[i][1]["content"] and "linear_extrude(1) outline();" in rows[i][2]["content"]
        assert rows[i][3]["content"].startswith("Step 2:")
        if plan == "body":
            assert rows[i][4]["content"].startswith("```openscad\n// Body ") and rows[i][5]["content"].startswith("Step 3:")
        spans = br.answer_spans(TOKENIZER, rows[i])
        assert len(spans) == len(roles) // 2 and detail[i][1] == sum(b - a + 1 for a, b in spans)
        assert sum(detail[i]) == br.count_tokens(TOKENIZER, rows[i])[1]
    assert (out / "valid.jsonl").read_bytes() == (tmp_path / "plain" / "valid.jsonl").read_bytes()


def test_the_spans_of_a_chat_are_its_answers_and_their_end_tokens():
    chat = [{"role": "system", "content": "S"}, {"role": "user", "content": "u1"}, {"role": "assistant", "content": "one"}, {"role": "user", "content": "u2"}, {"role": "assistant", "content": "two!"}]
    every = tf.FakeTokenizer(every=1, vocab=997)
    text = every.render(chat, False)
    assert [text[a : b + 1] for a, b in br.answer_spans(every, chat)] == ["one<|im_end|>\n", "two!<|im_end|>\n"]
    # one answer: mlx-lm's own masked prompt
    prompt, total = br.count_tokens(every, chat[:3])
    assert br.answer_spans(every, chat[:3]) == [[prompt, total - 1]]

    class Odd(tf.FakeTokenizer):
        def render(self, messages, add_generation_prompt):
            return super().render([{**m, "content": m["content"] + ("" if m is messages[-1] else "?")} for m in messages], add_generation_prompt)

    with pytest.raises(ValueError, match="the same way"):
        br.answer_spans(Odd(every=1, vocab=997), chat)


def test_the_body_plan_is_refused_without_the_loss_on_every_answer(tmp_path, gkod):
    made = tf.make_set(tmp_path)
    steps = _steps(tmp_path, made, "body")["steps"]
    with pytest.raises(ValueError, match="needs loss = 'every answer'"):
        build(made, tmp_path / "out", gkod, rows=24, config=tf.config(steps=steps))
    with pytest.raises(ValueError, match="loss must be"):
        build(made, tmp_path / "out", gkod, rows=24, config=tf.config(steps={**steps, "loss": "some"}))
