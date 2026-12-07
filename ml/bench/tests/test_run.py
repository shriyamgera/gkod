import json

import pytest
from fake_set import ScriptedEngine, echo_reference, make_hashes, make_set

from gkod_bench.data import SplitClosed
from gkod_bench.engines.base import Answer
from gkod_bench.paths import REPO
from gkod_bench.run import RowMismatch, raw_dir, read_records, rescore_row, row_dir, run_row, summarize_row

pytestmark = pytest.mark.skipif(
    not (REPO / "app" / "public" / "openscad" / "openscad.wasm").exists(),
    reason="the OpenSCAD web build is missing (npm run fetch:openscad)",
)


@pytest.fixture
def fake(tmp_path):
    sets = tmp_path / "sets"
    hashes = make_set(sets)
    return {"sets_dir": sets, "hashes": hashes, "results": tmp_path / "results", "log": lambda line: None}


def test_a_row_writes_one_record_per_prompt_and_a_summary(fake):
    engine = ScriptedEngine(echo_reference)
    summary = run_row(engine, "ref", "dev", **fake)
    assert summary["complete"] and summary["done"] == 4 and summary["missing"] == 0
    o = summary["overall"]
    assert o["compiles"]["rate"] == 1.0 and o["checks_pass"]["rate"] == 1.0 and o["stated_sizes_match"]["rate"] == 1.0
    assert o["right_part"]["rate"] == 1.0 and o["right_part"]["failed"] == {}
    # a run only reads a saved ceiling; summarize works it out
    assert "rate" not in o["guess_ceiling"]
    assert o["iou"]["mean"] == pytest.approx(1.0)
    assert set(summary["tiers"]) == {"t1", "t2", "t3", "edit"}
    assert summary["tiers"]["edit"]["edit_sizes_ok"]["rate"] == 1.0
    assert summary["t3_families"].keys() == {"coaster"}
    assert summary["tiers"]["t1"]["compiles"]["ci95"][1] == 1.0
    records = read_records(fake["results"], "ref", "dev")
    assert {r["id"] for r in records} == {"d-1", "d-2", "d-3", "de-1"}
    r = next(r for r in records if r["id"] == "d-2")
    assert r["status"] == "done" and r["code"].startswith("// Plate") and r["answer"].startswith("```openscad")
    assert r["prompt"]["user"].startswith("Make this part: A plate 70 mm wide") and r["prompt"]["shots"] == []
    assert r["scores"]["facts_passed"] == 3 and r["timings"]["score_s"] > 0
    assert (row_dir(fake["results"], "ref", "dev") / "summary.json").exists()
    config = json.loads((row_dir(fake["results"], "ref", "dev") / "run.json").read_text())
    assert config["engine"] == {"engine": "scripted", "temperature": 0} and config["shots"] is None


def test_a_row_resumes_where_it_stopped(fake):
    first = ScriptedEngine(echo_reference)
    summary = run_row(first, "staged", "dev", limit=2, **fake)
    assert len(first.calls) == 2 and summary["done"] == 2 and not summary["complete"]
    assert "2 of 4 prompts have no scored answer" in summary["note"]
    second = ScriptedEngine(echo_reference)
    summary = run_row(second, "staged", "dev", **fake)
    assert len(second.calls) == 2 and summary["complete"]
    asked = {m.user for m in first.calls} | {m.user for m in second.calls}
    assert len(asked) == 4
    # nothing left: a third run asks nothing
    third = ScriptedEngine(echo_reference)
    run_row(third, "staged", "dev", **fake)
    assert third.calls == []


def test_prompts_with_no_answer_are_kept_as_errors_and_tried_again(fake):
    broken = ScriptedEngine(lambda m: Answer)
    summary = run_row(broken, "flaky", "dev", max_errors=3, **fake)
    # it stops after three in a row, and none of them counts as done
    assert len(broken.calls) == 3 and summary["done"] == 0 and summary["engine_errors"] == 3 and summary["overall"] is None
    statuses = {r["status"] for r in read_records(fake["results"], "flaky", "dev")}
    assert statuses == {"error"}
    fixed = ScriptedEngine(echo_reference)
    summary = run_row(fixed, "flaky", "dev", **fake)
    assert len(fixed.calls) == 4 and summary["complete"] and summary["engine_errors"] == 0


