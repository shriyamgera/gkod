"""Stage the picked adapter for Hugging Face, and upload it only when asked.

    ml/.venv/bin/python ml/scripts/publish-model.py                         # stage and list, upload nothing
    HF_TOKEN=... ml/.venv/bin/python ml/scripts/publish-model.py --push --repo <user>/gkod-openscad-1.5b

The staged folder holds the adapter weights, its config with the base model named by its Hugging Face id instead of
our local path, the system prompt it was trained with (read from its own training rows), the model card
(ml/model-card/README.md) and a sha256 list. Nothing else from the repo goes up: no training rows, no data sets.

An upload makes a private repo unless --public is given, so the owner can look at it before anyone else can.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
BASE_ID = "Qwen/Qwen2.5-Coder-1.5B-Instruct"
SYSTEM_SHA256 = "0a80c198edc31dbf6c84c3c7d5c8a14105d4b1e6ab04a75949cd7d721d2745f1"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def system_prompt(rows: Path) -> str:
    """The system message of the first training row, which every row shares; refused if it is not the site's."""
    with rows.open() as f:
        row = json.loads(f.readline())
    text = next(m["content"] for m in row["messages"] if m["role"] == "system")
    got = hashlib.sha256(text.encode()).hexdigest()
    if got != SYSTEM_SHA256:
        raise SystemExit(f"{rows}: system prompt sha256 {got}, expected the site's {SYSTEM_SHA256}")
    return text


def public_config(path: Path) -> dict:
    """The adapter config with our local model path replaced by the base model's id."""
    config = json.loads(path.read_text())
    config["model"] = BASE_ID
    if isinstance(config.get("plan"), dict):
        config["plan"]["model"] = BASE_ID
    return config


def stage(adapter: Path, rows: Path, card: Path, out: Path) -> list[Path]:
    weights = adapter / "adapters.safetensors"
    for need in (weights, adapter / "adapter_config.json", rows, card):
        if not need.is_file():
            raise SystemExit(f"missing {need}")
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    shutil.copyfile(weights, out / "adapters.safetensors")
    (out / "adapter_config.json").write_text(json.dumps(public_config(adapter / "adapter_config.json"), indent=2) + "\n")
    (out / "system-prompt.txt").write_text(system_prompt(rows))
    shutil.copyfile(card, out / "README.md")
    files = sorted(p for p in out.iterdir() if p.is_file())
    (out / "SHA256SUMS").write_text("".join(f"{sha256(p)}  {p.name}\n" for p in files))
    return files + [out / "SHA256SUMS"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--adapter", type=Path, default=REPO / "adapters/run1-insurance/at/0000699")
    parser.add_argument("--rows", type=Path, default=REPO / "data/train-rows/run1-insurance/train.jsonl")
    parser.add_argument("--card", type=Path, default=REPO / "ml/model-card/README.md")
    parser.add_argument("--out", type=Path, default=REPO / "results/hf-staging/gkod-run1-s699")
    parser.add_argument("--push", action="store_true", help="upload the staged folder (needs HF_TOKEN and --repo)")
    parser.add_argument("--repo", help="Hugging Face repo id, such as <user>/gkod-openscad-1.5b")
    parser.add_argument("--public", action="store_true", help="make a new repo public (default: private)")
    args = parser.parse_args()

    files = stage(args.adapter, args.rows, args.card, args.out)
    print(f"staged in {args.out}:")
    for p in files:
        print(f"  {p.name:22} {p.stat().st_size:>12,} bytes")
    if not args.push:
        print("nothing uploaded (add --push --repo <id> to upload)")
        return 0

    token = os.environ.get("HF_TOKEN")
    if not args.repo or not token:
        print("--push needs --repo and an HF_TOKEN in the environment")
        return 1
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    from huggingface_hub import HfApi

    api = HfApi(token=token)
    api.create_repo(args.repo, repo_type="model", private=not args.public, exist_ok=True)
    api.upload_folder(repo_id=args.repo, folder_path=str(args.out), commit_message="GKod adapter, run 1 step 699")
    print(f"uploaded to https://huggingface.co/{args.repo} ({'public' if args.public else 'private'} if new)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
