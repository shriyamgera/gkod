"""Saved answers played back through the benchmark: the classic-ML and hybrid answers are scored exactly like the models'."""

import json

import pytest

from gkod_bench.cli import default_row, parser
from gkod_bench.engines.replay import ReplayEngine, turns_key
from gkod_bench.prompts import Messages


def answers_file(tmp_path, rows, header=None):
    path = tmp_path / "ml1-practice.jsonl"
    lines = [json.dumps({"header": header or {"model": "ml1", "commit": "0" * 40}})] + [json.dumps(r) for r in rows]
    path.write_text("\n".join(lines) + "\n")
    return path


def test_an_answer_is_found_by_its_whole_prompt_and_a_missing_one_is_not_done(tmp_path):
    msgs = Messages(system="SYS", turns=[{"role": "user", "content": "Make this part: a plate"}])
    other = Messages(system="SYS", turns=[{"role": "user", "content": "Make this part: a hook"}])
    path = answers_file(tmp_path, [{"key": turns_key(msgs), "text": "```openscad\ncube(1);\n```", "seconds": 0.002, "meta": {"signature": "plate"}}])
    engine = ReplayEngine(path)
    a = engine.answer(msgs)
    assert a.text.startswith("```openscad") and a.seconds == 0.002 and a.meta == {"signature": "plate"} and a.error is None
    # the same words under another system prompt, or another request, are not answered: the prompt stays not done
    assert engine.answer(Messages(system="OTHER", turns=msgs.turns)).text is None
    assert engine.answer(other).text is None
    s = engine.settings()
    assert s["engine"] == "replay" and s["answers"] == 1 and s["source"]["model"] == "ml1" and len(s["answers_sha256"]) == 64


def test_a_file_without_a_header_or_with_a_repeated_key_is_refused(tmp_path):
    bad = tmp_path / "bad.jsonl"
    bad.write_text(json.dumps({"key": "a", "text": "x"}) + "\n")
    with pytest.raises(ValueError, match="header"):
        ReplayEngine(bad)
    with pytest.raises(ValueError, match="repeated key"):
        ReplayEngine(answers_file(tmp_path, [{"key": "a", "text": "x"}, {"key": "a", "text": "y"}]))


def test_the_row_is_named_after_the_answers_file(tmp_path):
    path = answers_file(tmp_path, [])
    args = parser().parse_args(["run", "--engine", "replay", "--answers", str(path)])
    assert default_row(args) == "replay-ml1-practice"
