"""Answer the prompts from onnx-prompts.py with the ONNX copy of our model, on the CPU through onnxruntime-genai, and
write a replay file for `gkod_bench run --engine replay`. Greedy, up to 1024 new tokens, one prompt at a time: the rules
the scored rows use. The same ONNX file runs in the browser on WebGPU; this checks the 4-bit weights on their own.

    ml/.venv-onnx/bin/python ml/scripts/onnx-answers.py --model ml/models/gkod-run1-s699-onnx-webgpu \
        --prompts results/onnx/practice-50.jsonl --out results/onnx/answers-cpu.jsonl

Needs the export venv (ml/.venv-onnx, see ml/scripts/export-onnx.sh).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from pathlib import Path

MAX_TOKENS = 1024


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 22), b""):
            h.update(block)
    return h.hexdigest()


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--model", required=True)
    p.add_argument("--prompts", required=True)
    p.add_argument("--out", required=True)
    args = p.parse_args()

    import onnxruntime_genai as og

    folder = Path(args.model)
    config = og.Config(str(folder))
    config.clear_providers()  # the CPU
    model = og.Model(config)
    tokenizer = og.Tokenizer(model)
    eos = set(json.loads((folder / "genai_config.json").read_text())["model"]["eos_token_id"])
    prompts = [json.loads(line) for line in Path(args.prompts).read_text().splitlines() if line.strip()]

    header = {
        "model": str(folder),
        "model_sha256": sha256(folder / "model.onnx.data"),
        "graph_sha256": sha256(folder / "model.onnx"),
        "runtime": f"onnxruntime-genai {og.__version__}, CPU",
        "decoding": f"greedy, up to {MAX_TOKENS} new tokens, one prompt at a time",
    }
    lines = [{"header": header}]
    for n, line in enumerate(prompts, 1):
        ids = tokenizer.encode(line["text"])
        params = og.GeneratorParams(model)
        params.set_search_options(do_sample=False, max_length=len(ids) + MAX_TOKENS)
        gen = og.Generator(model, params)
        gen.append_tokens(ids)
        started = time.perf_counter()
        out: list[int] = []
        while not gen.is_done():
            gen.generate_next_token()
            out.append(int(gen.get_next_tokens()[0]))
        seconds = time.perf_counter() - started
        finish = "stop" if out and out[-1] in eos else "length"
        text = tokenizer.decode([t for t in out if t not in eos])
        lines.append({"key": line["key"], "id": line["id"], "text": text, "seconds": round(seconds, 3), "meta": {"tokens": len(out), "finish": finish}})
        print(f"{n}/{len(prompts)} {line['id']} {len(out)} tokens {seconds:.1f}s {finish}", flush=True)
        del gen

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in lines))
    print(f"{len(prompts)} answers -> {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