def test_a_prompt_the_engine_turns_down_counts_as_no_code(fake):
    turned_down = Answer(text="", seconds=0.01, error="turned down: blocked", meta={"failure": "turned-down"})
    script = lambda m: turned_down if "70 mm wide" in m.user else echo_reference(m)  # noqa: E731
    first = ScriptedEngine(script)
    summary = run_row(first, "picky", "dev", **fake)
    # scored, not missing: it is in every rate, and it is not asked again
    assert summary["complete"] and summary["done"] == 4 and summary["engine_errors"] == 0 and summary["engine_failures_scored"] == 1
    assert summary["overall"]["compiles"]["k"] == 3 and summary["overall"]["compiles"]["n"] == 4
    assert summary["overall"]["engine_failures"] == {"turned-down": 1}
    again = ScriptedEngine(script)
    run_row(again, "picky", "dev", **fake)
    assert again.calls == []


def test_a_run_stops_when_prompts_keep_being_turned_down(fake):
    turned_down = Answer(text="", seconds=0.01, error="turned down: blocked", meta={"failure": "turned-down"})
    engine = ScriptedEngine(lambda m: turned_down)
    summary = run_row(engine, "setup", "dev", max_errors=2, **fake)
    assert len(engine.calls) == 2 and summary["done"] == 2 and not summary["complete"]


def test_a_resumed_row_must_keep_its_settings(fake):
    run_row(ScriptedEngine(echo_reference), "fixed", "dev", limit=1, **fake)
    changed = ScriptedEngine(echo_reference, settings={"engine": "scripted", "temperature": 0.7})
    with pytest.raises(RowMismatch, match="engine"):
        run_row(changed, "fixed", "dev", **fake)
    # a new day is fine
    later = ScriptedEngine(echo_reference, settings={"engine": "scripted", "temperature": 0, "date": "2026-12-01"})
    run_row(later, "fixed", "dev", limit=1, **fake)


def test_a_resumed_row_must_keep_its_set_files_and_scoring(fake, tmp_path):
    run_row(ScriptedEngine(echo_reference), "frozen", "dev", limit=2, **fake)
    record = read_records(fake["results"], "frozen", "dev")[0]
    assert record["data_sha256"] == json.loads((row_dir(fake["results"], "frozen", "dev") / "run.json").read_text())["data"]["files"][f"dev/{record['task']}.jsonl"]
    # the scoring settings may not change between stages
    with pytest.raises(RowMismatch, match="scoring"):
        run_row(ScriptedEngine(echo_reference), "frozen", "dev", slider_ends=False, **fake)
    # the set is made again with other sizes under the same ids: nothing may mix with the old answers
    path = fake["sets_dir"] / "dev" / "create.jsonl"
    path.write_text(path.read_text().replace('"value": 70', '"value": 77'))
    hashes = make_hashes(fake["sets_dir"])
    changed = {**fake, "hashes": hashes}
    engine = ScriptedEngine(echo_reference)
    with pytest.raises(RowMismatch, match="data"):
        run_row(engine, "frozen", "dev", **changed)
    assert engine.calls == []
    with pytest.raises(RowMismatch, match="set's files changed"):
        summarize_row("frozen", "dev", results=fake["results"], sets_dir=fake["sets_dir"], hashes=hashes)
    with pytest.raises(RowMismatch, match="set's files changed"):
        rescore_row("frozen", "dev", results=fake["results"], sets_dir=fake["sets_dir"], hashes=hashes, log=lambda line: None)


def test_few_shot_rows_put_the_fixed_train_examples_first(fake):
    engine = ScriptedEngine(echo_reference)
    run_row(engine, "three", "dev", shots=3, **fake)
    create = next(m for m in engine.calls if m.user.startswith("Make this part:"))
    assert create.shots == ("tr-spacer", "tr-plate", "tr-bracket")
    assert [t["role"] for t in create.turns] == ["user", "assistant"] * 3 + ["user"]
    assert create.turns[1]["content"].startswith("```openscad\n// Plate")
    edit = next(m for m in engine.calls if m.user.startswith("Here is the current"))
    assert edit.shots == ("tre-size", "tre-add", "tre-remove")
    config = json.loads((row_dir(fake["results"], "three", "dev") / "run.json").read_text())
    assert config["shots"]["create"]["ids"] == ["tr-spacer", "tr-plate", "tr-bracket"]


def test_summarize_again_from_the_records(fake):
    run_row(ScriptedEngine(echo_reference), "again", "dev", **fake)
    (raw_dir(fake["results"], "again", "dev") / "d-1.json").unlink()
    summary = summarize_row("again", "dev", results=fake["results"], sets_dir=fake["sets_dir"], hashes=fake["hashes"])
    assert summary["done"] == 3 and summary["missing"] == 1


