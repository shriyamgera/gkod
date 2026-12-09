"""Download a base model at a pinned revision into ml/models/ and check its weights against their sha256.

    ml/.venv/bin/python ml/scripts/fetch-model.py                      # the 1.5B model every run so far uses
    ml/.venv/bin/python ml/scripts/fetch-model.py --model qwen3-4b-instruct-2507-8bit

The 1.5B weights are Qwen's own bf16 release. mlx-lm reads these safetensors directly, so nothing is converted and the
file on disk is byte for byte the one Qwen published.

The 4B model is for the base-model test (PLAN.md, GPU queue item 4). Qwen's own bf16 release is 8.0 GB: on this Mac it
would leave less than the 8 GB that must stay free, and training it needs about 11 GB of the 16 GB memory. So the test
uses the mlx-community 8-bit copy of that release (4.3 GB, made with mlx-lm's convert; its tokenizer.json is byte for
byte Qwen's), and LoRA trains on top of the 8-bit weights.

The vision model (qwen3-vl-4b-instruct-8bit) is for run 6's reader check: does a small local model that can see
make better parts when it also gets a picture of the right part? It runs through mlx-vlm, in its own venv
(ml/.venv-vlm), so the venv every scored row uses stays as it is. The 2B vision model (qwen3-vl-2b-instruct-bf16) is
the base for run 10, which trains our model to read pictures of parts.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import sys
from pathlib import Path

MODELS = {
    "qwen2.5-coder-1.5b-instruct": {
        "repo": "Qwen/Qwen2.5-Coder-1.5B-Instruct",
        "revision": "2e1fd397ee46e1388853d2af2c993145b0f1098a",
        "license": "Apache-2.0",
        "weights_sha256": "c1b9b30e907950516ba3c646bdf570d8084c25a6410a0cdca80cf04b11bc13a8",
        "weights_bytes": 3_087_467_144,
    },
    "qwen3-4b-instruct-2507-8bit": {
        "repo": "mlx-community/Qwen3-4B-Instruct-2507-8bit",
        "revision": "0e42af58449718de7931ee04f28191fbe6c43a56",
        "license": "Apache-2.0",
        "weights_sha256": "a6d98b6b22bd3928f0a9e38aea84c085e678bba1e03d028f21cbf6e0f6ed9f2c",
        "weights_bytes": 4_274_158_989,
        "made_from": "Qwen/Qwen3-4B-Instruct-2507@cdbee75f17c01a7cc42f958dc650907174af0554",
    },
    "qwen3-vl-4b-instruct-8bit": {
        "repo": "mlx-community/Qwen3-VL-4B-Instruct-8bit",
        "revision": "0943db6e15185b86be368d3cf0704aec740b142b",
        "license": "Apache-2.0",
        "weights_sha256": "49313ba7eb04191cb38fff8486ff87436d5fb6dcbb3eb9a32df250b0bef7f60d",
        "weights_bytes": 5_104_903_807,
        "made_from": "Qwen/Qwen3-VL-4B-Instruct (mlx-vlm 0.3.4 convert, 8-bit, group size 64)",
    },
    "qwen3-vl-2b-instruct-bf16": {
        "repo": "mlx-community/Qwen3-VL-2B-Instruct-bf16",
        "revision": "c8a67a84327484ba87f5ec4f8fb927cdafd791aa",
        "license": "Apache-2.0",
        "weights_sha256": "dee5597bd93e1b639729d85369ebe941e64030cfb7c5f3bd28d8643173ef6248",
        "weights_bytes": 4_255_139_955,
        "made_from": "Qwen/Qwen3-VL-2B-Instruct (bf16, mlx-vlm convert)",
    },
}
DEFAULT = "qwen2.5-coder-1.5b-instruct"
WEIGHTS = "model.safetensors"

ML = Path(__file__).resolve().parent.parent
MIN_FREE_AFTER = 8 * 1024**3


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--model", choices=sorted(MODELS), default=DEFAULT)
    args = parser.parse_args()
    spec = MODELS[args.model]
    repo, revision = spec["repo"], spec["revision"]
    dest = ML / "models" / args.model
    weights = dest / WEIGHTS
    if weights.exists() and weights.stat().st_size == spec["weights_bytes"] and sha256(weights) == spec["weights_sha256"]:
        print(f"{repo}@{revision[:7]} is already in {dest} and its weights match.")
        return 0
    dest.parent.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(dest.parent).free
    if free - spec["weights_bytes"] < MIN_FREE_AFTER:
        print(f"Not enough disk: {free / 1e9:.1f} GB free, and at least 8 GB must stay free after the download.")
        return 1

    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    from huggingface_hub import snapshot_download

    snapshot_download(repo_id=repo, revision=revision, local_dir=dest)
    got = sha256(weights)
    if got != spec["weights_sha256"]:
        print(f"{WEIGHTS} has sha256 {got}, expected {spec['weights_sha256']}. Delete {dest} and try again.")
        return 1
    print(f"{repo}@{revision[:7]} ({spec['license']}) is in {dest}; {WEIGHTS} sha256 matches.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
