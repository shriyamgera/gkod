"""The two rules of the LLM + classic model hybrid, and that it never reads a score that needs the reference part."""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tree.hybrid import choose, combine  # noqa: E402

GOOD = {"scores": {"compiles": True, "checks_pass": True, "right_part": False}, "answer": "llm code", "status": "done", "timings": {"engine_s": 15.0}}
BAD = {"scores": {"compiles": False, "checks_pass": False, "right_part": True}, "answer": "llm code", "status": "done", "timings": {"engine_s": 15.0}}
ML = {"key": "k", "id": "a", "text": "ml code", "seconds": 0.004, "meta": {"site": {"compiles": True, "checks_pass": True}}}
FAILS = {**ML, "meta": {"site": {"compiles": True, "checks_pass": False}}}


def test_edits_go_to_the_classic_model_when_it_has_an_answer_that_passes_the_checks():
    assert choose("edit", ML, GOOD)[0] == "ml"
    assert choose("edit", FAILS, GOOD)[0] == "llm"
    source, why = choose("edit", {**ML, "text": "", "error": "the part on screen is not one this model knows"}, GOOD)
    assert source == "llm" and "not one this model knows" in why


def test_new_parts_stay_with_the_llm_unless_its_part_fails_the_checks_and_the_other_passes():
    assert choose("create", ML, GOOD)[0] == "llm"
    assert choose("create", ML, BAD)[0] == "ml"
    assert choose("create", FAILS, BAD)[0] == "llm"


def test_the_choice_never_looks_at_a_score_that_needs_the_reference():
    for right in (True, False):
        llm = {**GOOD, "scores": {**GOOD["scores"], "right_part": right, "iou": 0.2, "stated_sizes_match": right}}
        assert choose("create", ML, llm)[0] == "llm"
        worse = {**BAD, "scores": {**BAD["scores"], "right_part": right}}
        assert choose("create", ML, worse)[0] == "ml"


def test_the_combined_file_carries_the_prompt_key_and_where_each_answer_came_from():
    items = [SimpleNamespace(id="a", task="create"), SimpleNamespace(id="b", task="edit")]
    ml = {"a": ML, "b": {**ML, "id": "b", "key": "k2", "text": ""}}
    lines, why = combine(items, ml, {"a": BAD, "b": GOOD})
    assert [(x["key"], x["text"], x["meta"]["source"], x["seconds"]) for x in lines] == [("k", "ml code", "ml", 0.004), ("k2", "llm code", "llm", 15.0)]
    assert sum(why.values()) == 2
    with pytest.raises(ValueError, match="no finished answer"):
        combine(items, ml, {"a": BAD})