def test_summarize_works_out_the_guess_ceiling_and_later_runs_read_it(fake):
    run_row(ScriptedEngine(echo_reference), "ceil", "dev", **fake)
    summary = summarize_row("ceil", "dev", results=fake["results"], sets_dir=fake["sets_dir"], hashes=fake["hashes"])
    c = summary["overall"]["guess_ceiling"]
    # the 3 create prompts; their unstated thickness is train's median, so every guess is the reference
    assert (c["k"], c["n"]) == (3, 3) and (c["right_part_on_these"]["k"], c["right_part_on_these"]["n"]) == (3, 3)
    assert summary["tiers"]["t2"]["guess_ceiling"]["n"] == 1 and "guess_ceiling" not in summary["tiers"]["edit"]
    assert (fake["results"] / "ceiling" / "dev.json").exists()
    later = run_row(ScriptedEngine(echo_reference), "later", "dev", **fake)
    assert later["overall"]["guess_ceiling"]["n"] == 3


def test_old_records_still_summarize_and_rescore(fake):
    """Records written before 28 Nov have meets_request and no stated_sizes_match or right_part."""
    run_row(ScriptedEngine(echo_reference), "old", "dev", **fake)
    folder = raw_dir(fake["results"], "old", "dev")
    for path in folder.glob("*.json"):
        record = json.loads(path.read_text())
        for key in ("stated_sizes_match", "stated_sizes_match_strict", "right_part", "right_part_failed"):
            record["scores"].pop(key)
        path.write_text(json.dumps(record))
    summary = summarize_row("old", "dev", results=fake["results"], sets_dir=fake["sets_dir"], hashes=fake["hashes"])
    o = summary["overall"]
    assert o["right_part"]["k"] == 4 and o["stated_sizes_match"]["k"] == 4
    # rescoring writes the new keys from the saved answers, without the engine
    rescore_row("old", "dev", results=fake["results"], sets_dir=fake["sets_dir"], hashes=fake["hashes"], log=lambda line: None)
    for record in read_records(fake["results"], "old", "dev"):
        assert record["scores"]["right_part"] is True and record["scores"]["stated_sizes_match"] is True and "rescored" in record


def test_the_test_split_is_refused_before_anything_runs(fake):
    engine = ScriptedEngine(echo_reference)
    with pytest.raises(SplitClosed):
        run_row(engine, "peek", "test", **fake)
    with pytest.raises(SplitClosed):
        summarize_row("peek", "test", results=fake["results"])
    assert engine.calls == [] and not fake["results"].exists()


