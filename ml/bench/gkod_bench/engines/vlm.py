"""A local model that can see, through mlx-vlm: run 6's reader check. Does a small model that reads pictures make better
parts when a create comes with a picture of the right part (the best case), than from the words alone?

The same model answers both arms, so the only difference is the picture. Greedy decoding, one prompt at a time, the
site's system prompt and the model's own chat template; a picture goes after the request's words, in the user turn,
as the site sends one. mlx-vlm lives in its own venv (ml/.venv-vlm), so the venv every other row uses stays as it is:

    ml/.venv-vlm/bin/python -m gkod_bench run --engine vlm --model ml/models/qwen3-vl-4b-instruct-8bit \\
        --split dev --subset picture-test [--picture reference]
"""

from __future__ import annotations

import hashlib
import time
from pathlib import Path

from gkod_bench.engines.base import Answer
from gkod_bench.engines.local import _fix_mac_version, _sha256
from gkod_bench.paths import REPO
from gkod_bench.prompts import Messages


def picture_path(image: dict) -> str:
    """The picture's file, refused if it changed since the row recorded it."""
    path = Path(image["path"])
    path = path if path.is_absolute() else REPO / path
    if hashlib.sha256(path.read_bytes()).hexdigest() != image["sha256"]:
        raise ValueError(f"The picture {path} changed since it was made.")
    return str(path)


class VisionEngine:
    kind = "vlm"
    with_tools = False
    # it can take a picture with a create (a picture row)
    takes_images = True

    def __init__(self, model: Path, max_tokens: int = 1024, adapter: Path | None = None):
        model = Path(model)
        weights = model / "model.safetensors"
        if not weights.exists():
            raise FileNotFoundError(f"No model weights in {model}. Fetch the model first (ml/scripts/fetch-model.py).")
        adapter_weights = Path(adapter) / "adapters.safetensors" if adapter else None
        if adapter_weights is not None and not adapter_weights.exists():
            raise FileNotFoundError(f"No adapter weights in {adapter}.")
        _fix_mac_version()
        import mlx.core as mx
        import mlx_vlm
        from mlx_vlm import load

        self._mx = mx
        self.max_tokens = max_tokens
        self.model, self.processor = load(str(model), **({"adapter_path": str(adapter)} if adapter else {}))
        self._settings = {
            "engine": "vlm",
            "model": model.name,
            "weights_sha256": _sha256(weights),
            **({"adapter": str(adapter), "adapter_sha256": _sha256(adapter_weights)} if adapter_weights is not None else {}),
            "decoding": "greedy",
            "temperature": 0.0,
            "max_tokens": max_tokens,
            "chat_template": "the model's own (mlx_vlm.apply_chat_template), picture after the words in the user turn",
            "mlx_vlm": mlx_vlm.__version__,
            "mlx": mx.__version__,
        }

    def settings(self) -> dict:
        return dict(self._settings)

    def prompt_text(self, messages: Messages) -> str:
        from mlx_vlm import apply_chat_template

        chat = [{"role": "system", "content": messages.system}, *messages.turns]
        return apply_chat_template(self.processor, self.model.config, chat, num_images=len(messages.images))

    def answer(self, messages: Messages) -> Answer:
        from mlx_vlm import generate

        if messages.images and len(messages.turns) != 1:
            raise ValueError("A picture goes with a zero-shot create only.")
        images = [picture_path(image) for image in messages.images]
        prompt = self.prompt_text(messages)
        started = time.perf_counter()
        out = generate(self.model, self.processor, prompt, image=images or None, max_tokens=self.max_tokens, temperature=0.0, verbose=False)
        seconds = time.perf_counter() - started
        meta = {
            "prompt_tokens": out.prompt_tokens,
            "generation_tokens": out.generation_tokens,
            "prompt_tps": round(out.prompt_tps, 1),
            "generation_tps": round(out.generation_tps, 1),
            "peak_memory_gb": round(out.peak_memory, 3),
            "finish_reason": out.finish_reason,
            "pictures": len(images),
        }
        return Answer(text=out.text, seconds=seconds, meta=meta)

    def close(self) -> None:
        self.model = self.processor = None
        self._mx.clear_cache()
