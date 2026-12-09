"""Stage the browser (ONNX) copy of our model for Hugging Face, and upload it only when asked.

    ml/.venv/bin/python ml/scripts/publish-browser-model.py --model ml/models/gkod-run1-s699-onnx-int8
    HF_TOKEN=... ml/.venv/bin/python ml/scripts/publish-browser-model.py --model ... --push --repo <user>/<name> --public

The staged folder holds what the site's worker downloads (model.onnx, model.onnx.data, genai_config.json,
tokenizer.json, tokenizer_config.json), the chat template, the system prompt the model was trained with (checked
against the site's, as for the adapter), the browser copy's model card (ml/model-card/browser/README.md) and a sha256
list. Nothing else from the repo goes up. The site can only download
from a public repo, so --public is needed before the site points at it; without it a new repo is private, so the owner
can look at it first.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import os
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
FILES = ["model.onnx", "model.onnx.data", "genai_config.json", "tokenizer.json", "tokenizer_config.json", "chat_template.jinja"]


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 22), b""):
            h.update(block)
    return h.hexdigest()


def system_prompt(rows: Path) -> str:
    """The adapter publisher's check: the training rows' system message, refused if it is not the site's."""
    spec = importlib.util.spec_from_file_location("publish_model", Path(__file__).with_name("publish-model.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.system_prompt(rows)


def stage(model: Path, rows: Path, card: Path, out: Path) -> list[Path]:
    for need in [*(model / name for name in FILES), rows, card]:
        if not need.is_file():
            raise SystemExit(f"missing {need}")
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    for name in FILES:
        # a hard link, not a copy: the weights are about a gigabyte
        try:
            os.link(model / name, out / name)
        except OSError:
            shutil.copyfile(model / name, out / name)
    (out / "system-prompt.txt").write_text(system_prompt(rows))
    shutil.copyfile(card, out / "README.md")
    files = sorted(p for p in out.iterdir() if p.is_file())
    (out / "SHA256SUMS").write_text("".join(f"{sha256(p)}  {p.name}\n" for p in files))
    return files + [out / "SHA256SUMS"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--model", type=Path, required=True, help="an export of ml/scripts/export-onnx.sh")
    parser.add_argument("--rows", type=Path, default=REPO / "data/train-rows/run1-insurance/train.jsonl")
    parser.add_argument("--card", type=Path, default=REPO / "ml/model-card/browser/README.md")
    parser.add_argument("--out", type=Path, default=REPO / "results/hf-staging/gkod-run1-s699-browser")
    parser.add_argument("--push", action="store_true", help="upload the staged folder (needs HF_TOKEN and --repo)")
    parser.add_argument("--repo", help="Hugging Face repo id")
    parser.add_argument("--public", action="store_true", help="make a new repo public (default: private)")
    args = parser.parse_args()

    files = stage(args.model, args.rows, args.card, args.out)
    print(f"staged in {args.out}:")
    for p in files:
        print(f"  {p.name:22} {p.stat().st_size:>14,} bytes")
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
    api.upload_folder(repo_id=args.repo, folder_path=str(args.out), commit_message="GKod browser copy, run 1 step 699")
    print(f"uploaded to https://huggingface.co/{args.repo} ({'public' if args.public else 'private'} if new)")
    print(f"the site's address: https://huggingface.co/{args.repo}/resolve/main/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
