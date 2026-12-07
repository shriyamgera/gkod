import argparse
import hashlib
import sys
import types

import pytest

from gkod_bench.cli import default_row
from gkod_bench.engines.vlm import VisionEngine, picture_path
from gkod_bench.prompts import Messages


def _image(tmp_path, data=b"png bytes"):
    path = tmp_path / "iso.png"
    path.write_bytes(data)
    return {"view": "iso", "path": str(path), "mime_type": "image/png", "sha256": hashlib.sha256(data).hexdigest(), "width": 8, "height": 8}


def test_a_picture_must_be_the_one_the_row_recorded(tmp_path):
    image = _image(tmp_path)
    assert picture_path(image) == image["path"]
    (tmp_path / "iso.png").write_bytes(b"other bytes")
    with pytest.raises(ValueError, match="changed"):
        picture_path(image)


def test_the_row_name_says_vision_model_subset_and_picture():
    args = argparse.Namespace(engine="vlm", model="ml/models/qwen3-vl-4b-instruct-8bit", shots=0, subset="picture-test", picture=None)
    assert default_row(args) == "vlm-qwen3-vl-4b-instruct-8bit-0shot-picture-test"
    args.picture, args.picture_views, args.picture_size = "reference", "iso", 1024
    assert default_row(args).startswith("vlm-qwen3-vl-4b-instruct-8bit-0shot-picture-test-pic-reference")


def test_the_engine_sends_the_system_prompt_the_words_and_the_pictures(tmp_path, monkeypatch):
    seen = {}

    def apply_chat_template(processor, config, chat, num_images=0):
        seen["chat"], seen["num_images"] = chat, num_images
        return "PROMPT"

    def generate(model, processor, prompt, image=None, max_tokens=0, temperature=None, verbose=False):
        seen.update(prompt=prompt, image=image, max_tokens=max_tokens, temperature=temperature)
        return types.SimpleNamespace(text="```openscad\ncube(1);\n```", prompt_tokens=10, generation_tokens=5, prompt_tps=1.0,
                                     generation_tps=2.0, peak_memory=3.0, finish_reason="stop")

    monkeypatch.setitem(sys.modules, "mlx_vlm", types.SimpleNamespace(apply_chat_template=apply_chat_template, generate=generate))
    engine = object.__new__(VisionEngine)
    engine.model, engine.processor, engine.max_tokens = types.SimpleNamespace(config={}), None, 1024
    image = _image(tmp_path)
    messages = Messages(system="SYSTEM", turns=[{"role": "user", "content": "Make this part: a plate"}], images=(image,))
    answer = engine.answer(messages)
    assert seen["chat"][0] == {"role": "system", "content": "SYSTEM"} and seen["chat"][1]["content"] == "Make this part: a plate"
    assert seen["num_images"] == 1 and seen["image"] == [image["path"]] and seen["temperature"] == 0.0 and seen["max_tokens"] == 1024
    assert answer.text.startswith("```openscad") and answer.meta["pictures"] == 1 and answer.meta["finish_reason"] == "stop"
    text_only = engine.answer(Messages(system="SYSTEM", turns=[{"role": "user", "content": "Make this part: a plate"}]))
    assert seen["num_images"] == 0 and seen["image"] is None and text_only.meta["pictures"] == 0