def test_a_row_on_the_real_world_set_needs_final_and_reports_printable_parts(fake, tmp_path, monkeypatch):
    from fake_set import plate

    from gkod_bench import data

    rows = [{"id": f"r1-0000000{i}", "split": "real", "task": "create", "tier": "real", "family": "real",
             "request": f"A plate {50 + 10 * i} mm wide and 30 mm deep with 2 holes", "facts": [], "code": plate(50 + 10 * i),
             "reference": {"stl_sha256": None}} for i in range(2)]
    real = tmp_path / "real"
    (real / "real-1").mkdir(parents=True)
    (real / "real-1" / "test.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    import hashlib

    digest = hashlib.sha256((real / "real-1" / "test.jsonl").read_bytes()).hexdigest()
    (real / "real-1.sha256").write_text(f"{digest}  real-1/test.jsonl\n")
    monkeypatch.setattr(data, "REAL_SETS", real)
    monkeypatch.setattr(data, "REAL_HASHES", real / "real-1.sha256")
    with pytest.raises(SplitClosed):
        run_row(ScriptedEngine(echo_reference), "realrow", "real", **fake)
    summary = run_row(ScriptedEngine(echo_reference), "realrow", "real", final=True, slider_ends=False, **fake)
    assert summary["overall"]["prompts"] == 2 and list(summary["tiers"]) == ["real"]
    assert summary["overall"]["printable_part"]["k"] == 2 and "guess_ceiling" not in summary["overall"]
    records = read_records(fake["results"], "realrow", "real")
    assert {r["tier"] for r in records} == {"real"} and all(r["scores"]["iou"] == 1.0 for r in records)
    again = summarize_row("realrow", "real", final=True, results=fake["results"], sets_dir=fake["sets_dir"], hashes=fake["hashes"])
    assert again["overall"]["printable_part"]["k"] == 2


def test_a_rag_row_gives_each_create_the_parts_the_search_found(fake):
    from fake_set import plate

    asked = []

    def fetch(api, text, k):
        asked.append((api, text, k))
        return {"query": text, "model": "BAAI/bge-small-en-v1.5", "items": [
            {"id": 10 + i, "run_id": "v1-train", "part_index": i, "split": "train", "family": "plate", "request": f"A plate {40 + i} mm wide",
             "code": plate(40 + i), "similarity": 0.9 - i / 10} for i in range(k)]}

    engine = ScriptedEngine(echo_reference)
    summary = run_row(engine, "rag", "dev", shots=3, rag=2, rag_api="http://api", rag_fetch=fetch, slider_ends=False, **fake)
    assert summary["done"] == 4
    creates = [m for m in engine.calls if m.user.startswith("Make this part:")]
    edits = [m for m in engine.calls if not m.user.startswith("Make this part:")]
    assert len(asked) == 3 and {a[0] for a in asked} == {"http://api"} and {a[2] for a in asked} == {2}
    # two found examples (a request and its code each) before the request
    assert all(len(m.turns) == 5 and m.shots == ("v1-train#0", "v1-train#1") for m in creates)
    assert "A plate 40 mm wide" in creates[0].turns[0]["content"]
    # edits keep the 3 fixed edit examples
    assert all(len(m.turns) == 7 and m.shots == ("tre-size", "tre-add", "tre-remove") for m in edits)
    config = json.loads((row_dir(fake["results"], "rag", "dev") / "run.json").read_text())
    assert config["rag"] == {"k": 2, "model": "BAAI/bge-small-en-v1.5", "runs": ["v1-train"], "api": "http://api"}
    record = next(r for r in read_records(fake["results"], "rag", "dev") if r["task"] == "create")
    assert [n["part"] for n in record["rag"]] == ["v1-train#0", "v1-train#1"] and record["rag"][0]["similarity"] == 0.9
    with pytest.raises(ValueError, match="RAG row uses --shots 3"):
        run_row(engine, "rag0", "dev", shots=0, rag=2, rag_fetch=fetch, **fake)


def test_a_rag_row_stops_on_a_part_that_is_not_from_train(fake):
    from gkod_bench.rag import RagError

    def fetch(api, text, k):
        return {"model": "m", "items": [{"id": 1, "run_id": "x", "part_index": 0, "split": "valid", "request": "r", "code": "c", "similarity": 1.0}] * k}

    with pytest.raises(RagError, match="not a train part"):
        run_row(ScriptedEngine(echo_reference), "ragbad", "dev", shots=3, rag=1, rag_fetch=fetch, **fake)


def test_a_batched_engine_gets_the_same_records_with_scoring_on_the_helper(fake):
    """A batched engine's answers are scored on a helper thread while it writes the next ones: same records, same
    order of log lines, and a scoring error still stops the run."""
    plain_log, batched_log = [], []
    run_row(ScriptedEngine(echo_reference), "plain", "dev", **{**fake, "log": plain_log.append})
    engine = ScriptedEngine(echo_reference)
    engine.batch_size = 2
    run_row(engine, "batched", "dev", **{**fake, "log": batched_log.append})
    def timeless(x):
        # compile times (compile.ms and the like) are the only fields that may differ between two runs
        if isinstance(x, dict):
            return {k: timeless(v) for k, v in x.items() if k not in ("ms", "score_s")}
        return x

    keep = lambda r: json.dumps([r["id"], r["status"], r["answer"], r["code"], timeless(r["scores"])], sort_keys=True)  # noqa: E731
    plain = sorted(map(keep, read_records(fake["results"], "plain", "dev")))
    batched = sorted(map(keep, read_records(fake["results"], "batched", "dev")))
    assert plain == batched and len(batched) == 4
    lines = lambda log: [line.split("] ", 1)[1].rsplit(" (", 1)[0] for line in log if line.startswith("[")]  # noqa: E731
    assert lines(plain_log) == lines(batched_log)


def test_a_scoring_error_on_the_helper_stops_the_run(fake, monkeypatch):
    import gkod_bench.run as run_module

    def broken(*a, **k):
        raise RuntimeError("scorer broke")

    monkeypatch.setattr(run_module, "score_answer", broken)
    engine = ScriptedEngine(echo_reference)
    engine.batch_size = 2
    with pytest.raises(RuntimeError, match="scorer broke"):
        run_row(engine, "broken", "dev", **fake)
