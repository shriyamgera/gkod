"""The prompts for scoring the browser (ONNX) copy of our model: the first N practice requests, built exactly as
`gkod_bench run` builds them (zero-shot), each with its replay key, the full prompt text from the model's own chat
template and its token ids. The browser harness (e2e/onnx/answer.mjs) answers them and writes a replay file, which
`gkod_bench run --engine replay` scores like any other row.

    ml/.venv/bin/python ml/scripts/onnx-prompts.py --limit 50 --out results/onnx/practice-50.jsonl

Practice requests only: never dev, test or the real set.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "ml" / "bench"))

from gkod_bench.data import load_split  # noqa: E402
from gkod_bench.engines.replay import turns_key  # noqa: E402
from gkod_bench.gkod import Gkod  # noqa: E402
from gkod_bench.prompts import build  # noqa: E402


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--model", default="ml/models/gkod-run1-s699-fused", help="a folder with the model's tokenizer and chat template")
    p.add_argument("--limit", type=int, default=50)
    p.add_argument("--out", required=True)
    args = p.parse_args()

    from transformers import AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(REPO / args.model)
    items, _ = load_split("practice")
    items = items[: args.limit]
    gkod = Gkod(workers=1)
    try:
        prompts = build(gkod, items)
    finally:
        gkod.close()

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w") as f:
        for item in items:
            m = prompts[item.id]
            chat = [{"role": "system", "content": m.system}, *m.turns]
            text = tokenizer.apply_chat_template(chat, add_generation_prompt=True, tokenize=False)
            ids = tokenizer(text, add_special_tokens=False)["input_ids"]
            line = {"key": turns_key(m), "id": item.id, "task": item.task, "chat": chat, "text": text, "ids": ids}
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
    print(f"{len(items)} practice prompts -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
