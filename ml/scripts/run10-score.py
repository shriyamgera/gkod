"""Score run 10 once it has trained: pick its checkpoint by the logged rule, then make readings B to E.

    ml/.venv/bin/python ml/scripts/run10-score.py [--wait LOG] [--dry-run]

Everything follows ml/README.md "Run 10", items 5 and 6, and the two run 10 rows of ml/PICK_RULE.md, written before
training:

1. Every checkpoint (0000600 ... 0003000_adapters.safetensors, one every 75 updates) gets its own adapter folder,
   adapters/run10-pictures/at/<iteration>/, with the weights (a hard link) and the run's adapter_config.json.
2. Each checkpoint answers the 50 requests of the run10-pick subset (practice places 201 to 250) twice: picture and
   words, and picture only, the reference part drawn plain at 448 px, greedy, one at a time.
3. The checkpoint with the most exact parts over both rows is picked; a tie goes to the later one. The choice is
   written to results/run10/pick.json before any reading starts.
4. Readings on the first 200 practice requests (the run10-readings subset): B untrained Qwen3-VL-2B, picture and words; C the picked checkpoint,
   picture and words; D the picked checkpoint, picture only; E untrained, picture only. (A, run 1 words only, is its
   saved practice row.)

The benchmark resumes a row from where it stopped, so the script can be started again after a crash or a stop.
With --wait it first waits for the training log to say the run ended (the RUN10-EXIT line of the training script).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
BENCH = REPO / "ml" / "bench"
PY = REPO / "ml" / ".venv-vlm" / "bin" / "python"
BASE = REPO / "ml" / "models" / "qwen3-vl-2b-instruct-bf16"
RUN = REPO / "adapters" / "run10-pictures"
RESULTS = REPO / "results"
OUT = RESULTS / "run10"
CHECKPOINTS = (600, 1200, 1800, 2400, 3000)  # iterations (rows); 75, 150, 225, 300 and 375 updates
PICTURE = ["--picture", "reference", "--picture-size", "448"]


def say(line: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {line}", flush=True)


def wait_for(log: Path) -> None:
    say(f"waiting for the training to end ({log})")
    while True:
        text = log.read_text() if log.exists() else ""
        found = re.search(r"RUN10-EXIT (\d+)", text)
        if found:
            if found.group(1) != "0":
                raise SystemExit(f"training ended with exit code {found.group(1)}; nothing scored")
            say("training ended")
            return
        time.sleep(60)


def checkpoint_folder(iteration: int) -> Path:
    """adapters/run10-pictures/at/<iteration>: the checkpoint's weights and the run's adapter config."""
    weights = RUN / f"{iteration:07d}_adapters.safetensors"
    config = RUN / "adapter_config.json"
    for need in (weights, config):
        if not need.is_file():
            raise SystemExit(f"missing {need}")
    folder = RUN / "at" / f"{iteration:07d}"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / "adapters.safetensors"
    if not target.exists():
        os.link(weights, target)
    shutil.copyfile(config, folder / "adapter_config.json")
    return folder


def bench(row: str, adapter: Path | None, extra: list[str], dry: bool) -> None:
    cmd = [str(PY), "-m", "gkod_bench", "run", "--engine", "vlm", "--model", str(BASE), "--split", "practice",
           "--row", row, *PICTURE, *extra]
    if adapter is not None:
        cmd += ["--adapter", str(adapter)]
    say(" ".join(cmd[1:]))
    if dry:
        return
    env = {**os.environ, "DYLD_LIBRARY_PATH": "/opt/homebrew/opt/expat/lib"}
    subprocess.run(cmd, cwd=BENCH, env=env, check=True)


def exact(row: str) -> int:
    summary = RESULTS / row / "practice" / "summary.json"
    data = json.loads(summary.read_text())
    if not data.get("complete"):
        raise SystemExit(f"{row} is not complete ({data.get('done')} of {data.get('prompts')})")
    return int(data["overall"]["right_part"]["k"])


def pick(dry: bool, checkpoints: tuple[int, ...] = CHECKPOINTS) -> int:
    """Score every checkpoint on run10-pick and return the picked iteration (most exact over both rows; ties later)."""
    choice = OUT / "pick.json"
    if choice.exists():
        picked = json.loads(choice.read_text())["iteration"]
        say(f"checkpoint already picked: {picked}")
        return picked
    scores = {}
    for iteration in checkpoints:
        folder = checkpoint_folder(iteration) if not dry else RUN / "at" / f"{iteration:07d}"
        for kind, extra in (("words", []), ("only", ["--picture-only"])):
            bench(f"run10-pick-c{iteration:07d}-{kind}", folder, ["--subset", "run10-pick", *extra], dry)
        if not dry:
            scores[iteration] = {kind: exact(f"run10-pick-c{iteration:07d}-{kind}") for kind in ("words", "only")}
            say(f"checkpoint {iteration}: {scores[iteration]}")
    if dry:
        return checkpoints[-1]
    # the most exact parts over both rows; on a tie the later checkpoint (max over (total, iteration))
    picked = max(scores, key=lambda it: (scores[it]["words"] + scores[it]["only"], it))
    OUT.mkdir(parents=True, exist_ok=True)
    choice.write_text(json.dumps({
        "rule": "the most exact parts on run10-pick over two rows (picture and words, picture only); a tie goes to the later checkpoint",
        "checkpoints": list(checkpoints),
        "scores": {str(k): v for k, v in scores.items()},
        "iteration": picked,
        "updates": picked // 8,
        "adapter": str((RUN / "at" / f"{picked:07d}").relative_to(REPO)),
        "picked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }, indent=1) + "\n")
    say(f"picked checkpoint {picked} ({picked // 8} updates)")
    return picked


def readings(picked: int, dry: bool) -> None:
    adapter = RUN / "at" / f"{picked:07d}"
    first = ["--subset", "run10-readings"]
    bench("run10-reading-b-base-words", None, first, dry)
    bench("run10-reading-e-base-only", None, [*first, "--picture-only"], dry)
    bench(f"run10-reading-c-c{picked:07d}-words", adapter, first, dry)
    bench(f"run10-reading-d-c{picked:07d}-only", adapter, [*first, "--picture-only"], dry)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--wait", type=Path, help="the training log to wait on before scoring")
    parser.add_argument("--dry-run", action="store_true", help="print the benchmark commands, run nothing")
    parser.add_argument("--checkpoints", help="iterations to score, comma separated (default: all five); used when a checkpoint is missing")
    args = parser.parse_args()
    if args.wait and not args.dry_run:
        wait_for(args.wait)
    checkpoints = tuple(int(x) for x in args.checkpoints.split(",")) if args.checkpoints else CHECKPOINTS
    picked = pick(args.dry_run, checkpoints)
    readings(picked, args.dry_run)
    say("run 10 scored" if not args.dry_run else "dry run done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
