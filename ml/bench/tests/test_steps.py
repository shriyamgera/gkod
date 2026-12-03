"""Step-by-step creates: the turns the engine asks, what is kept, and the rows and curves made with it."""

import json

import pytest
from fake_set import ScriptedEngine, echo_reference, make_set
from test_curve import Maker, make_run, needs_gkod, toy  # noqa: F401  (toy is a fixture)

from gkod_bench import curve as cv
from gkod_bench.cli import default_row, parser
from gkod_bench.engines.base import Answer
from gkod_bench.engines.steps import StepsEngine
from gkod_bench.prompts import Messages
from gkod_bench.run import RowMismatch, read_records, row_dir, run_row

SKETCH = "```openscad\nlinear_extrude(1) square([60, 30]);\n```"


def two_turns(messages):
    """A sketch for the first turn of a create, and the right part for the second."""
    if "Step 1:" in messages.user:
        return SKETCH
    if messages.user.startswith("Step 2:"):
        return echo_reference(Messages(system="", turns=[messages.turns[0]]))
    return echo_reference(messages)


def test_each_answer_goes_back_as_the_models_own_turn_and_the_last_is_the_answer():
    asked = Messages(system="SYS", turns=[{"role": "user", "content": "u1"}], next=("u2", "u3"))
    texts = iter(["a1", "a2", "a3"])
    inner = ScriptedEngine(lambda m: next(texts))
    got = StepsEngine(inner, "sketch").answer(asked)
    assert got.text == "a3" and got.seconds == pytest.approx(0.03)
    assert [s["text"] for s in got.meta["steps"]] == ["a1", "a2"] and got.meta["generation_tokens"] == 10
    assert [[t["content"] for t in m.turns] for m in inner.calls] == [["u1"], ["u1", "a1", "u2"], ["u1", "a1", "u2", "a2", "u3"]]
    assert [t["role"] for t in inner.calls[2].turns] == ["user", "assistant", "user", "assistant", "user"]
    # what was asked is not changed, and a prompt with one turn (an edit) is asked once, with nothing added
    assert len(asked.turns) == 1
    plain = StepsEngine(ScriptedEngine(lambda m: "b"), "sketch").answer(Messages(system="SYS", turns=[{"role": "user", "content": "e"}]))
    assert plain.text == "b" and "steps" not in plain.meta


def test_a_step_with_no_answer_is_no_answer_for_the_part():
    asked = Messages(system="SYS", turns=[{"role": "user", "content": "u1"}], next=("u2",))
    inner = ScriptedEngine(lambda m: "a1" if len(m.turns) == 1 else Answer)
    got = StepsEngine(inner, "sketch").answer(asked)
    assert got.text is None and got.error and len(inner.calls) == 2
    first = ScriptedEngine(lambda m: Answer("", 0.5, error="turned down"))
    got = StepsEngine(first, "sketch").answer(asked)
    assert got.text == "" and got.error == "turned down" and len(first.calls) == 1


def test_it_says_its_plan_and_refuses_an_unknown_one_or_batches():
    inner = ScriptedEngine()
    assert StepsEngine(inner, "sketch").settings() == {**inner.settings(), "steps": "sketch"}
    assert StepsEngine(inner, "body").settings()["steps"] == "body"
    with pytest.raises(ValueError, match="no step plan"):
        StepsEngine(inner, "nope")
    inner.batch_size = 4
    with pytest.raises(ValueError, match="one prompt at a time"):
        StepsEngine(inner, "sketch")


def test_the_row_names_its_plan():
    args = parser().parse_args(["run", "--engine", "local", "--steps", "sketch"])
    assert default_row(args).endswith("-0shot-steps-sketch")
    assert default_row(parser().parse_args(["run", "--engine", "local", "--steps", "body"])).endswith("-0shot-steps-body")


@needs_gkod
def test_a_row_asks_creates_in_steps_and_scores_the_last_answer(tmp_path):
    hashes = make_set(tmp_path / "sets")
    kw = {"results": tmp_path / "results", "sets_dir": tmp_path / "sets", "hashes": hashes, "log": lambda line: None}
    inner = ScriptedEngine(two_turns)
    run_row(StepsEngine(inner, "sketch"), "steps", "dev", **kw)
    assert len(inner.calls) == 2 * 3 + 1
    records = {r["id"]: r for r in read_records(kw["results"], "steps", "dev")}
    assert all(r["scores"]["right_part"] for r in records.values())
    assert records["d-1"]["engine_meta"]["steps"][0]["text"] == SKETCH
    assert "Step 1:" in records["d-1"]["prompt"]["user"] and records["d-1"]["prompt"]["next"][0].startswith("Step 2:")
    assert "next" not in records["de-1"]["prompt"] and "Step 1:" not in records["de-1"]["prompt"]["user"]
    # the plan is part of the row: it cannot go on in one turn
    assert json.loads((row_dir(kw["results"], "steps", "dev") / "run.json").read_text())["engine"]["steps"] == "sketch"
    with pytest.raises(RowMismatch, match="engine settings"):
        run_row(ScriptedEngine(echo_reference), "steps", "dev", **kw)
    with pytest.raises(ValueError, match="zero-shot"):
        run_row(StepsEngine(ScriptedEngine(), "sketch"), "shots", "dev", shots=3, **kw)


@needs_gkod
def test_a_step_by_step_runs_curve_asks_in_steps_from_step_0(toy):  # noqa: F811
    run = make_run(toy["tmp"] / "adapters" / "stepped", steps=(50,))
    record = json.loads((run / "run.json").read_text())
    record["rows_meta"] = {"steps": {"plan": "sketch"}}
    (run / "run.json").write_text(json.dumps(record))

    class Stepped(Maker):
        def __call__(self, adapter, batch):
            engine = super().__call__(adapter, batch)
            engine.script = two_turns
            return engine

    curve = cv.run_curve(run, "mini", make_engine=Stepped(), **toy["kw"])
    assert [p["row"] for p in curve["points"]] == ["mini-base-toy-steps-sketch", "mini-stepped-s0000050"]
    assert [p["right_part"]["k"] for p in curve["points"]] == [3, 3] and curve["settings"]["steps"] == "sketch"
    with pytest.raises(cv.CurveError, match="one prompt at a time"):
        cv.run_curve(run, "mini", make_engine=Stepped(), batch=4, **toy["kw"])
