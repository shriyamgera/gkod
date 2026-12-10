# ml

The Python side of GKod: the benchmark harness ([bench/](bench)), the local model, the night-run script and, from
day 8, training. Everything here runs on the Mac (Apple silicon) in one virtualenv, `ml/.venv`.

## Setup

```sh
DYLD_LIBRARY_PATH="$(brew --prefix expat)/lib" /opt/homebrew/bin/python3.12 -m venv ml/.venv
DYLD_LIBRARY_PATH="$(brew --prefix expat)/lib" ml/.venv/bin/python -m pip install -r ml/requirements.txt -r ml/requirements-dev.txt -e ml/bench
ml/.venv/bin/python ml/scripts/fetch-model.py
```

Every pin is in [requirements.txt](requirements.txt) (mlx 0.32.4, mlx-lm 0.32.2, huggingface_hub 2.4.0,
transformers 5.23.0, matplotlib 3.11.2 for the learning-curve plot, and what they pull in). The tests also need
[requirements-dev.txt](requirements-dev.txt) (pytest 9.2.0) and the benchmark package (`-e ml/bench`), which the row
builder and its tests import; then `ml/.venv/bin/python -m pytest ml/train`. The row-builder tests also need Node and
the OpenSCAD web build (`npm ci`, `npm run fetch:openscad`); without them they skip as "gkod batch is not available".

On this Mac, Homebrew's Python 3.12 cannot load its XML module against the system's expat, and Python then also fails
to read the macOS version, which huggingface_hub needs. `DYLD_LIBRARY_PATH="$(brew --prefix expat)/lib"` in front of
the command fixes it. Run pip as `ml/.venv/bin/python -m pip`, not `ml/.venv/bin/pip`: the repo path has a space, so
pip's launcher goes through `/bin/sh`, and macOS drops `DYLD_*` settings for system programs (`/bin/sh`,
`/usr/bin/time`, `/usr/bin/env`, `caffeinate`).

## The local model

| | |
|---|---|
| Model | [Qwen/Qwen2.5-Coder-1.5B-Instruct](https://huggingface.co/Qwen/Qwen2.5-Coder-1.5B-Instruct) |
| Revision | `2e1fd397ee46e1388853d2af2c993145b0f1098a` (12 Jan 2025) |
| Licence | Apache-2.0 (its `LICENSE` file comes with the download) |
| Weights | `model.safetensors`, bf16, 3,087,467,144 bytes, sha256 `c1b9b30e907950516ba3c646bdf570d8084c25a6410a0cdca80cf04b11bc13a8` |
| Folder | `ml/models/qwen2.5-coder-1.5b-instruct` (git-ignored), 2.9 GB |

[scripts/fetch-model.py](scripts/fetch-model.py) downloads that revision, checks the weights' sha256, and refuses to
start if less than 8 GB of disk would be left. mlx-lm reads Qwen's bf16 safetensors directly, so nothing is converted:
the file on disk is the one Qwen published. The `mlx-community/Qwen2.5-Coder-1.5B-Instruct-bf16` conversion was not
used: it was made in September 2024 from an older revision, its chat template has a different default system line, and
it has no `generation_config.json`.

### Measured on this Mac

[scripts/smoke-local.py](scripts/smoke-local.py), 27 Nov 2026: five prompts from five fixed dev rows (create rows 0,
100, 200 and 275, so one per tier and a second new family, and edit row 0). Each prompt has the site's system prompt
and message wording, taken from [app/src/engine/prompts.ts](../app/src/engine/prompts.ts) itself. Zero-shot, greedy, at
most 2,048 answer tokens. The code is read by the site's rule ([bench/gkod_bench/extract.py](bench/gkod_bench/extract.py))
and compiled with the gkod command. This checks that the setup works. It is not a scored row.

M4 (10 cores), 16 GB, macOS 26.2, mlx 0.32.4, mlx-lm 0.32.2, bf16. The Mac was on battery (low power mode off).

| | |
|---|---|
| Load | 1.1 s (the weights had just been downloaded, so they were still in the disk cache; reading them cold from the SSD adds a few seconds) |
| Memory | 3.09 GB peak after loading, 3.33 to 3.43 GB peak while answering (MLX's own count) |
| Reading the prompt | 814 to 858 tokens/s (399 on the first prompt, while warming up) |
| Writing the answer, one prompt at a time | 29.0 to 29.7 tokens/s |
| Writing the answers, prompts in a batch | 26.6 tokens/s for 1, 83.9 for 4 and 144.4 for 8 at once, all answers counted (8 dev create prompts, 300 tokens each, peak 3.77 GB at 8) |

| Row | Tier | Family | Prompt tokens | Answer tokens | Seconds | Compiles |
|---|---|---|---|---|---|---|
| s201-000006 | t1 | battery_holder | 433 | 371 | 13.9 | yes |
| s202-000058 | t2 | channel | 438 | 270 | 9.7 | no: no code found |
| s203-000001 | t3 | comb | 446 | 2,048 (limit) | 71.3 | no: syntax error |
| s203-000759 | t3 | coaster | 417 | 163 | 6.0 | yes |
| e204-000000 | edit | divider | 655 | 175 | 6.7 | yes |

3 of 5 compiled. The channel answer had code but no opening fence, only a closing one, so the site's rule finds an
empty block and no code. The comb answer repeated the same `translate` and `cube` lines until it hit the 2,048-token
limit, and the cut-off code does not parse. Compiling says nothing about whether a part is right: the battery holder
compiles and passes every print check, but it wraps its battery-sized cylinders in one `hull()`, so it is a solid block
with no sockets at all.

## Night runs

[scripts/night-run.py](scripts/night-run.py) runs one long job overnight:

```sh
DYLD_LIBRARY_PATH="$(brew --prefix expat)/lib" ml/.venv/bin/python ml/scripts/night-run.py --name NAME [options] -- COMMAND [ARGS ...]
```

- **Awake.** `caffeinate -dimsu -w <its own pid>` holds the Mac awake (display, idle, disk and system sleep, on AC
  power) until the script exits, through the command and any restart. caffeinate watches the script instead of
  starting the command itself, because macOS drops `DYLD_*` settings for anything a system program starts.
- **Log.** Everything the command prints (colour codes taken out) and every step of the script, with times, go to
  `results/logs/<yyyymmdd>-<hhmmss>-<name>.log`: the command, folder, repo commit, Python version, free disk and power
  come first.
- **Disk.** Free disk is checked every 3 minutes (`--disk-every`). Under 5 GB (`--min-free-gb`) the command gets
  SIGTERM, then SIGKILL after 2 minutes (`--grace`) if it is still running, and the run stops. It is not restarted.
  It also will not start under 5 GB.
- **Crashes.** Any exit code but 0 is a crash. The command is started again after 30 s (`--restart-wait`), up to 3
  times (`--max-restarts`). `results/logs/<name>.state.json` remembers the run (status, restarts, logs, losses, best
  checkpoint), so starting the same `--name` again after the Mac or the script died resumes it; a finished run is not
  run again unless `--fresh` is given. The command itself must carry on from where it stopped (the benchmark skips
  rows it has already written).
- **Training checkpoints.** With `--checkpoints DIR`, only the last two step checkpoints (`0000200_adapters.safetensors`
  and so on) and the one with the lowest validation loss are kept; the rest are deleted at every disk check and at the
  end, and `best.json` names the best. The losses are read from the trainer's output (mlx-lm's validation lines) or
  from `val_loss.jsonl` in that folder. A checkpoint's loss is the one reported at its own step, so set `--save-every`
  equal to `--steps-per-eval`. `--resume-args` adds arguments on a restart, with `{checkpoint}` and `{step}` taken
  from the newest checkpoint. Plain `mlx_lm.lora --resume-adapter-file` loads the weights but counts steps from 1 again
  with a new optimizer, so day 8's trainer ([train/train.py](train/train.py)) takes the start step itself.
  `--keep-all` keeps every checkpoint instead (for a learning curve); `best.json` still names the lowest loss.
- **Power.** It refuses to start on battery unless `--allow-battery` is given.
- **Stopping.** Ctrl-C (or SIGTERM to the script) stops the command the same way and ends the run. Closing the
  terminal window does not. The window's hang-up (SIGHUP) goes to the whole job: the script ignores it, caffeinate runs
  in its own session so it never gets it, and the command runs in its own session too; the script then stops writing
  to the terminal and keeps the log. A wrapper that runs several rows must ignore the hang-up itself, as
  [night-baseline.sh](scripts/night-baseline.sh) does with `trap '' HUP`, or it dies and the next row never starts.
  Keep the lid open; macOS sleeps on a closed lid whatever caffeinate asks.

Exit codes: 0 finished, 1 still failing after the restarts, 2 could not start, 3 stopped for low disk, 130 stopped by
the owner.

`pytest ml/train` runs it on short dummy commands: a command that checks caffeinate is holding the Mac awake, a crash
and a restart, giving up, a missing command, too little disk before the start, the disk filling up during a run, a
command that ignores SIGTERM, battery, Ctrl-C, a closed terminal, the window's hang-up sent to the whole job of the
real night-baseline.sh with dummy rows (the first row finishes still held awake and the second row runs), a fake
trainer that crashes and resumes from its newest checkpoint while the last two and the best are kept (and, with
`--keep-all`, all of them), and a run started again after the script died. These tests need macOS (caffeinate, pmset)
and skip elsewhere.

## Training

LoRA fine-tuning of the local model with mlx-lm, on the Mac. Three parts: build the rows, train under the night-run
script, and pick checkpoints by [PICK_RULE.md](PICK_RULE.md), which was committed before any training.

### Configs

[configs/base.toml](configs/base.toml) holds what every run shares. A run's own file names it with `extends` and adds
its row groups and its learning settings, which have no default on purpose. Run 1 is
[configs/run1-insurance.toml](configs/run1-insurance.toml), the Insurance-first plan: plain LoRA on frozen v1 train
rows, no generator changes.

| Setting | Run 1 |
|---|---|
| Rows | v1 train only. Weights at full size: 300 creates per family (4,500) and 1,200 edits toward the weak kinds (add 280, remove 330, count 260, scale 160, size 100, move 40, hole size 30). Run 1 asks for 5,600 rows (`[rows] count`, from the probe below) and gets 5,592 (below), one pass; `--rows` overrides it. |
| LoRA | rank 16, scale 20, dropout 0.05, on all 7 projections of the last 16 of the 28 blocks |
| Optimizer | Adam, learning rate 2e-5 (scale x rate = 4e-4), linear warmup over 5% of the steps from 1e-6, cosine decay to 2e-6 at the last step |
| Batch | 8 rows a step (an optimizer update): batch size 1 x gradient accumulation 8 (the probe below picked batch 1) |
| Loss | on the answer and its end (`<|im_end|>` and the newline after it) only (`mask_prompt`, with the padding target mlx-lm's own batches add left out, below) |
| Length | at most 2,048 tokens a row; longer rows are refused when the rows are built, never cut |
| Checkpoints | every 50 steps (400 rows) and at the last step, all kept: 14 in run 1 (steps 50 to 650, and 699); the validation loss at the same steps and at step 0, over all 100 validation rows |
| Gradient checkpointing | on (without it one 2,000-token row peaked at 11.3 GB in the probe) |
| Seed | 0 |

Run 2 is [configs/run2-data.toml](configs/run2-data.toml), the Data-first plan. Everything in the table above is the
same (LoRA, optimizer, batch, loss, length, checkpoints, seed, 5,600 rows asked for, run 1's edit mix), so the change
between the two runs is the data:

- **Rare features raised.** The 1,462 extra train parts of `datagen sets extend` (`data/sets/v1-ext`, see
  [datagen/README.md](../datagen/README.md)) bring every (family, feature) of a training family to at least 150 parts
  (a rim on a plate went from 12 to 150, a shaft flat on a knob from 27 to 150). All of them are used, as
  `boost:<family>` groups (`[rows.boost]`), and the plain creates drop from 300 to 196 a family to make room.
- **Everyday wording.** The overlay of `datagen wording` (`data/wording/everyday-1`) words 45% of the parts the way a
  person types them ("pls make a wall shelf for my room, 138 mm wide ..."). A training create with an overlay line
  gets that request; validation rows keep their v1 words, so run 2's validation loss compares with run 1's.

### Building the rows

```sh
DYLD_LIBRARY_PATH="$(brew --prefix expat)/lib" ml/.venv/bin/python ml/train/build_rows.py \
  --config ml/configs/run1-insurance.toml --out data/train-rows/run1-insurance
```

[train/build_rows.py](train/build_rows.py) reads `data/sets/v1/train` only (checked against
[datagen/sets-v1.sha256](../datagen/sets-v1.sha256)) and the dev files only for their tree hashes. It writes, to
`--out` (git-ignored under `data/`):

- `train.jsonl`: chat rows `{"messages": [system, user, assistant]}`. The system prompt and the user words are the
  site's own, read at run time from [app/src/engine/prompts.ts](../app/src/engine/prompts.ts) through `gkod batch`,
  as the benchmark reads them. The answer is the generator's code in one `openscad` block.
- `valid.jsonl`: 100 fixed train rows, the same for every run so validation losses compare: 5 creates from each of
  the 15 families and 25 edits round-robin over the 7 kinds, by their own salt. No run trains on them; no dev row is
  ever one. No run trains on a row made from the same part either: every v1 train edit is made from a train create
  part, so a validation create's part is code A of some train edits, and a validation edit's part is a train create.
  Those rows are held out of training, so the validation loss is not read on near copies of training answers.
- `meta.json`: the row ids in file order with their prompt and answer token counts, the sha256 of every file read,
  the generator commits, the system prompt's sha256, the tokenizer files' sha256, the versions of Python,
  transformers, tokenizers, jinja2 and mlx-lm, the builder's commit, the selection report, every refused row with its
  reason, and the rows held out for sharing a part with a validation row.

A row is refused when it is not a train row, has no generator provenance or was made by a dirty generator, has a
failed or missing label, has a tree whose hash is in dev, shares 4 lines in a row with one of the site's examples
(`app/src/examples/*.scad`), or has more than 2,048 tokens (the whole chat, counted with the model's own tokenizer on
the CPU, exactly as mlx-lm's `ChatDataset` counts it). Any path under a test split folder is refused before it is
opened; a test checks that a whole build opens nothing there.

The row count is the config's `[rows] count` (5,600 for run 1) unless `--rows N` is given, and the batch size is the
config's `batch_size` unless `--batch-size` is given.

Selection: each group (a family, or an edit kind) takes its share of the row count (rounded down to whole steps) by
weight, its rows in the order of sha256(id + "sft-v1"). So a smaller run is the start of every group of a bigger one:
`--rows 2850` is the first half of every group. A group with too few rows gives all it has and the shortfall is
reported.

Order: rows are sorted by length, cut into batches of `--batch-size`, and the batches put in a seeded order. The
batch size the trainer uses must be the one the rows were built for (it checks). Same inputs, same bytes.

Measured on 28 Nov: the whole build takes 13 s. All 9,000 v1 train rows pass every check, and 77 (25 creates, 52
edits) are held out because they share a part with a validation row. Run 1 asks for 5,600 rows and gets 5,592: `add`
runs 5 rows short, and 3 come off `remove` to keep whole steps of 8. That is 4,423 creates (295 or 294 per family) and
1,169 edits (add 270, remove 321, count 255, scale 157, size 98, move 39, hole size 29), 4,961,450 tokens (887.2 a
row), of which 2,045,798 are answer tokens; the longest row has 2,003 tokens. (The plan's full size, `--rows 5700`,
gives 5,680 rows: `add` runs 10 short and 6 more come off `remove`.) The 100 validation rows have 91,304 tokens.
Before the hold-out (builder commit `72d335e`), 34 of the 100 validation rows (12 creates, 22 edits) shared a part
with a training row, 37 of the 5,600 training rows were such rows, and those 12 validation creates appeared word for
word as code A in training edit prompts. Two builds in a row gave byte-identical `train.jsonl`, `valid.jsonl` and
`meta.json` (the meta also names the builder's commit, so it changes when the code does).

Run 2's two extra sources, each checked against its committed hashes before a row is read:

- `[rows.extra]` `sets` and `hashes`: extra train parts (`data/sets/v1-ext/train/create.jsonl`, checked against
  [datagen/sets-v1-ext.sha256](../datagen/sets-v1-ext.sha256)). They pass the same checks as v1 rows, and one whose
  tree is already in the v1 train split is refused. `[rows.boost]` gives each family's extra parts a group of their
  own, `boost:<family>`, with its own weight.
- `[rows.wording]` `file` and `hashes`: the everyday wording overlay (checked against
  [datagen/wording-everyday-1.sha256](../datagen/wording-everyday-1.sha256)). After the rows are picked, a training
  create with an overlay line is worded again with the overlay's request through the site's own prompt words, and
  checked again for shared lines with an example and for its length; one that comes out too long keeps its v1 words.
  The overlay never changes which rows are picked.

Measured on 29 Nov (builder commit `5acbafc`, 16 s): 10,462 rows read (9,000 v1 and 1,462 extra), all pass every
check; 77 held out for sharing a part with a validation row, as in run 1. Run 2 gets 5,584 rows (`add` runs 10 short):
2,940 plain creates, 1,455 of the 1,462 extra parts (the asked weights add up to 5,602, so `boost:plate` loses 1 to
the 5,600 and 6 more to keep whole steps of 8) and 1,189 edits (add 270, remove 329, the rest as asked).
2,016 of the 4,395 training creates (46%) are in everyday words; none came out too long. 5,049,431 tokens, of which
2,120,696 are answer tokens.

### What the mlx-lm 0.32.2 source does (read in the installed package)

- `iterate_batches` sorts rows by `CacheDataset.itemlen`, which returns `len(self._data[idx])`: for a chat row that is
  the number of keys in its dict (1), so every row ties, the sort keeps the file order, and each batch is
  `batch_size` rows in a row of the file. Hence the length buckets above.
- With `mask_prompt`, `ChatDataset` takes the prompt as the chat without the answer plus the assistant opening. The
  tokens/s it prints counts answer tokens only.
- `default_loss` keeps the targets at positions from a row's prompt length up to and including its length, and
  `iterate_batches` gives it (prompt length, length). Position `length` is past the row's last token, so the stock
  trainer also takes the loss on one padding token per row (id 0, `!`, after `<|im_end|>` and the newline). Our
  trainer gives (prompt length, length - 1), so its loss covers the answer, `<|im_end|>` and the newline, and nothing
  else; the stock config from `--print-mlx-config` still has the padding target.
- `--resume-adapter-file` loads the weights but starts at step 1 with a new optimizer, so a resumed run would redo
  its warmup.
- `val_batches: -1` uses `len(valid) // batch_size` batches, so a part batch is dropped, and each validation runs
  before the step it is named after.
- `steps_per_eval` and `save_every` count forward passes; the learning-rate schedule counts optimizer updates.
- LoRA takes `scale`, not alpha, and with no `keys` it goes on every linear layer of the trained blocks. LoRA
  weights are float32.
- Options used, all present: `fine_tune_type` (lora, dora, full), `num_layers`, `lora_parameters` (rank, scale,
  dropout), `optimizer` (adam, adamw), `learning_rate`, `lr_schedule` (`build_schedule`: name, arguments, warmup,
  warmup_init), `batch_size`, `grad_accumulation_steps`, `grad_checkpoint`, `max_seq_length`, `save_every`,
  `steps_per_eval`, `val_batches`, `mask_prompt`, `seed`.

### Training

```sh
DYLD_LIBRARY_PATH="$(brew --prefix expat)/lib" ml/.venv/bin/python ml/scripts/night-run.py --name run1-insurance \
  --checkpoints adapters/run1-insurance --keep-all --resume-args '--resume-from {checkpoint}' -- \
  ml/.venv/bin/python ml/train/train.py --config ml/configs/run1-insurance.toml \
  --data data/train-rows/run1-insurance --out adapters/run1-insurance
```

[train/train.py](train/train.py) uses mlx-lm's own parts (model loading, `linear_to_lora_layers`, `ChatDataset` with
the prompt masked, `default_loss`, `build_schedule`, gradient checkpointing, the same compiled step with gradient
accumulation) in a loop of its own, for the four things the stock trainer does not do: resume at the right step with
the optimizer state, keep every checkpoint, validate on every validation row, and log every loss. A step here is one
optimizer update (8 rows), so runs with other batch sizes line up by rows seen.

It writes to `--out` (git-ignored under `adapters/`):

| File | Holds |
|---|---|
| `0000050_adapters.safetensors`, ... | every checkpoint, never deleted; `adapters.safetensors` is the newest, and with `adapter_config.json` the folder loads as an mlx-lm adapter |
| `0000050_optimizer.safetensors` | the optimizer state at a checkpoint, for resuming; the last two are kept |
| `train_log.jsonl` | one line per step (train loss, learning rate, answer tokens, all tokens, padded tokens, the step's seconds and the time since the start or resume, tokens/s by the clock, peak memory), per validation and per save |
| `val_loss.jsonl` | the validation losses, as night-run reads them (step 0 is the untrained model) |
| `run.json` | the plan, the schedule, the same run as a stock mlx-lm config, the sha256 of train.jsonl, valid.jsonl, meta.json and the base weights, the config files, the trainable weight count, the status, and for each start and resume the git commit, the sha256 of every file in `ml/train` and `ml/configs` (with the diff, when they had uncommitted changes) and the versions (Python, mlx, mlx-lm, transformers, tokenizers, jinja2, numpy) |

- **Size.** Each checkpoint holds 10,551,296 float32 LoRA weights, about 42.2 MB (worked out from the model's
  config; a test checks the formula against real LoRA layers; the saved files are 42,229,570 bytes). Run 1 (5,592
  rows) has 699 steps and 14 checkpoints, about 0.59 GB, plus two optimizer files of about 84 MB.
- **Memory.** After every forward pass (training and validation) the trainer hands MLX's cached buffers back
  (`mx.clear_cache()`), as mlx-lm's own trainer does by default. Without it MLX keeps a buffer for every padded width
  it has seen and the wired limit lets them stay wired: in the first probe the untrained validation pass reached about
  12 GB wired and 4.8 GB of swap before it was stopped.
- **Resume.** night-run passes `--resume-from` the newest checkpoint after a crash. The trainer loads its weights
  and optimizer state, skips the batches already trained and carries on the schedule. Dropout draws a fresh key per
  batch from the seed and the batch number, so a resumed run ends where an unbroken one does (a test checks this on a
  tiny model). It refuses to resume with other settings, other rows or other base weights, and refuses a fresh start
  into a folder that already has checkpoints.
- **Checks at start.** The base weights' sha256 must match the config; the rows' files must match their meta.json;
  every row must tokenize to the counts it was built with. A real run (not `--dry-run`) refuses to start or resume
  with uncommitted changes in `ml/train` or `ml/configs`, so `run.json` always names the code that trained it;
  `--allow-dirty` overrides that and saves the diff.
- **Other options.** `--dry-run` prints the plan (steps, warmup, learning rates, checkpoint count and size) without
  loading the model. `--print-mlx-config` prints the same run as a stock `mlx_lm.lora` config, as a fallback without
  resume or the loss log. `--adapter-folder STEP` makes `at/<step>/`, a folder that loads one checkpoint, for
  `gkod_bench run --adapter`. For the probe: `--batch-size` and `--grad-checkpoint` (the rows must be built for the
  same batch size), `--max-steps N` (the schedule stays the full run's), `--peak-memory-cap-gb` (exit code 4 when
  passed; under night-run that counts as a crash), and `build_rows.py --longest-first` (the longest batches first).

`pytest ml/train` also covers the row builder on a hand-made set with the site's real wording (each refusal, the
validation rows, byte-identical builds, the length buckets, a changed set file, no file opened under the test split,
test paths and links into it refused), the selection rules and the run 1 config, the plan (steps, accumulation,
warmup, learning rates against mlx's own schedule, refused plans, every option present in the installed mlx-lm), and a
tiny random model trained on the CPU: every checkpoint kept and logged, a crash resumed to the same weights as an
unbroken run, also under night-run, a resume with other settings refused, a checkpoint loaded back as an mlx-lm
adapter, and the memory cap. With the model's real tokenizer (on the Mac) it checks that each row's prompt is
byte-for-byte the benchmark's local-engine prompt and that the answer tokens start the loss. These tests never load
the model's weights or use the GPU; the ones that need mlx, the tokenizer or macOS skip elsewhere.

### The probe (28 Nov)

Measured on this Mac: M4 MacBook Air (no fan), 16 GB, on mains power, nothing else heavy running, mlx 0.32.4 and
mlx-lm 0.32.2, read from `train.py`'s own log. Probe and smoke files went to `results/smoke/` (git-ignored).

The probe file had 40 run 1 rows: the 8 longest first (1,970 to 2,003 tokens, one step, the memory worst case), then
32 ordinary rows (883 tokens on average; run 1's average is 888). Speed is counted by the clock: every real token of
the rows (prompt and answer, not padding) divided by the step's wall time. mlx-lm's own trainer prints answer tokens
only (with the prompt masked that is about 41% of them), so its number would read about 0.41 of these. Peak is MLX's
own count (`mx.get_peak_memory`); the cap was 9 GB.

| Setup | Peak | 8 longest rows | 32 ordinary rows | 100 validation rows |
|---|---|---|---|---|
| batch 1, no checkpointing, 16 layers | 11.26 GB, over the cap (12.9 GB wired, swap grew 0.6 GB) | 247 tokens/s | not run (stopped at the cap) | 141 s |
| batch 2, checkpointing, 16 layers | 7.23 GB | 201 tokens/s | 216 tokens/s (0.12 passes/s, 0.25 rows/s) | 178 s |
| **batch 1, checkpointing, 16 layers (picked)** | **5.55 GB** | **262 tokens/s** | **227 tokens/s (0.26 passes/s = rows/s)** | not run (8 rows: 14 s) |
| batch 1, checkpointing, all 28 layers | 5.75 GB | 134 tokens/s | 137 tokens/s | not run (8 rows: 17 s) |

- Picked: batch 1 with gradient checkpointing on the last 16 layers. It had the lowest peak and was at least as fast
  as batch 2, which pads its pairs and validated more slowly. All 28 layers (18.5M LoRA weights) was about 40% slower
  here and stays out of run 1.
- Tokens/s = passes/s x batch x tokens per row: 0.257 x 1 x 883 = 227.
- Each setup ran only 5 steps, so these numbers include compiling each new padded width, and the Mac warmed up from
  one setup to the next. The smoke run below is the longer measure.
- The first try of the first setup found a trainer bug: MLX's buffer cache was never cleared, and the untrained
  validation pass alone reached about 12 GB wired and 4.8 GB of swap before it was stopped. Fixed before any number
  above was taken (see "Memory" above).

**Smoke run.** Run 1's settings on 480 rows (`build_rows.py --rows 480`, so the first rows of each of run 1's
groups), 60 steps, checkpoints at 20, 40 and 60, under night-run exactly as run 1 will run (caffeinate, `--keep-all`,
`--resume-args`). 40 min 34 s in all.

- Speed: 240.5 tokens/s over the 60 steps (234, 238 and 250 in each third), 29.5 s a step, 0.27 rows/s; answer tokens
  alone 98.7/s. It did not slow down from the first step to the last (35 minutes).
- Peak 5.52 GB; swap did not grow.
- Validation (100 rows): 145 s untrained, then 177, 176 and 162 s.
- Losses fell: validation 0.713, 0.123, 0.073, 0.064 at steps 0, 20, 40, 60; training loss 0.332, 0.106, 0.072 over
  the steps up to each checkpoint.
- The checkpoints load in the benchmark's local engine. The curve code (`run_curve`, called with a 5-prompt subset of
  dev-curve: one per tier and a second edit, results under `results/smoke/`) scored all three: right part 1, 1 and 2
  of 5, compiles 3, 4 and 4 of 5, no answer at the token limit. This checks the pipeline. It is not a result; it is
  a pipeline check, logged as one in PICK_RULE.md.
- The smoke run's losses include one padding target per row (mlx-lm's stock spans, see above); run 1's leave it out,
  so its losses are not directly comparable with these.

**Run 1's size,** from the smoke run's speed:

| | |
|---|---|
| Rows | 5,592 (4,961,450 tokens), one pass |
| Steps | 699 of 8 rows; warmup 35 |
| Checkpoints | every 50 steps and at step 699: 14, so 15 points on the learning curve with step 0 |
| Validation | at steps 0, 50, ..., 650 and 699: 15 times, about 170 s each, about 43 minutes |
| Training | 4,961,450 tokens at 240.5 tokens/s: 5.7 hours |
| In all | about 6.5 hours (6.25 to 6.6 at the fastest and slowest thirds of the smoke run's speed) |

The rows are built again with the hold-out (`data/train-rows/run1-insurance`, builder commit `2015ea5`, `train.jsonl`
sha256 `d8f40496…79a5`; `valid.jsonl` is byte for byte the one before) and `train.py --dry-run` gives the plan
above. Not started yet. To start it (Mac plugged in, lid open, browser closed, nothing else on the GPU, and no
uncommitted changes in `ml/train` or `ml/configs`):

```sh
DYLD_LIBRARY_PATH="$(brew --prefix expat)/lib" ml/.venv/bin/python ml/scripts/night-run.py --name run1-insurance \
  --checkpoints adapters/run1-insurance --keep-all --resume-args '--resume-from {checkpoint}' -- \
  ml/.venv/bin/python ml/train/train.py --config ml/configs/run1-insurance.toml \
  --data data/train-rows/run1-insurance --out adapters/run1-insurance
```

## Learning curve

`gkod_bench curve` scores every saved checkpoint of a training run on dev-curve, a fixed set of 50 dev prompts, so the
curve shows where more training stops helping. It describes a run; [PICK_RULE.md](PICK_RULE.md) picks checkpoints, on
full dev.

```sh
DYLD_LIBRARY_PATH="$(brew --prefix expat)/lib" ml/.venv/bin/python -m gkod_bench curve --run adapters/run1-insurance
```

It loads the model on the GPU, so it runs after training, never beside it: it refuses a run whose `run.json` still says
`running` (`--even-if-running` only if the trainer was killed). Under night-run it carries on after a crash:

```sh
DYLD_LIBRARY_PATH="$(brew --prefix expat)/lib" ml/.venv/bin/python ml/scripts/night-run.py --name curve-run1 -- \
  ml/.venv/bin/python -m gkod_bench curve --run adapters/run1-insurance
```

**How long:** in the smoke run (15 answers, 3 checkpoints, one prompt at a time) the trained model wrote 27.3 tokens/s
per answer with its adapter (25.5 by the clock with the prompt read), answers averaged 390 tokens and none hit the
limit: 15.3 s an answer plus about 1 s of scoring. So 50 prompts take about 14 minutes a checkpoint, and run 1's 14
checkpoints about 3.2 hours, if its answers are about as long. Step 0 costs nothing (below).

### dev-curve

[bench/subsets/dev-curve.json](bench/subsets/dev-curve.json) holds the 50 ids and the sha256 of the two dev files they
were picked from. The rule, in [bench/gkod_bench/subsets.py](bench/gkod_bench/subsets.py) (seed `dev-curve-v1`):

1. Each tier is a quarter of dev, so it gets a quarter of the 50: t1 13, t2 12, t3 12, edit 13. Tiers 2 and 3 get 12
   because 12 splits their 4 and 3 families evenly.
2. Inside a tier, prompts are sorted by group, then by sha256(`dev-curve-v1:` + id). The group is the family for t1,
   t2 and t3, and (edit kind, tier of the part edited, family) for edits.
3. Of the n prompts of a tier, the ones at places floor((i + 0.5) x n / quota), i = 0 to quota - 1, are taken. Every
   group then gets its share of the quota, rounded down or up.

| Tier | Prompts | Spread |
|---|---|---|
| t1 | 13 | 13 of the 15 families, one each (no bracket, no knob) |
| t2 | 12 | 3 each of bracket, channel, plate and tray |
| t3 | 12 | 4 each of coaster, comb and corner plate |
| edit | 13 | size 5, remove 3, count 2, add 1, scale 1, hole size 1, move 0; parts from t1 5, t2 4, t3 4 |

- The first 50 prompts in the benchmark's own order, the earlier plan, had 17 t1, only 5 t2, 12 t3 (8 of them combs)
  and 16 edits, so PICK_RULE.md now names this file instead (changed on 28 Nov, before any dev look).
- `gkod_bench subset dev-curve` checks the file against its rule on the current dev files and prints the spread
  (`--write` makes it again). A test does the same where the dev files are (the Mac).
- `gkod_bench run --subset dev-curve` runs any row on these prompts only. The row checks the dev files against the
  subset's sha256, keeps the ids in its `run.json`, and is never the same row as a full one.
- The untrained zero-shot row has 7 of the 50 right (14%, 95% interval 7 to 26%), all of them edits. On full dev it
  has 10.2%.

### What the command does

- **One row per checkpoint.** For each checkpoint, in step order, it makes `at/<step>/` in the run folder (the folder
  `train.py --adapter-folder` makes) and runs an ordinary benchmark row, `dev-curve-<run>-s<step>`, on the subset: the
  local engine with that adapter, greedy, at most 1,024 answer tokens, the site's system prompt and the same scorer as
  every row. So everything a row does holds: one record per prompt, it resumes at the first missing prompt, it refuses
  other settings, and `summarize`, `rescore` and `compare` work on it.
- **One look per checkpoint.** A checkpoint whose row is complete is not asked again. A row that was scored with
  another file at the same step (a run trained again into the same folder) is refused.
- **Step 0** is the untrained model. It is read from `local-qwen2.5-coder-1.5b-instruct-0shot` when that row was made
  with the same settings (the run's base weights, zero-shot, greedy, one prompt at a time, the same token limit, mlx
  versions, system prompt, set files and slider-end scoring) and has every subset prompt done; checked on 28 Nov, it
  does. Otherwise step 0 is scored as its own row, `dev-curve-base-<model>`. `--no-base` leaves it out.
- **Stages.** `--max-checkpoints N` scores at most N points now. `--plot-only` scores nothing and writes `curve.json`
  and the plot from what is scored (it also works while training runs). `curve.json` is written again after every
  checkpoint.

`results/curve/<run>/dev-curve.json` (git-ignored) holds:

| Key | Holds |
|---|---|
| `points` | One per checkpoint, step 0 first: the step, rows seen, the row, the adapter's sha256, `train_loss` (each step's training loss weighted by its answer tokens, over the steps since the previous checkpoint, with those steps named), `valid_loss` (at that step, the 100 validation rows), then right part (with the checks it failed), compiles, print checks, stated sizes match, the overlap's median and mean, answers with no code and answers cut off at the token limit, each rate with its 95% Wilson interval, and the same per tier. |
| `saturation` | The two rules below, each with the end-of-run check, and for the paired rule the smallest gain it can call real. |
| `full_dev_candidates` | The checkpoints PICK_RULE.md sends to full dev, once every checkpoint is scored: the last, and the best on dev-curve if that is another one (of checkpoints tied on that count, the later). |
| `guess_ceiling` | The guess ceiling of the subset's 37 create prompts, when dev's has been worked out. |
| `scorer_commits` | The harness commits that scored the points; a note asks for `rescore` when there is more than one. |

`dev-curve.png` beside it draws right part with its 95% interval (top) and the two losses (bottom) against the step,
on one step axis, with dashed and dotted lines where the two rules put the end of the rise, or the words "not
saturated within this run" when the curve still rises at the end.

### Where the curve stops rising

Both rules read the scored points in step order, step 0 included, and stop at the first point not fully scored.

- **End of the run first:** the curve is still rising when the last point has more right parts than every earlier
  one, or when a trend test over the last half of the points (at least 3; Cochran-Armitage, one-sided p below 0.05)
  finds a rise. Then neither rule names a step: the file says "not saturated within this run" and why, and more
  training may still help. The trend test treats the points as separate samples although they share their prompts;
  answers to one prompt agree from one checkpoint to the next, so its p is if anything too large.
- **Interval rule:** the earliest point s with two points after it, neither of which has a right-part rate above the
  upper end of s's 95% Wilson interval, and no later point above it either. A point that is flat for two points and
  then rises is skipped (and reported as `first_flat` when no point qualifies), so a late rise never reads as a stop.
  Fewer than three points: no answer yet.
- **Paired rule** (PICK_RULE.md's saturation point): the earliest point that no later point beats by a real margin,
  that is with more right parts and an exact McNemar p below 0.05 on the prompts both answered. A point among the last
  3 is never named: too few later points can test it.

With 50 prompts the upper end of the 95% interval sits about 11 to 14 points above the rate (for rates from 10 to
50%), and the paired rule needs 6 prompts gained with none lost (p = 0.03) to call a gain real, so both rules see only
large steps. Without the end-of-run check they named a stop on curves that never flatten: on made-up curves of 15
points with +2 right parts per checkpoint (5 to 33 of 50), the paired rule named step 600 (29 right, against 33 at the
end: 4 to 0, p 0.125) and the interval rule step 0. With it, both say "not saturated within this run" for +2 and +1 per
checkpoint, and a curve that flattens at step 400 gets step 300 from both: a plateau is found, but at or before where
it starts. On made-up flat curves (each prompt right with its own chance, drawn again at every checkpoint) the check
wrongly says "still rising" in about 6% of runs. Read both next to the plot; neither picks.

### Batched answers (`--batch N`, off by default)

mlx-lm 0.32.2 has batched generation: `batch_generate` and `BatchGenerator` in `mlx_lm/generate.py` (read in the
installed package). `curve --batch N` and `run --batch N` make the local engine answer the next N prompts at once.
It keeps the plain path's rules: the prompt tokens by
`stream_generate`'s rule, the greedy sampler, the model's stop tokens, the same token limit (a stop token is counted
in the token count, as `stream_generate` counts it), and the text put together by the same streaming detokenizer. A
temperature with batches is refused. The batch size goes into the row's settings and its name (`-b8`), so batched and
one-at-a-time answers never mix and a row cannot change mode when resumed. The one exception is the practice requests of the self-check round (`--split practice`, below):
there a temperature with batches is allowed, the draws are seeded per batch (seed + batch number), and the answers
are kept exactly as made, because they are training material and never a reported row.

**Can batched greedy answers differ from one-at-a-time answers? Yes** (read in the source, not measured):

- Padding does not leak into the answers. Prompts are right-padded for the prompt pass, where the causal mask keeps
  real tokens from seeing the pads after them; the cache is then rolled so the pads sit on the left, a left-padding
  mask hides them while answering, and each prompt keeps its own RoPE positions. Answers that finish leave the batch.
- The numbers can differ. The batch runs other shapes and kernels: an explicit mask array in the prompt pass instead of
  the fused causal path, a matrix product over N rows at each answer step instead of one, attention over the padded
  length, and a batch that shrinks as answers finish. In bf16 that changes the last bits of the logits. Greedy takes
  the top token, so where the top two are within rounding one token can flip, and the rest of the answer follows from
  there.
- Which prompts share a batch changes the padded length, so a batched row resumed after a crash can give other
  answers than an unbroken one.
- On the CPU only, a tiny random Qwen2 model (not the real weights) with the real tokenizer gives the same text, token
  counts and endings both ways (a test). That checks the plumbing, not the real model on the GPU.

**Measured on the real model (28 Nov, smoke run):** the 5 smoke prompts at each of its 3 checkpoints, once one at a
time and once in batches of 5, compared with `same_answers`:

| | One at a time | Batches of 5 |
|---|---|---|
| Answer time, 15 answers | 230 s | 91 s |
| Tokens/s by the clock | 25.5 | 64.4 (2.5 times faster) |
| Peak memory | 3.94 GB | 4.57 GB |
| Same text as one at a time | | 6 of 15 (1, 3 and 2 of 5 at steps 20, 40, 60) |

In the other 9 answers the text first differs at character 92 to 791. The scores happened to match here (the same
right parts and compiles at every checkpoint), but 15 answers say little. So batched answers are not the same answers:
curve numbers in any write-up come from the plain rows, and full-dev rows for picking always use the plain path. A
batched row is for a quick look only, and its name says so (`-b5`). To check again on other rows: `gkod_bench
same-answers ROW ROW-b8` and `gkod_bench compare` on the same two rows.

## Run 3: the self-check round (built 30 Nov)

The fourth method of `ml/PICK_RULE.md` ("Self-check"): the trained model answers fresh practice requests, our own
scorer judges every answer, and a second short training round teaches it its verified answers. The design follows
`research/gkod-finetune-approaches.md` (approach 3, the rejection-sampling default).

1. **Practice requests.** `gkod-datagen sets practice --out data/sets/v1-practice` makes 1,600 fresh create requests of
   the training families (seed 106, commit `58f5f99`, frozen in `datagen/sets-v1-practice.sha256`). No tree is in
   train, the v1-ext extension, dev or test, and none is within 0.5 mm of a dev or test tree. The dev and test trees
   come from the same in-memory replay as `sets extend`, so no dev or test file is opened. Plain generator wording, as in
   v1 train.
2. **Practice answers.** Run 1's picked checkpoint (step 699) answers every practice request twice through the
   benchmark (`--split practice`): once greedy and once at temperature 0.8 (seed 1), 16 prompts at a time
   (about 4 s a prompt with scoring, against about 17 s one at a time). They are written to `data/selfcheck/`, not
   `results/`: they are training material, never a reported row and never compared with anything.
3. **The verifier is the benchmark's own scorer.** An answer is kept only when it is the right part (`right_part`:
   compiles, passes the four print checks, every stated size, an overlap of at least 0.99 with the generator's
   reference part, the same pieces and holes). Anything else, including an engine or scoring error, is never used as
   an answer.
4. **Round 2 rows** (`ml/configs/run3-selfcheck.toml`, written before training): for each practice request, a verified
   answer if one pass has one (the greedy one when both do), else the generator's own code; plus v1 train edit rows,
   so the edits run 1 learned are kept. Training starts from run 1's step-699 adapter with a fresh optimizer and a
   lower learning rate.
5. **Picking.** Like every run: one dev-curve look per checkpoint, at most two full-dev looks, and as the most complex
   method it must beat run 1 by a real margin (McNemar p < 0.05) to become the final model.

What goes into training: requests our generator wrote, our own model's answers that our scorer verified, and our
generator's code. No dev or test row, and no answer from any other model.

## Run 5a: step by step (built 3 Dec)

The idea: a 1.5B model may do better with two small jobs than with one big one. A create is answered in two turns.

1. **Sketch.** The site's words for the request, then "Step 1: draw only the flat outline of the main body, extruded
   1 mm, with only the sizes the outline uses." The answer is a small OpenSCAD file that compiles on its own.
2. **Part.** The sketch goes back as the model's own turn, then "Step 2: write the whole part from this outline." The
   answer is the whole code, and it is the one that is scored. Edits keep one turn.

Where each piece is:

- **The sketches** come by program from the parts' feature trees (`gkod-datagen steps`, `datagen/src/sketch.ts`). A body
  drawn from a 2D outline or a side view uses that very module; a round body (spacer, knob, cup, grommet), which the
  generator writes with cylinders, gets its footprint. All 6,000 train parts have one. Each compiles to a closed flat
  shape exactly 1 mm high, and every size line in it is a line of the part's own code. The hashes are in
  `datagen/steps-sketch-1.sha256`.
- **The words** of both steps are in `datagen/src/stepwords.ts`, read by the row builder and the benchmark through
  `gkod batch`, so they cannot drift apart.
- **The training rows** (`[rows.steps]`): each training create becomes two rows, because mlx-lm takes the loss on a row's
  last answer only. The second row's answer is the same v1 code run 1 learned. Validation rows keep one turn. 75 of the
  100 are creates asked in one turn, which this run is never taught, so its validation loss (0.11, run 1's is 0.02) says
  nothing about the steps and does not compare with the other runs' either.
- **The benchmark** (`--steps sketch`, `gkod_bench/engines/steps.py`) asks the turns one after the other, with no second
  try, and keeps the sketch in the record (`engine_meta.steps`). The curve reads the plan from the run's `run.json`.

**What it is compared with.** Run 1 has the same parts and settings. It does not have the same training time: the sketch
rows are extra, so run 5a has about 1.8 times run 1's updates. Its checkpoint at step 700 is the reading at run 1's
number of updates (its learning rate is still high there), and its last one is the reading at run 1's parts.

**Result (4 Dec, 13 checkpoints on dev-curve): two steps did not help, and edits got worse.** Training took 11 h and the
curve 4 h 37 min.

| Right parts | Run 1, step 699 | Run 5a, step 400 (its best) | Run 5a, step 700 | Run 5a, step 1,251 |
|---|---|---|---|---|
| All 50 prompts | 13 | 12 | 7 | 8 |
| New parts (37) | 2 | 1 | 3 | 1 |
| Edits (13) | 11 | 11 | 4 | 7 |

- **New parts are level** with run 1's at every checkpoint (0 to 3 of 37). The outline does not add what the request
  leaves out: a size nobody stated is still a guess.
- **Edits fell after step 400**, although edit rows and edit prompts are the same as run 1's. Run 1's step 699 hands no
  edit back unchanged; this run does it for up to 3 of the 13, and it sometimes changes a wrong size. Two likely causes, not
  tested apart: edits are 12% of its rows instead of 21%, and its step 2 teaches "keep its sizes, names and values the
  same", the opposite of an edit.
- 50 prompts are few. Against run 1 on the same prompts the whole gap is p 0.07 at step 700 and 0.06 at the last step;
  the loss on edits at step 700 is p 0.02. It gets no full-dev look.

## Run 5b: three steps in one row (built 4 Dec)

Run 5a's outline, then the **main body alone** at its full height, then the whole part. It is the last step-by-step
idea of the queue, and it fixes what run 5a got wrong in its rows.

- **One row a part.** Run 5a gave each step its own row, because mlx-lm takes the loss on a row's last answer only. Here
  a create is one chat with all three answers in it and the loss is on each of them (`[rows.steps] loss = "every
  answer"`). So the run has run 1's 5,592 rows, the same parts, 21% edits and 699 updates, and differs from run 1 in the
  steps and nothing else.
- **The loss** is `answers_loss` in `train/train.py`: mlx-lm's own sum over several spans of a row instead of one. A test
  checks that it is mlx-lm's number when a row has one answer, and its token-weighted mean over the answers when it has
  more. The spans come from the chat template (`answer_spans`), and the trainer works them out again and refuses rows
  built with other counts.
- **The bodies** come by program from the parts' feature trees, like the outlines (`gkod-datagen steps --plan body`; all
  6,000 compile and pass the print checks).
- The rows have 7.17 million tokens (run 1: 4.96), so a step takes longer: training took 8 h 34 min and the curve 3 h 43
  min.

**Result (4 Dec, 7 checkpoints on dev-curve): level with run 1, and nothing gained on new parts.** The reading named
before training was the last step against run 1's.

| Right parts | Run 1, step 699 | Run 5b, step 699 | Run 5b, step 600 (its best) | Run 5a, step 1,251 |
|---|---|---|---|---|
| All 50 prompts | 13 | 14 | 15 | 8 |
| New parts (37) | 2 | 2 | 3 | 1 |
| Edits (13) | 11 | 12 | 12 | 7 |

- **The fix worked, the idea did not.** With run 1's share of edits and one row a part, the edits run 5a lost are back.
  But the new parts it gets right at its last step are the very two run 1 gets right. Drawing the outline and the body
  first does not tell the model a size the request leaves out.
- **It has a cost.** A new part takes about 33 s instead of 18, and 32 of the 37 compile instead of 36.
- The one or two parts more are chance on 50 prompts (p 1.00 at the last step, 0.50 at step 600). It gets no full-dev look
  now, and the step-by-step line ends here: the two further steps that were planned if this helped are not run.

## Run 7: the edit round (built 4 Dec)

Every real gain so far has come from edits (the pair with the classic model, 83 against 71 of the 100 dev edits), so this
run works on the language model's own edits. It needs no download: the data is made by our generator.

1. **What goes wrong.** Run 1 gets 71 of the 100 dev edits right. Of its 29 misses, the kind that practice could fix is an
   edit of a part with two or more features: it takes out the wrong one, or drops a size or a module another feature
   still needs. v1's training edits have few of those: of its 369 removals, 88 are from a part with two features or
   more. Misses of another kind stay: an added rim whose wall the request never states is a guess, however much it
   practises.
2. **More edits.** `gkod-datagen sets edits` makes 2,400 edits of training parts with two or three features
   (`data/sets/v1-edits`, commit `46923cb`, frozen in `datagen/sets-v1-edits.sha256`): remove 600, count 500, size 400,
   scale 400, move 250, add 150, hole diameter 100. No part it makes is in, or within 0.5 mm of, dev or test; no dev or
   test file is opened.
3. **Practice edits to measure it.** The same command makes 400 edits of the practice parts, which no training edit comes
   from (`gkod_bench run --split practice-edits`). Run 1 and run 7 answer the same 400, so the round is judged on four
   times as many edits as dev has, without a look at dev.
4. **The round** (`ml/configs/run7-edits.toml`): it starts from run 1's step 699 with a fresh optimizer and run 3's
   settings (half of run 1's learning rate). 3,312 rows, 414 updates: 2,352 fresh edits (the other 48 are over the token
   limit or made from a validation row's part), 240 of v1's edits in run 1's mix, and 720 plain creates, so new parts are
   not forgotten.
5. **Picking.** One dev-curve look per checkpoint, as every run. The last full-dev look is not promised to it: that goes
   to the best of the runs still to come, and to win, this one must beat run 1 by a real margin (McNemar p < 0.05).

**Result (5 Dec): edits improved by a real margin, and new parts were kept.** Training took 5 h 58 min, the curve 2 h 36
min and the practice edits 46 min.

| Right, of the 400 practice edits | Run 1, step 699 | Run 7, step 414 | Classic model alone |
|---|---|---|---|
| All 400 | 294 (73.5%) | **338 (84.5%)** | 358 (89.5%) |
| Size (80) | 69 | 78 | 80 |
| Remove (80) | 74 | 79 | 80 |
| Count (70) | 68 | 70 | 70 |
| Move (40) | 34 | 40 | 40 |
| Hole diameter (30) | 23 | 30 | 30 |
| Scale (50) | 14 | 30 | 48 |
| Add (50) | 12 | 11 | 10 |

- **Against run 1: 48 gained, 4 lost (p 1e-10).** This is the reading named before training. On dev-curve the last step has
  14 of 50 (run 1: 13): the same two new parts, and 12 of 13 edits instead of 11.
- **The reason given for the run was only partly right.** Removing one feature among several was supposed to be the weak
  spot, and run 1 already gets 74 of those 80. The largest gain is in scaling.
- **What is left is mostly not a matter of practice.** Of the 62 misses, 39 are added features whose sizes the request does
  not state. 20 are scalings, nearly all with the right idea and one or two numbers slightly off (57.5 for 60): a 1.5B
  model multiplies in its head. The classic model calculates them, and gets 48 of 50.
- **The pair does not gain from it here.** The classic model answers 397 of these 400 edits, so the pair has 358 with
  run 1 or run 7 in it. That is a best case for the classic model: the edits are made by the generator whose own editor
  it uses. Run 7 matters where it has no answer, and for the model used alone.
- **How far this reaches.** The practice edits have the same wording and the same part families as the training edits,
  with other parts. They say nothing about families never seen. It has had no full-dev look, so run 1 is still the picked
  model.

**Next check, named before it runs (5 Dec).** Dev-curve has only 37 new parts, too few to see a small loss. So run 7's step
414 answers all 1,600 practice requests (new parts of the training families, the same ones run 1 answered on 29 Nov) and
is compared with run 1's saved row (`practice-run1-s699-greedy-b16`, 392 right). Reading: right part, run 7 against run 1,
McNemar. Level or better: run 7 joins the candidates for the last full-dev look. Worse by a real margin (p < 0.05): it
does not, and the next round needs more creates in its mix.

**Its result (5 Dec, 12:09): level on right part, so run 7 joins the candidates, but it lost stated sizes.** Right part 384
against run 1's 392 of 1,600 (only run 7 71, only run 1 79, p 0.57). Beside it, two real losses: stated sizes 95.8%
against 99.0% (only run 1 59, only run 7 8, p 1e-10) and good part 57.1% against 59.6% (p 0.015). Of the 59 requests whose
sizes run 1 gets and run 7 does not, 45 miss a hole or slot count: run 7 makes one where two were asked (53 answers with
a wrong hole count, run 1 11). The likely reason is in its data: of the 500 fresh count edits, 357 go to fewer (296 from
two to one) and 143 to more. Run 8 tests that.

## Run 8: the edit round, balanced (built 5 Dec)

Run 7 is the only run whose own answers clearly improved, on edits, but it learned to make one hole where two were
asked (above). Run 8 changes only the data that likely taught it that, and keeps everything else of run 7.

1. **Count edits by direction.** `[rows.fresh]` can now split count edits (`count_fewer`, `train/selection.py`; a run
   without it groups them as before, so run 7's rows are unchanged). Run 8 takes every fresh count edit to more (141 of
   143 make it past the checks) and as many to fewer (141; run 7 had all 357).
2. **Twice the plain creates:** 96 a family (1,440) instead of 48, rows run 1 trained on.
3. The rest is run 7's: the start (run 1's step 699, fresh optimizer), the settings, every other fresh edit and run 1's
   edit mix at a fifth (`ml/configs/run8-balanced.toml`). 3,824 rows, 478 updates, about 7 h.

**Readings, named before training (5 Dec):** run 8's last step, on the practice sets only.

- **Main, both needed:** stated sizes on the 1,600 practice requests against run 1 (99.0%): level (McNemar p ≥ 0.05) or
  better; and the 400 practice edits against run 1 (294): a real gain (p < 0.05).
- **Beside them:** right part on the 1,600 against run 1 (392) and run 7 (384); the 400 practice edits against run 7 (338);
  answers with a wrong hole count (run 1 11, run 7 53); dev-curve, one look per checkpoint, as every run.
- **What follows.** Both main readings hold, with right part level or better: run 8 takes run 7's place as the edit
  round's candidate for the last full-dev look. Stated sizes still fall: the count edits were not the whole reason, and
  run 7's data is looked at again before any further round.

**Result (6 Dec): stated sizes still fall, and the edits fell back against run 7, so run 8 does not replace run 7.** The
1,600 practice requests took 2 h 0 min and the practice edits 47 min of running (spread from 04:21 to 17:59: the Mac
slept on battery).

| Right, of the 400 practice edits | Run 1, step 699 | Run 7, step 414 | Run 8, step 478 |
|---|---|---|---|
| All 400 | 294 (73.5%) | **338 (84.5%)** | 316 (79.0%) |
| Size (80) | 69 | 78 | 75 |
| Remove (80) | 74 | 79 | 65 |
| Count (70) | 68 | 70 | 70 |
| Move (40) | 34 | 40 | 39 |
| Hole diameter (30) | 23 | 30 | 30 |
| Scale (50) | 14 | 30 | 26 |
| Add (50) | 12 | 11 | 11 |

- **Main readings: one of the two holds.** Stated sizes on the 1,600: 97.0% against run 1's 99.0% (only run 1 43, only
  run 8 11, p 1e-05), a real loss. Practice edits: 316 against run 1's 294 (40 gained, 18 lost, p 0.005), a real gain.
- **Beside them.** Right part on the 1,600: 393, level with run 1 (392, p 1) and run 7 (384, p 0.55). Practice edits
  against run 7: 316 against 338 (1 gained, 23 lost, p 3e-06), a real loss. Answers with a wrong hole count: 29 (run 1
  11, run 7 53), so balancing the count edits halved run 7's problem but did not remove it. Dev-curve: 15 of 50 at the
  last step (run 1 13), level (`PICK_RULE.md`).
- **Two new misses, neither in run 1 or run 7.**
  - *Holes on a pattern.* Of the 33 practice requests for holes on a pattern ("four holes on a 15 x 23 mm pattern"),
    run 8 writes 20 as one row of holes (`hole_count`, `hole_inset`); runs 1 and 7 write none so. 10 of them are cups,
    which then use a `width` the cup does not have and do not compile (compiles 99.4%, run 1 100%). No training row of
    run 7 or run 8 turns a pattern into a row, and no cup row has a row of holes.
  - *Removals that leave nothing.* 14 of the 80 practice removals keep the part's modules but drop the last statement
    that draws them, so the answer makes no shape (runs 1 and 7: none). All 14 of run 8's lost removals against run 7
    are these.
- **What follows, as named.** Run 8 does not take run 7's place; run 7 stays the edit round's candidate. Run 7's data
  was looked at again: run 8's rows differ from run 7's only in the count edits (141 to fewer instead of 357) and twice
  the plain creates, and neither change has a row that shows either new miss. So some of the gap between the two runs
  may be one training against another, which one training of each cannot separate. No further edit round is planned
  until the base-model test (run 9) is read.

## Run 9: the base-model test (built 6 Dec)

Every run so far is the same 1.5B model, and none has beaten run 1 on new parts. Run 9 asks how much of that is the
model's size: **run 1's exact recipe on a bigger base model**, Qwen3-4B-Instruct-2507 (Apache-2.0, 36 blocks).

1. **The same rows.** `ml/configs/run9-4b.toml` extends run 1's config and changes only `[model]`. Its rows, built with
   the 4B model's tokenizer, are byte for byte run 1's `train.jsonl` and `valid.jsonl` (5,592 and 100; 4,983,818
   tokens with Qwen3's chat template, run 1 has 4,971,290).
2. **The same settings:** LoRA rank 16 on the last 16 blocks (of 36 here), scale 20, Adam at 2e-5, 699 updates of 8 rows.
   A recipe tuned for the bigger model is a later question.
3. **8-bit weights.** The base is the mlx-community 8-bit copy of Qwen's release (`fetch-model.py --model
   qwen3-4b-instruct-2507-8bit`, 4.3 GB, sha256 pinned). Qwen's bf16 weights (8.0 GB) would leave less than the 8 GB of
   disk that must stay free, and need about 11 GB of the 16 GB memory to train. So this is QLoRA at 8 bits, while the
   1.5B runs train on bf16. 8-bit weights are usually close to bf16, but if run 9 is level, this is one reason it
   could be.
4. `lora_parameter_count` now reads Qwen3's `head_dim` (its attention is 4,096 wide on a 2,560-wide model): 14,680,064
   LoRA weights, about 59 MB a checkpoint.
5. **The probe (6 Dec, 18:12 to 18:33):** 5 steps on the 40 longest rows (`results/smoke/run9-probe`), stopped at a 12 GB
   peak. Peak memory 6.57 GB (run 1: 5.59 GB); 84 to 100 tokens a second, against run 1's 265 on average; a validation of
   the 100 rows takes 411 to 440 s (run 1: about 170). Validation loss at step 0 is 1.33, run 1's untrained model 0.65:
   the 4B model is a general one, not a coder, and Qwen3's chat template differs. So the 699 steps take about 15 to 17
   hours. Training started at 18:33.
6. **Stopped once by the disk guard (6 Dec, 21:12, step 103), resumed from step 100 at 21:16.** A macOS background
   service (`triald`, which downloads Apple's assets) was writing and deleting about 1.5 GB every 20 s, so free disk swung
   between 5.2 and 6.9 GB and one check found 4.96 GB. The resumed run stops under 3 GB instead of 5: the rest of the run
   writes about 0.7 GB. The resume loads the step-100 weights and optimizer state and keeps the same row order, so steps
   101 to 103 are trained again from the same state.

**Readings, named before training (6 Dec):** run 9's last step (699) against run 1's step 699, on the practice sets.

- **Main:** right part on the 1,600 practice requests against run 1 (392, 24.5%): a real gain (McNemar p < 0.05).
- **Beside it:** good part, stated sizes and compiles on the 1,600 (run 1: 59.6%, 99.0%, 100.0%); the 400 practice
  edits against run 1 (294); dev-curve, one look per checkpoint, whose step 0 is the untrained 4B model (the untrained
  1.5B has 7 of 50, run 1 13; new parts 2 of 37).
- **What follows.** A real gain: the bigger model is the base for the next rounds (the edit round's data on top of it),
  and the strongest candidate for the last full-dev look. Level: at this recipe the model's size is not what holds new
  parts back, and the 1.5B model stays, being faster and small enough to serve here. Either way the 1.5B model stays
  for the in-browser demo.

**Result on the practice requests (7 Dec): level.** Training ended at 10:04 (12 h 49 min with the resume); last
validation loss 0.0343. On the 1,600 practice requests run 9 made **379 right parts, run 1 392** (23.7% against
24.5%; only run 9 64, only run 1 77; McNemar p 0.31). The main reading is not met.

- Good part 59.5% against 59.6% (p 0.95); compiles 99.9% against 100.0% (p 0.5); IoU 0.881 against 0.885.
- A little worse on two beside readings: print checks 99.3% against 99.9% (10 lost, none gained, p 0.002; 6 of the
  10 are plates whose mesh is not closed) and stated sizes 97.6% against 99.0% (only run 9 12, only run 1 34, p 0.002).
- By family it moves both ways and evens out: plates 36 against 29 and brackets 42 against 39; battery holders 26
  against 33 and shelves 13 against 18.
- Every run 9 answer starts with an empty `<think></think>` block before the code. Qwen3's chat template puts that
  block at the start of each training answer, but not in the prompt a test sends, so the model learned to write it.
  The scorer reads the code block after it, so it changes no score.
- **The 400 practice edits (16:35): better than run 1, not as good as run 7.** Run 9 made 317 right, run 1 294
  (only run 9 53, only run 1 30, McNemar p 0.015), run 7 338 (only run 9 15, only run 7 36, p 0.005). Nearly all of
  the gain is the scale edits, which multiply every size: 37 of 50 against run 1's 14 (run 7 30). It also gains on
  hole sizes (30 against 23) and moves (39 against 34), and loses on removals (66 against 74) and adds (7 against 12).
  Compiles 97.5% against 98.8% (p 0.30).
- **What follows, as named:** the main reading is level, so at this recipe the model's size is not what holds new
  parts back, and the 1.5B model stays. The edits show what the bigger model does better, sums, and run 7's edit round
  gets more from the 1.5B model on the same 400 edits.
- **The dev-curve (22:31):** 7 of 50 at step 0 (the untrained 4B model; the untrained 1.5B also has 7), then 11, 0,
  11, 12, 14, 13, 13, 12, 13, 14, 14, 13, 15 and 15 at step 699. The last step against run 1's (13): only run 9 2,
  only run 1 0 (p 0.5), not a real gain; new parts (tier 3) 0 of 12 for both. No full-dev look, as logged.
- **Step 100 writes no code.** All 50 answers are one tag, `</tool_call>`, over and over until the 1,024-token limit;
  asked again after the curve, it does the same. Its weights are sound (no NaN, sizes in line with steps 50 and 150,
  and training went on from them smoothly). The cause is the empty `<think>` block above: the answer's first token
  is `<think>`, a tag this instruct model never uses, so its output row is much like the other unused tags. At steps
  50, 100 and 150 the top first token has only 5 to 7% of the chance, with `<think>`, `<tool_call>` and `</tool_call>`
  close together. Greedy decoding takes `</tool_call>` at step 100 and loops on it; from step 150 `<think>` wins, by
  a small margin. A later run on this model should take the empty block out of the training answers.
- Since 11:55 a batched test scores each answer on a helper thread while the next batch is written
  (`gkod_bench/run.py`): the same answers and records, about 20% faster (10.2 s to 8.0 s an answer). Run 9's test was
  resumed at answer 608, a batch boundary, so its batches are the ones a single run makes.

## Run 6: the reader check (built 7 Dec)

Run 6 is the owner's picture-first idea: make a picture of the part, let the visitor approve it, then make the part
from the picture and the words, in one step (6a, a model that reads pictures and writes the code) or step by step
(6b, trace the picture's outline into a sketch). Its best case was tested on 29 Nov: Gemini 3.1 Flash Lite given a
plain picture of the **exact right part** made the same 6 right parts of 50 as with the words alone (above,
"Pictures"; research/gkod-picture-test.md). A picture from an image model can only be worse than that one, so before
any image model the question is the reader's: **can a small local model that reads pictures make use of one?**

1. **Model.** Qwen3-VL-4B-Instruct (Apache-2.0), the mlx-community 8-bit copy (5.1 GB,
   `ml/scripts/fetch-model.py --model qwen3-vl-4b-instruct-8bit`, sha256 `49313ba7…`), through mlx-vlm 0.8.3 in its own
   venv (`ml/.venv-vlm`), so the venv every other row uses is untouched. Engine `--engine vlm`
   ([engines/vlm.py](bench/gkod_bench/engines/vlm.py)): greedy, 1,024 tokens, one prompt at a time, the site's system
   prompt, the picture after the words in the user turn. Not trained on anything of ours.
2. **Arms.** The same 50 prompts as the Gemini test (`--subset picture-test`, dev creates outside dev-curve), the same
   words as that test: **A** text only, **C** the site's words for a create with a picture plus one plain iso picture
   of the reference part (`--picture reference`, the same renderer, so the same picture bytes).
3. **Readings, named now.** A 4B model never trained on OpenSCAD will make few right parts, and with 50 prompts few
   right parts cannot show a margin either way. So the **main reading is the shape**: the overlap (IoU) of C's part
   with the right part against A's, paired on the 50, sign test p < 0.05 in C's favour. Beside: right part (McNemar),
   good part, stated sizes, compiles and print checks, each C against A.
4. **What it decides, named now.** If C wins the main reading, run 6a (our own model that reads pictures, trained on
   our own renders only) is worth building after the GPU queue. If not, picture first stays a site feature (the
   visitor approves the look, made with their own Gemini key at run time) and gets no training run.
5. **Rules kept.** No test or real split; logged in [PICK_RULE.md](PICK_RULE.md) before it runs; it picks nothing.
   No picture or answer from it goes into training.

**Result (7 Dec, 22:32 to 23:30): the picture does not help.**

| On the 50 prompts | A, words only | C, words and a picture of the right part |
|---|---|---|
| Shape overlap (IoU), mean | 0.256 | 0.278 |
| Right part | 1 | 1 |
| Compiles | 27 | 30 |
| Print checks | 21 | 21 |
| Stated sizes match | 7 | 10 |

- **Main reading not met:** C's overlap is higher on 21 prompts and lower on 16 (13 the same), sign test p 0.51. The
  one right part in each arm is a different prompt (McNemar p 1). Compiles p 0.63, stated sizes p 0.45.
- The picture costs time: 39 s an answer against 28 s (about 660 more prompt tokens).
- **What follows, as named:** no run 6a. Picture first stays a site feature: the visitor sees and approves a picture
  made with their own Gemini key, and the part is made from the words. Together with Gemini's 29 Nov test, two models
  of different sizes have now made no better part from a picture of the exact right part.

## The last full-dev look: run 7 (8 Dec)

Run 7 won the one reading named for it (the 400 practice edits) and was level on the practice requests, so it took the
12th and last full-dev look, logged in [PICK_RULE.md](PICK_RULE.md) before it was made: its last step (414) and its best
on dev-curve (42), each on all 400 dev prompts, one at a time.

| Right, of the 400 dev prompts | Run 1, step 699 | Run 7, step 414 | Run 7, step 42 |
|---|---|---|---|
| All 400 | 98 | **107** | 101 |
| The 350 outside dev-curve | 85 | **93** | 86 |
| New parts (300) | 27 | 26 | 28 |
| Edits (100) | 71 | **81** | 73 |

- **Rule 3:** run 7's checkpoint is step 414 (93 against 86 on the 350).
- **Final-model rule: run 1 stays.** Against run 1, step 414 gets 19 that run 1 misses and misses 10 that run 1 gets
  (McNemar p 0.136; on the 350, p 0.185). Run 7 is a second round on top of run 1, so it needed p < 0.05.
- Beside it, reported and never picking: ready to print 87.8% against 82.5% (p 0.008) and edit sizes kept 85% against
  73% (p 0.004). Run 7's gain is real on the practice edits but too small on 100 dev edits to clear the rule.
- No full-dev looks are left. The final model is **run 1, step 699**.

## The final test (run once, from 8 Dec)

The test split (400 prompts: 300 new parts, 100 edits) and the real-world set real-1 (200 Thingiverse Customizer parts)
are read once, with `--final`, by the rows the test rule allows: the final model and the baselines that already have a
full dev row with the same settings. Logged in [PICK_RULE.md](PICK_RULE.md) before it starts.

| Row on test and real-1 | Its full dev row | Settings |
|---|---|---|
| **Run 1, step 699 (the final model)** | `full-dev-run1-insurance-s0000699` | 0-shot, greedy, one prompt at a time |
| Untrained, 0-shot | `local-qwen2.5-coder-1.5b-instruct-0shot` | the same |
| Untrained, 3 examples | `local-qwen2.5-coder-1.5b-instruct-3shot` | the 3 fixed training examples |
| Untrained, 3 examples found by search | `local-qwen2.5-coder-1.5b-instruct-3shot-rag3` | each new part gets the 3 train parts pgvector search finds (bge-small) in place of the fixed 3; edits keep the fixed 3 |
| Run 1, 3 examples found by search | `full-dev-run1-insurance-s0000699-3shot-rag3` | the same |
| Classic model ML-3 | `full-dev-ml3` | `ml/tree` at `d0f2893` |
| Hybrid 1 (run 1 and ML-3) | `full-dev-hybrid-run1-ml3` | `ml/tree` at `d23037a` |
| Hybrid 2 (run 1 and ML-4) | `full-dev-hybrid2-run1-ml4` | ML-4 at `72ac266`, hybrid at `7009ea4` |

- **A gate first.** Before the test is opened, each language-model row makes its first 2 dev answers again; they must
  match its saved answers byte for byte, or nothing runs. The classic model and the hybrids run from git worktrees at
  the commits that made their dev rows (each was checked on 8 Dec to give the same 400 dev lines), scored by today's
  scorer (unchanged since `55fe896`).
- **No Gemini or Claude Code row:** neither has a full dev row with the same settings (Gemini was tried on 50 dev
  prompts only), so the rule leaves them out.
- **What the numbers can do:** nothing. They never change the pick, and nothing is trained or tuned after them. A stop
  part way carries on with the same rows. About 16 hours.

### Result (8 Dec, run once)

It ran from 03:40 to 20:45 (with the stop and the restart logged in PICK_RULE.md) and nothing was changed after. Made
by [scripts/final-table.py](scripts/final-table.py) from the saved records; the pick does not change: **the final model
is run 1's step 699.**

| Test split (400: 300 new parts, 100 edits) | Exactly right, dev | **Exactly right, test** | New parts right (300) | Edits right (100) | Ready to print | Compiles | Against run 1 on test: only this row, only run 1, McNemar p |
|---|---|---|---|---|---|---|---|
| **Run 1, step 699 (the final model)** | 24.5% | **27.3%** | 42 | 67 | 86.8% | 92.2% | the final model |
| Untrained, 0-shot | 10.2% | **13.0%** | 0 | 52 | 31.8% | 53.2% | 5, 62, p 1e-13 |
| Untrained, 3 examples | 12.5% | **16.0%** | 3 | 61 | 66.5% | 81.5% | 6, 51, p 6e-10 |
| Untrained, 3 examples found by search | 17.5% | **22.0%** | 27 | 61 | 80.0% | 84.2% | 14, 35, p 0.004 |
| Run 1, 3 examples found by search | 23.2% | **27.0%** | 36 | 72 | 79.0% | 83.5% | 24, 25, p 1.000 |
| Classic model ML-3 (no language model) | 15.5% | **17.5%** | 37 | 33 | 84.5% | 84.5% | 23, 62, p 3e-05 |
| Hybrid 1: run 1 + ML-3 | 26.0% | **29.2%** | 42 | 75 | 99.2% | 99.2% | 8, 0, p 0.008 |
| Hybrid 2: run 1 + ML-4 | 27.8% | **32.5%** | 42 | 88 | 99.2% | 99.2% | 21, 0, p 1e-06 |

- **Training beats every untrained prompt, by a real margin.** Against the best of them, 3 examples found by search,
  run 1 gets 35 prompts it misses and misses 14 it gets (p 0.004). Against the untrained model with no examples:
  62 and 5.
- **Search adds nothing to the trained model** (24 and 25, p 1.0), as on dev.
- **Both hybrids beat run 1 by a real margin** and lose no prompt: hybrid 1 by 8 (p 0.008), hybrid 2 by 21
  (p 1e-06), all of it edits (88 of 100 against 67). Hybrid 2 was the second pair tried on dev, so its dev number could
  have leaned high; the test says the gain is real. Its 99.2% ready to print is the swap (the classic part when run 1's
  does not print), not better answers.
- **The classic model** gets more simple new parts right than run 1 (tier 1: 33 against 25) but far fewer edits (33
  against 67), and knows no part outside its training families.
- **Test reads a little higher than dev for every row** (2.0 to 4.7 points). The rows are compared on the same 400
  prompts, so the margins hold; the levels should be read with dev beside them. Most of run 1's rise is new parts: tier 2
  10 right (dev 3) and tier 3 7 (dev 0). The 7 are all washers, one of the 6 tier 3 families on test that no training
  row has (dev's 3 gave none): a washer is a flat ring, close to the spacers and grommets it trained on. The other 5 give 0 of 83.
- **The guess ceiling on test** (worked out after the run, as the rule says): 85 of 300 creates (28.3%; tier 1 29,
  tier 2 13, tier 3 43, of which 33 kept a true value, so tier 3's leans high). Run 1 gets 42: 25 of tier 1's 29.

| Real-world set real-1 (200 Thingiverse Customizer parts) | **Ready to print** | Compiles | Print checks | Shape overlap, mean | Exactly right | Ready to print against run 1: only this row, only run 1, McNemar p |
|---|---|---|---|---|---|---|
| **Run 1, step 699 (the final model)** | **64.0%** | 76.0% | 64.5% | 0.061 | 0 | the final model |
| Untrained, 0-shot | **17.0%** | 30.0% | 17.0% | 0.016 | 0 | 12, 106, p 6e-20 |
| Untrained, 3 examples | **37.0%** | 48.5% | 37.0% | 0.038 | 0 | 25, 79, p 1e-07 |
| Untrained, 3 examples found by search | **51.0%** | 62.0% | 51.0% | 0.049 | 0 | 24, 50, p 0.003 |
| Run 1, 3 examples found by search | **43.0%** | 50.0% | 43.5% | 0.050 | 0 | 22, 64, p 7e-06 |
| Classic model ML-3 (no language model) | **100.0%** | 100.0% | 100.0% | 0.094 | 0 | 72, 0, p 4e-22 |
| Hybrid 1: run 1 + ML-3 | **99.5%** | 100.0% | 100.0% | 0.084 | 0 | 71, 0, p 8e-22 |
| Hybrid 2: run 1 + ML-4 | **99.5%** | 100.0% | 100.0% | 0.084 | 0 | 71, 0, p 8e-22 |

- **The headline here is ready to print** (it compiles, passes the four print checks and has a named size). Real
  requests state no sizes and describe parts no generator family covers, so no row makes the exact part (0 of 200 for
  every row, mean overlap 0.094 at best): ready to print says a printable part came back, not the part asked for.
- **Training lifts it on real requests:** 64.0% against 17.0% untrained, and against 51.0% for the best untrained
  prompt (50 and 24, p 0.003).
- **Search hurts the trained model here:** 43.0% against 64.0% (64 and 22, p 7e-06); on dev it also cost ready to
  print (72.5% against 82.5%).
- **The classic model's 100% and the hybrids' 99.5% are by construction:** the classic model always answers with one
  of its known parts, written by our generator, which always compiles and passes the checks; the hybrids fall back to
  it. A known part is rarely the asked-for one.

**Why the final model's test answers miss** (`gkod_bench failures ROW --split test --final`, from the saved records,
read after the run like the guess ceiling; nothing is fixed from them):

| Test, 400 prompts | Untrained, no examples | Run 1, step 699 |
|---|---|---|
| Right | 52 (all edits) | 109 |
| Did not compile (first miss) | 187 (no code 59, syntax errors 55, no solid 42) | 31 (unknown variable 18) |
| Print check failures (a part can fail more than one) | overhang 75, flat base 28, too big for the bed 15, not closed 11 | flat base 15, overhang 8, not closed 3 |
| New sizes (t1): missed only on shape | 0 of 100 | 74 of 100; for 68 the median guess misses too |
| New feature pairs (t2): missed only on shape | 2 | 55; for 48 the median guess misses too |
| New families (t3): first miss | compiles 63, checks 28, facts 9 | compiles 24, checks 7, facts 44, shape 18 |
| Most failed stated facts | width 56, height 45, hole count 41 | height 34, hole count 10, width 10 |

- The same picture as on dev: training fixes the code itself (compile failures 187 to 31), and on the trained families
  nearly every miss is a part with the right stated sizes where the request leaves other sizes unsaid and a median
  guess misses too. The gaps are the new families (stated sizes wrong on 44 of 100, heights most) and flat bases.
- **Time per part** (the MacBook M4, one prompt at a time, greedy): run 1 takes 15.7 s an answer on test (median
  15.6 s, 422 tokens on average; 1 of 400 reached the 1,024-token cap, the untrained model 60) and 10.9 s on real-1
  (291 tokens). The classic model takes about 4 ms (measured on dev; its test rows replay saved answers, so their times
  are not its own).

## Run 10: our model reads pictures (from 9 Dec)

The owner asked for our model to see pictures. Run 6's reader check (7 Dec) found that an **untrained** small
vision model makes no better parts with a picture of the right part; that left run 6a (train one) unbuilt. Run 10
builds it: the same idea as run 1, on a base model that can see, taught on pictures of our own training parts.

1. **Base.** Qwen3-VL-2B-Instruct (Apache-2.0), the mlx-community bf16 copy (4.3 GB, sha256 `dee5597b…`, revision
   `c8a67a8`; `ml/scripts/fetch-model.py --model qwen3-vl-2b-instruct-bf16`), through mlx-vlm 0.8.3 (`ml/.venv-vlm`).
   2B, not the 4B used in run 6, so a training pass fits a working day on this Mac.
2. **Pictures.** Every training part drawn by the site's renderer, plain (no bed, no grid, no size label, so no text
   and no scale), iso view, 448 px wide (`ml/scripts/train-pictures.py`). The same style as the benchmark's
   reference pictures. No picture comes from another model.
3. **Rows** (`ml/scripts/picture-rows.py`, `data/train-rows/run10-pictures`): one row for each of the 6,000 training
   parts minus 100 held out for validation; half (by a fixed hash of the part id) send the request words with the
   picture, half the picture alone, both in the site's own words for a create with a picture; the answer is the
   part's generator code. Plus run 1's 1,169 edit rows (words only), so it keeps run 1's edits. No row was written by
   a language model.
4. **Training.** LoRA on the language model only (the vision tower stays as Qwen made it), answers only, one pass,
   batch 1 with 8 rows of gradient accumulation. **The probe (9 Dec, 48 rows): 12 s a row (85 tokens a second), 8.3 GB
   peak, validation loss 0.77 after 6 updates.** A pass over all 7,069 rows would take about 24 hours, so the run uses
   a fixed subset, chosen before any scored look: 2,400 picture rows (1,200 with words, 1,200 picture only, by the
   same hash) and 600 of run 1's edit rows (a fixed shuffle), 3,000 rows in all (`picture-rows.py --picture-limit 2400
   --edit-limit 600`, train sha256 `18eda8bd…`), about 10 hours. LoRA rank 16, alpha 32, dropout 0.05, learning rate
   1e-4 with 20 warm-up updates and a cosine decay, rows up to 2,048 tokens, gradient checkpointing; 375 updates, a
   checkpoint every 75 (every 600 rows).
5. **Readings, named now.** On the first 200 practice requests (never trained on; the fixed list
   `--subset run10-readings`, so a row that resumes still asks those 200), with the reference part's plain picture at
   448 px (`--picture reference --picture-size 448`), greedy, one at a time:
   - **A** run 1, words only (its existing practice answers); **B** untrained Qwen3-VL-2B, picture and words;
     **C** run 10, picture and words; **D** run 10, picture only; **E** untrained Qwen3-VL-2B, picture only.
   - **Main: does it see?** D against E: exactly right (McNemar) and the overlap with the right part (IoU, sign test),
     each p < 0.05 in D's favour.
   - **Does the picture add to the words?** C against A, exactly right, McNemar p < 0.05. Not expected: the words
     already state the sizes, and a plain picture carries no scale.
   - Reported beside: ready to print, compiles, stated sizes, D against A (picture alone against words alone).
6. **Checkpoint.** Of the five (75, 150, 225, 300 and 375 updates), scored on practice requests 201 to 250 (a
   separate 50, `--subset run10-pick`, picture and words plus picture only): the checkpoint with the most exact parts
   over both; a tie goes to the later one. Logged in `ml/PICK_RULE.md` before the first look.
   `ml/scripts/run10-score.py --wait <training log>` does items 5 and 6 in order once training ends: a folder for
   each checkpoint, the ten pick rows, the choice written to `results/run10/pick.json`, then readings B to E.
   **10 Dec: paused, resumed, one checkpoint lost.** The owner paused training at iteration 1,200 (9 Dec, 20:39);
   it resumed from the saved trainer state (optimizer, random state and data position) on 10 Dec. The resumed run
   counts iterations from 1 and names its saves that way, so it overwrote the 75-update checkpoint; the rule now picks
   among the other four (150, 225, 300 and 375 updates), logged in `ml/PICK_RULE.md` before any scored look.
7. **Limits, said now.** It learns pictures of the 15 kinds of part it trained on, drawn the way our renderer draws
   them. A photo, a sketch or a cartoon (like the chameleon tried on 9 Dec) is a different picture; that is a later
   step (sketch-style renders, photos of printed parts), not this run.

8. **Results (10 Dec, 20:32).** Checkpoint 3,000 (375 updates) was picked: 6 exact parts on the pick 50 with words,
   level with 2,400, so the later one (1,200: 5, 1,800: 4; none with the picture alone). The readings, on the first 200
   practice requests:

   | Reading | Exactly right | Compiles | Stated sizes | Overlap (IoU) |
   |---|---|---|---|---|
   | A run 1, words only | 24.5% | 100% | 98.0% | 0.885 |
   | B untrained, picture and words | 0.0% | 0.0% | 0.0% | 0.000 |
   | C run 10, picture and words | 24.5% [19.1, 30.9] | 100% | 94.5% | 0.894 |
   | D run 10, picture only | 0.0% | 99.0% | none stated | 0.402 |
   | E untrained, picture only | 0.0% | 0.0% | none stated | 0.000 |

   - **Main, does it see? Not met.** D against E: exactly right 0 and 0 (p 1). The overlap is far higher (0.402 against
     0.000, sign p 5e-60), so it learned the kind and rough shape of a part from the picture, but never the exact part:
     a plain picture has no scale, and the exact-part test needs every size.
   - **Does the picture add to the words? No**, as expected: C against A 9 and 9 (p 1), with a small overlap gain
     (+0.008, sign p 0.02) and slightly fewer sizes right (2 against 9, p 0.07).
   - Run 1 step 699 stays the picked model. Picture first stays a site feature: a picture can say which part, the words
     must say the sizes. The untrained 2B model writes no working OpenSCAD at all, with or without the picture.

## Our model in the browser (9 Dec)

The "GKod model" engine needs the API and the model server on the owner's Mac, so a visitor could not use our model.
This puts a copy of the tested model (run 1, step 699) in the visitor's own browser: it downloads once, runs on the
graphics chip through WebGPU, and needs no key and no server. Nothing a visitor types leaves the computer.

**How the copy is made and run.**

- Merge: `mlx_lm fuse` folds the adapter into the bf16 base weights (`ml/models/gkod-run1-s699-fused`). On 50
  practice requests the merged model makes the same 9 exact parts as base + adapter, and 29 of 50 answers are the
  very same text (the rest differ in small details from rounding).
- Export: `ml/scripts/export-onnx.sh [int8|kqmixed|plain]` runs onnxruntime-genai's model builder for WebGPU: one ONNX
  graph with GroupQueryAttention, weights in 8 or 4 bits (MatMulNBits, blocks of 32), activations in 16 bits. Its own
  virtualenv (`ml/.venv-onnx`, Python 3.12, `ml/requirements-onnx.txt`).
- Run: ONNX Runtime Web 1.31.1 on WebGPU in a Web Worker, with my own greedy loop
  (`app/src/engine/browserModel/runner.ts`: the cache of past keys and values stays on the GPU between steps, only
  the last position's logits come back, and a half-float argmax picks the next token, first index on a tie). The
  tokens come from tokenizers.js. The files are kept in the browser's Cache Storage, so a second visit needs no
  download.
- Score: `ml/scripts/onnx-prompts.py` writes the first 50 practice requests with their replay keys, the prompt text
  from the model's own chat template and the token ids; `e2e/onnx/answer.mjs` answers them in headless Chrome on
  WebGPU through the same runner the site uses, checking first that the page builds the very same prompt text and
  token ids; `gkod_bench run --engine replay` scores the answers as a row. Practice requests only, never dev or test.

**Which copy.** Three exports, picked by a rule logged before the deciding runs (`ml/PICK_RULE.md`, 9 Dec): the
smallest copy whose compile and stated-size rates on WebGPU are at most 2 prompts below the tested model's, and whose
exact parts are not fewer than 6.

| 50 practice requests, greedy | Download | Exactly right | Compiles | Print checks | Stated sizes | Ready to print | Same text as the tested model |
|---|---|---|---|---|---|---|---|
| The tested model (MLX, bf16 + adapter) | | 9 | 50 | 50 | 49 | 50 | |
| 4-bit (plain), on the CPU (onnxruntime-genai) | 850 MB | 12 | 43 | 39 | 36 | 39 | 4 |
| 4-bit (plain), WebGPU | 850 MB | 13 | 44 | 42 | 40 | 42 | 5 |
| 4-bit k-quant, sensitive layers 8-bit, WebGPU | 1.1 GB | 11 | 49 | 47 | 44 | 47 | 8 |
| **8-bit, WebGPU (picked)** | **1.9 GB** | **9** | **50** | **50** | **49** | **50** | **23** |

- **The 8-bit copy behaves like the tested model:** the same 9 exact parts (none gained, none lost), every answer
  compiles and passes the print checks, and 23 of 50 answers are word for word the same.
- **4 bits changes the answers too much.** No 4-bit copy lost an exact part, but they break other answers: an unknown
  variable, a size that no longer matches the request. Their extra exact parts (4 gained, none lost, for plain) are no
  real margin on 50 (McNemar p = 0.125), so the 8-bit copy was picked by the rule, though it is the largest download.
- The same 4-bit file answers differently on the CPU and on WebGPU (the two do their sums in a different order), so
  the score that counts is the one in the browser.
- Speed in headless Chrome on the M4 (16 GB): 26 tokens a second for the 8-bit copy, 32 for 4-bit, so a median part
  takes about 14 s (measured while other jobs shared the machine). The CPU runtime in Python was faster (49 tokens a
  second for 4-bit); the browser loop has room to speed up.
- Browsers without WebGPU do not see the engine; Gemini stays the default there.
- **Hosting.** `ml/scripts/publish-browser-model.py --model ml/models/gkod-run1-s699-onnx-int8` stages the files the
  worker downloads, the system prompt (checked against the site's), the browser copy's card
  (`ml/model-card/browser/README.md`) and a sha256 list; `--push --repo <id> --public` uploads them with an `HF_TOKEN`.
  The site reads the address from `VITE_GKOD_BROWSER_MODEL` at build time, so the engine stays hidden on the public
  site until the model is uploaded. Not uploaded yet.

## The family test (built 5 Dec)

No run has made a single good part of a family it never saw: run 1 gets 0 of the 100 tier 3 prompts of dev, with a mean
overlap of 0.25 (0.89 on easy requests of families it knows). Those parts can be made: on the 12 of them that were asked,
Claude Code made 8 good ones. Before anyone writes new part families into the generator, this test asks the question
behind that work: **does seeing more families help with a family never seen?** It picks no model, looks at no dev
prompt and needs no download.

1. **Hidden families.** The 15 training families are put in a fixed order (sha256 of the name and a seed,
   `subsets.family_order`). The first four are hidden from training: spacer, tray, bit_holder and shelf.
2. **Three runs** (`ml/configs/families-4.toml`, `-7`, `-11`) train on the next 4, 7 and 11 families in that order. Each has
   1,600 new parts and 200 updates with run 1's settings, so more families means fewer examples of each (400, about 229,
   about 145). No edits: they are drawn from every family and would show the hidden ones.
3. **The measure.** Each run's last step, and the untrained model, answer the same 240 practice requests of the hidden
   families, 60 each, 16 at a time (`gkod_bench run --split practice --subset hidden-families`, results in
   `data/families`). Run 1 answered the same requests on 29 Nov, and it has seen all 15 families, so it shows what knowing
   them is worth.

**Readings, named before training (5 Dec):**

- **Main:** good part, 11 families against 4, on the 240 requests (McNemar p < 0.05 is a real gain).
- **Beside it:** the mean overlap and the stated sizes, the same pair; then the step from 7 to 11, and each hidden family by
  itself (bit_holder and shelf have a body like one in every run, spacer and tray have not).
- **What follows.** A real gain in good parts: new families go into the generator, and a run with them comes next. Only
  the overlap or the sizes rise: that is written down, and new families wait until after the bigger base model. No
  gain: new families are not worth building for this model.

**Result (5 Dec): no gain.** Each run's last step on the 240 requests of the four hidden families (60 each):

| | Good part | Right part | Mean overlap | Stated sizes | Compiles |
|---|---|---|---|---|---|
| Untrained | 0 | 0 | 0.09 | 8 | 107 |
| 4 families | 8 | 0 | 0.44 | 74 | 197 |
| 7 families | 6 | 1 | 0.33 | 69 | 210 |
| 11 families | 6 | 3 | 0.32 | 82 | 193 |
| Run 1 (has seen all 15) | 138 | 70 | 0.88 | 240 | 240 |

- **Main reading:** good part, 11 families against 4: 6 against 8 (only 11: 3, only 4: 5, p 0.73). No gain.
- **Beside it:** the overlap falls with more families (0.32 against 0.44, sign p 0.004, the other way); stated sizes 82
  against 74 (p 0.37). From 7 to 11: good part level (6 and 6), overlap level (0.33 and 0.32).
- **By family** (good part, then overlap, for 4 / 7 / 11 families): bit_holder 5, 5, 3 (0.55, 0.52, 0.43); shelf 3, 0, 0
  (0.80, 0.35, 0.31); spacer 0, 1, 3 (0.34, 0.28, 0.42); tray 0 in every run (0.08 to 0.16). The 4-family run's high
  shelf overlap (54 of 60 at 0.5 or more) is likely borrowed from one of its four families: it is gone once more families
  share the 1,600 rows. Spacer, the
  simplest body, is the only family that rises with more families, and only to 3 of 60.
- **What it means.** Any trained run learns the format (good code, print checks, stated sizes), but a family it never saw
  stays out of reach whether it saw 4 other families or 11. Knowing the family is what counts: run 1, which saw all four,
  makes 138 good parts of the same 240. So, as named beforehand, **new families are not worth building for this model**:
  each would help only its own requests, and only after it is in the training data. The never-seen tier waits for the
  bigger base model.
- One limit, set by the design: every run had 1,600 rows, so more families meant fewer rows of each.

## The classic-ML model (`ml/tree`, built 3 Dec)

A second answer to "is a language model needed for this?": the same requests, with no language model at all. It learns
only from v1 train and v1-ext parts and the v1 train edits (every file hash-checked), trains on the CPU in about 30
seconds and answers in about 4 ms. It never writes code itself: it picks a structure, sizes or an edit, and the
generator's own serializer writes the code (`gkod-datagen tree-code`, `edit-code`, `code-tree`), so every answer is the
site's own format with sliders.

```sh
export DYLD_LIBRARY_PATH="$(brew --prefix expat)/lib"; cd ml
.venv/bin/python -m tree train --out ../data/ml/ml3 --fill nearest --edits
.venv/bin/python -m tree answers --model ../data/ml/ml3 --split practice --out ../data/ml/ml3-practice.jsonl
cd .. && ml/.venv/bin/python -m gkod_bench run --engine replay --answers data/ml/ml3-practice.jsonl --split practice --results data/ml/results
```

**New parts.**
1. *Structure* (`model.py`): TF-IDF of the request's words and character n-grams, digits masked, into a logistic
   regression over 298 structures (family, body, features with their face, pattern and flags, and the part's exact set
   of named sizes).
2. *Numbers*: each number in the request (digits, words such as "four", `80 x 50 x 4` groups, cm) is given to one named
   size by a logistic regression over the words around it, then by the best one-to-one assignment over the structure's
   sizes; the three likeliest structures compete on structure and numbers together.
3. *Sizes the request leaves out*: the median of the 15 training parts most like it (`--fill nearest`; `median` uses the
   structure's own median). Where the generator's rules refuse the combination, the unstated sizes are borrowed from the
   closest real parts, one after another.

**Edits** (`edits.py`). The part on screen is found from its code: each structure with the same size names is written
out with the code's sizes, and the one that gives back the very same code is the part. Every operation that part allows
is then listed (a size set to or moved by each number, a scale, a feature removed, one hole or two, a feature added) and
ranked by a logistic regression over the sentence's words crossed with what the operation does. The generator applies
the winner. With the true operation, this writes the dataset's new code for 600 of 600 sampled training edits, so an
edit is right when the sentence is read right.

**Measured so far** (practice set: 1,600 fresh train-family requests it never trained on; the strict score is the
benchmark's, as for every row):

| | Structure right | Stated sizes right | Both |
|---|---|---|---|
| ML-1 (median sizes) | 95.4% | 99.2% | 94.9% |
| ML-3 (similar parts, edits) | 95.2% | 99.2% | 94.7% |

- Held-out edits (434 train edits whose source part was held out; some features were added after reading their misses,
  so this is a tuning number): 399 come out exactly as the dataset's new code; "add" edits 7 of 39, because their
  unstated sizes are random.
- The sizes a request leaves out are mostly random in the generator: the structure median is exactly right for 12.9% of
  them, the similar-parts median for 14.0%. So this model meets the same guess ceiling as the language model, and cannot
  beat it there.

- *Strict score, practice set* (1,600 new parts): ML-1 365 right (22.8%), ML-3 402 (25.1%), run 1 of the language model
  392 (24.5%). ML-3 and run 1 tie (McNemar p 0.53).
- *Strict score, dev* (400, one logged look): ML-3 alone 62 right (15.5%) against run 1's 98 (24.5%). It is level on new
  parts of the families it trained on (27 against 24 of 100), has nothing for held-out feature pairs and new families,
  and knew the part behind only 39 of the 100 edits.

**A part it does not know** (ML-4). An edit that only changes named sizes, or scales them all, needs no knowledge of the
part: the size is changed in the code itself and its slider range widened if it must be. Anything else (taking a feature
out, putting one in) is left to another model. Tuned on train edits with each family hidden in turn: it answers 74% of
3,000 edits, and 97.7% of those are right.

**With the language model** (`hybrid.py`, `python -m tree hybrid`). Two fixed rules, which read only what the site knows
when it answers: an edit goes to the classic model when its answer compiles and passes the print checks, else to the
language model; a new part goes to the language model, and to the classic model only where the language model's part
fails those checks and the classic one passes. On dev, with run 1:

| | Right part | Edits right | New parts right |
|---|---|---|---|
| Run 1 alone | 98 of 400 (24.5%) | 71 of 100 | 27 of 300 |
| Hybrid 1 (ML-3) | 104 (26.0%), p 0.07 | 76 | 28 |
| **Hybrid 2 (ML-4)** | **111 (27.8%), p 0.002** | **83** | 28 |

Hybrid 2 was made after reading hybrid 1's dev result, so its number leans a little high; the test split is the clean
one. Its gain is edits only. It shows a part that prints 99% of the time, but by construction: where the language model's
part fails the checks it shows the classic model's instead, and of the 65 new parts swapped in this way only 1 was the
part asked for.

**A size fixer (H3), counted on the practice set and not built (6 Dec).** The plan's third pair: the classic model's
tagger reads the sizes a request states, and where the language model's code has a top-level size of the same name with
another value, the tagger's value replaces it. Before scoring anything, a count of what it would touch on the 1,600
practice requests (the tagger's sizes from `data/ml/ml3-practice-clean.jsonl`):

| Language model | Answers it would change | Of them, sizes wrong now | Of them, right part now |
|---|---|---|---|
| Run 1, step 699 | 13 | 4 | 2 |
| Run 7, step 414 | 27 | 9 | 1 |
| Run 8, step 478 | 21 | 9 | 2 |

At most 9 of 1,600 answers could become right, too few for a real margin even if every change helped, and most changes
would land on answers whose sizes are already right (where the tagger is the one that is wrong). Run 7's wrong hole
counts are out of its reach: of its 53 answers with a wrong hole count, 43 have no count size at all, 7 already state
the asked count but draw another number of holes, and it would change 1. So it was not scored.

**On the site** (`serve.py`, `ml/scripts/serve-edits.sh`, port 8091). The API's `/make` recognises an edit by the site's
fixed words and asks this model first; whenever it has no answer, or is not running, the language model answers as before.
Real sentences are wider than the benchmark's, so here it is stricter (`scope.py`): it must know every word, the sentence
must ask for one thing and not say what to leave alone, its best reading must score above zero, and the edited part must
compile and pass the print checks. With each part family hidden in turn it then answers 69% of the 3,000 train edits, and
98.8% of those are right. Those rules were added after the dev rows above, which were scored without them, so the site's
pair is not exactly the one that scored 27.8%. New parts are always the language model's on the site: the "swap in a part
that prints" rule is not used there, because the part it swaps in is almost never the one asked for. On this Mac an edit
took 0.2 to 0.5 s from this model and 19 to 30 s from the language model (6 requests, 3 Dec, no training running).

**Limits.** Alone it knows only the training families' structures; a never-seen family gets the nearest part it knows,
and it understands the generator's wording and its everyday variants, not free speech. Full-dev rows of
it are comparison rows (`ml/PICK_RULE.md`), never "the final model".

## Tonight: baseline rows on the dev set

```sh
sh ml/scripts/night-baseline.sh
```

[scripts/night-baseline.sh](scripts/night-baseline.sh) runs two rows of the untrained model on the 400 dev prompts (300
create, 100 edit), one after the other, each under the night-run script:

```sh
DYLD_LIBRARY_PATH=/opt/homebrew/opt/expat/lib ml/.venv/bin/python ml/scripts/night-run.py --name baseline-dev-0shot -- \
  ml/.venv/bin/python -m gkod_bench run --engine local --split dev --shots 0
# then the same with --name baseline-dev-3shot and --shots 3
```

The benchmark names the rows `local-qwen2.5-coder-1.5b-instruct-0shot` and `-3shot`: greedy decoding, at most 1,024
answer tokens, the site's system prompt, and for `-3shot` the 3 fixed training examples (`gkod_bench fewshot` lists
them). A low-disk stop or Ctrl-C ends the night. A row that still fails after three restarts lets the next row run.
Started again, the script carries on: a finished row is not run again and an unfinished one resumes at its first
missing prompt. Only `--split dev` is read; the benchmark refuses the test split without `--final`.

Before starting: the Mac plugged in (the script refuses to start on battery), the lid open, the browser closed and no
other heavy work.

**How long: about 3.5 to 4.6 hours.** Worked out from the speeds measured above and the real prompt lengths (the
model's tokenizer on the benchmark's own prompts), plus 1 s a prompt for scoring:

| Part | Prompts | Prompt tokens (mean) | Answer tokens | Seconds a prompt | Hours |
|---|---|---|---|---|---|
| 0-shot, create | 300 | 433 | 250 to 405 | 10 to 15.5 | 0.8 to 1.3 |
| 0-shot, edit | 100 | 884 | 400 to 525 | 16 to 20 | 0.4 to 0.6 |
| 3-shot, create | 300 | 1,503 | 460 to 573 | 20 to 24 | 1.7 to 2.0 |
| 3-shot, edit | 100 | 2,872 | 460 to 573 | 21 to 26 | 0.6 to 0.7 |
| All | 800 | | | | 3.5 to 4.6 |

- Answer lengths: the low end is answers that stop by themselves (the four smoke answers that stopped averaged 245
  tokens; the reference code averages about 400 tokens for create and for edit; two 3-shot answers in a two-prompt
  check of this command were 458 and 464 tokens). The high end has 1 answer in 5 running to the 1,024-token limit, as 1
  in 5 did in the smoke test.
- Speeds: reading 850 tokens/s; writing 29 tokens/s for 0-shot (measured with nothing else running) and 27 for 3-shot
  (assumed a little slower for the longer prompts). With other work running the Mac wrote 21 to 22 tokens/s, and at 4%
  battery 15 to 25. At 22 tokens/s the night takes about 4.5 to 6 hours.
- Writing 8 answers at once gave 144 tokens/s in a throwaway test, about five times faster. The benchmark answers one
  prompt at a time, so tonight does not use it. Batched answers may not match one-at-a-time greedy answers token for
  token, so it would need its own check before any row used it.

## The benchmark harness

[bench/](bench) is the Python package `gkod_bench`. It runs one row (an engine with fixed settings) over the prompts of a
frozen split, once each, and scores every answer by code. Engine answers are results only: they go to `results/`
(git-ignored) and never into any training, dev or test data.

```sh
# on the Mac (with the local model):
DYLD_LIBRARY_PATH="$(brew --prefix expat)/lib" ml/.venv/bin/python -m pip install -r ml/requirements.txt -r ml/requirements-dev.txt -e ml/bench
# anywhere else (Gemini, Claude Code and the tests; numpy only):
python3.12 -m pip install -r ml/requirements-dev.txt -e ml/bench
```

It also needs Node 22.18 or later, the repo's Node packages and the OpenSCAD web build (`npm ci`, `npm run
fetch:openscad`), since compiling and the print checks run in the site's own code through `gkod batch`
([tools/README.md](../tools/README.md)).

```sh
ml/.venv/bin/python -m gkod_bench run --engine local|gemini|claude-code [--shots 0|3] [--split dev] [--limit N] [--row NAME]
ml/.venv/bin/python -m gkod_bench summarize --row NAME [--split dev]
ml/.venv/bin/python -m gkod_bench rescore --row NAME [--split dev]
ml/.venv/bin/python -m gkod_bench compare ROW_A ROW_B [--split dev]
ml/.venv/bin/python -m gkod_bench fewshot
ml/.venv/bin/python -m gkod_bench curve --run RUN_FOLDER [--subset dev-curve] [--batch N] [--max-checkpoints N] [--plot-only]
ml/.venv/bin/python -m gkod_bench subset [dev-curve] [--write]
ml/.venv/bin/python -m gkod_bench same-answers ROW_A ROW_B
```

- `run` asks the engine once per prompt and scores the answer. `--limit` runs only the next N prompts, so a row can be
  run in stages. Running the same command again carries on: prompts with a scored answer are skipped. The prompts come
  in a fixed mixed order (by the sha256 of their id), so a part-done row already covers every tier. A row carries on
  only with the engine settings, few-shot examples, system prompt, set files (by sha256) and scoring settings it began
  with; every record keeps the sha256 of the set file its prompt came from, and `summarize` and `rescore` refuse a row
  whose set files have changed, so answers scored against two versions of a set never mix.
- `summarize` writes the summary again from the saved records. `rescore` scores the saved answers again with the
  current scorer (for a new measurer) without asking the engine. Both work out the split's guess ceiling first if it
  has none yet (a few minutes for dev's 300 create prompts, once; `run` only reads it). `compare` puts two rows side
  by side on the prompts both have answered. `fewshot` prints the fixed examples.
- Other options: `--tiers t1,t3`, `--model` (a local model folder, a Gemini model id or a Claude Code model name),
  `--adapter` (a trained LoRA folder for the local model), `--max-tokens` (1,024), `--temperature` and `--seed` (the
  local model: 0 and 0 unless given; Gemini: sent only when given, since the site sends neither), `--rpm` (Gemini
  requests a minute, 10) and `--retries` (4), `--effort` (Claude Code), `--workers` (compiles at once while scoring, 4),
  `--no-slider-ends`, `--subset` (only the prompts of a fixed dev subset, such as dev-curve), `--batch` (the local
  model answers that many prompts at once; off by default, see "Learning curve") and `--picture reference` with
  `--picture-views` and `--picture-size` (a picture row, below).
- `curve`, `subset` and `same-answers` are described under "Learning curve" above.

**The test split stays closed.** Every command refuses `--split test` unless `--final` is given, before any engine
starts or any file is read; the data loader refuses it too. Only the day 10 run passes `--final`. A split's files are
checked against [datagen/sets-v1.sha256](../datagen/sets-v1.sha256) before they are used, and every row must belong to
the split it is read from.

### The same prompt for every row

- **Words.** Every engine gets the site's system prompt and the site's words for the request (`Make this part: ...`)
  or the edit (code A, then `Change it like this: ...`). They are read at run time from
  [app/src/engine/prompts.ts](../app/src/engine/prompts.ts) through `gkod batch`, so there is no copy to drift. The
  system prompt's sha256 is saved with the row, and a row cannot be resumed with a different one.
- **Answer.** The code is the first code block, by the site's rule ([app/src/engine/extract.ts](../app/src/engine/extract.ts)).
  [bench/gkod_bench/extract.py](bench/gkod_bench/extract.py) is a line-for-line copy; the shared cases in
  [bench/tests/fixtures/extract_cases.json](bench/tests/fixtures/extract_cases.json) are checked against the site's own
  code by `npm test` (tools) and against the copy by pytest.
- **One answer.** Single-shot rows ask once. An answer, once received, is final. A request that got no answer for a
  reason that passes (a rate or usage limit, a busy server, a dropped connection, a session that did not start) is
  recorded as an error, not as a wrong answer, and the next run asks again; a run stops after 3 such prompts in a row.
  A prompt the engine turns down (Gemini's 400, after the try without the thinking setting), or that runs out of time
  (Claude Code's 900 s) or turns, is the engine's answer: it is scored as no code and counts in every rate, so a row
  cannot drop the prompts it fails on. Summaries count these as `engine_failures`. A run stops after 3 of them in a
  row, since that is more likely the setup than the model.
- **Few-shot.** `--shots 3` puts 3 fixed training examples before the request, as earlier turns: the site's words for
  the example's request, then its code as one block (the way training rows write answers). They are picked by a rule
  written down in [bench/gkod_bench/data.py](bench/gkod_bench/data.py), not by how well they work: for create, the first
  spacer, plate and bracket in `train/create.jsonl` with exactly one feature (`s101-000008`, `s101-000090`,
  `s101-000002`); for edits, the first size, add and remove edits in `train/edit.jsonl` whose code A is at most 40 lines
  (`e102-000000`, `e102-000006`, `e102-000014`). Their ids and the train file's sha256 go into the row's `run.json`.
  The site's hand-written examples and anything under `prints/` are never used.

### Engines

| Engine | How it answers | Settings saved with the row |
|---|---|---|
| `local` | mlx-lm, the model loaded once, its own chat template, greedy decoding (or a fixed temperature and seed), at most 1,024 answer tokens | model folder, weights sha256, adapter and its sha256, decoding, mlx and mlx-lm versions |
| `gemini` | the Interactions API with the site's body (system instruction, input, `store: false`, thinking level low); few-shot examples go in as earlier steps (`user_input`, `model_output`) | model id, API, date; each answer keeps its date and the reply's model and token counts |
| `claude-code` | headless `claude -p`, zero-shot, with the GKod MCP server's compile, check and render tools and no other tool: the "with tools" row, reported apart from the single-shot rows | CLI version, model, effort, the tool list, the one added line, date; each answer keeps its models, turns, tool calls, time and cost |

- **Local.** One prompt at a time. The answer's token counts, speed, peak memory and whether it hit the token limit are
  saved with it.
- **Gemini.** The key is read from `.env` (`GEMINI_API_KEY`) when a request is sent, and is never printed, logged or
  saved. Unlike the site there is no fallback to another model: a row is one model. A 429, 5xx or network failure is
  sent again after a wait; a wrong key or a model the key cannot use stops the run; a prompt turned down is an answer
  with no code.
- **Pictures (Gemini and the vision model).** A picture row (`--picture reference`) sends every create prompt the way the site sends a
  create with a picture (`buildBody` in [app/src/engine/gemini.ts](../app/src/engine/gemini.ts)): the site's words for
  a create with a picture attached (from `gkod batch`, so they cannot drift), as a text part, then the picture as an
  image part; `--picture-views iso,side` sends two pictures in that order (the site sends one). The only source,
  `reference`, is the prompt's own reference part, compiled with the site's compiler (its STL checked against the set's
  label) and drawn by `gkod render --plain`: no bed, no grid and no size label, so no text, numbers or scale. It shows
  the right part, so it is the best case for any picture pipeline, never what a visitor has. Pictures are PNG, 1,024
  pixels across by default (the site's limit), drawn again each run into `results/pictures/` (the renderer gives the
  same bytes for the same part), and each record keeps their paths and sha256. The row keeps the picture settings, so
  it cannot resume with others. Edits stay text only; few-shot rows and the other engines refuse a picture. The vision model (`--engine vlm`, run 6's
  reader check, below) takes the same pictures as a local file each.
  The picture test (29 Nov) runs on `--subset picture-test`: 50 dev create prompts outside dev-curve, picked by a
  seeded rule (`picture-test-v1`; t1 17, t2 16, t3 17, spread over families like dev-curve's rule, in
  [bench/gkod_bench/subsets.py](bench/gkod_bench/subsets.py)), so dev-curve stays clean for checkpoints;
  `gkod_bench subset picture-test` checks the file against its rule. Result (Gemini 3.1 Flash Lite, thinking low,
  temperature 0): text only 6 of 50 right, with the iso picture 6 of 50 (the same 6), with iso and side pictures 8 of
  49 (McNemar p 0.5 against text only; one prompt thought for over 90 s on every try and got no answer). Even a picture
  of the right part gave no clear gain.
- **Claude Code.** The session gets the site's system prompt (`--system-prompt`) plus one line saying the tools are
  there and that its last message is read as the answer (`--append-system-prompt`); the request goes in on standard
  input. Built-in tools are off (`--tools ""`), only the GKod server is loaded (`--strict-mcp-config`), no user or
  project settings are read (`--setting-sources local`), and only `compile_part`, `check_part` and `render_part` are
  allowed: `list_examples` and `preview_example` are denied, because they show the site's hand-written examples. Each
  answer checks the tool list the session reports and the run stops if anything else is there. It runs on the owner's
  plan, so run it in stages with `--limit` inside the 5-hour limit.

### Scores, all by code, for every prompt

- **Right part** (the headline, `right_part`). True only when the answer compiles, passes all four print checks,
  passes every measured stated fact (for a create these include its stated sizes read from its named sizes, below),
  overlaps the reference part by at least 0.99 (best turn, both parts compiled with `$fn = 48`), has as many separate
  pieces (shells) as the reference and as many through holes (genus, added up over its surfaces), and, for an edit,
  has the right size block. Each record keeps `right_part_failed`, the checks it missed; summaries count them. The
  rule is `right_part` in [score.py](bench/gkod_bench/score.py), and summaries and `compare` work it out again from
  each record's saved measurements, so records scored before it existed count too. The threshold is one constant,
  `RIGHT_PART_IOU`; how it was picked and what it cannot see are below.
- **Good part** (`good_part`, added 29 Nov; reported, never picks). For a create: every right-part check, with the
  shape overlap lowered to 0.9 (`GOOD_PART_IOU`), so a part with every stated size right but a different guess for a
  size the request leaves out still counts. For an edit it is right part. It is looser than right part: on the 27 Nov
  picture review it passes all 11 right answers, all 3 near misses and 5 of the 142 wrong ones (a missing rim or
  raised edge, holes in the wrong leg of an L, a cross slot shrunk to a nick). 0.9 was set after run 1's dev-curve
  looks, so it describes only; `right_part` is unchanged (same verdict on all 2,599 saved dev records).
- **Printable part** (`printable_part`, added 29 Nov; reported, never picks). The answer compiles, passes all four
  print checks and has at least one named size for the sliders. It says nothing about the shape, so a plain block
  passes; it is the part of the score code can check on a request that states no sizes (the real-world set). Full
  dev: untrained 39.8%, run 1 step 699 82.5%.
- **Compiles.** The answer's code compiles with the site's pinned OpenSCAD build and rules: warnings are errors, no
  `minkowski()` or `text()`, 10 second limit, a non-empty mesh. A compile that hits the limit is compiled once more,
  alone, so a stall of the machine does not count against the code (both tries are saved).
- **Passes the print checks.** All four checks for the Anycubic Kobra 2 Neo bed (220 x 220 x 250 mm, 45 degree
  overhangs). False when it does not compile.
- **Stated sizes match** (`stated_sizes_match`; called "meets the request" before 28 Nov, and records still carry
  `meets_request` and `meets_request_strict` as copies). It is loose: a solid block of the right size passes for a
  tray, and in the picture review of the two baseline rows only 2 of the 69 create answers it passed (before stated
  sizes were read from code) were the part asked for. Each fact the request states is marked pass, fail or unmeasured:
  - an overall size (a fact with an axis) passes when the answer's bounding box is within 0.5 mm (plus 0.0001 mm, as
    the STL's corners are 32-bit numbers and 2.7 comes back as 2.70000005) on the side matched to that axis (two sides
    for a diameter). No prompt says which side is x, and some parts are drawn lying on their side (hooks, clips,
    saddles, handles), so the prompt's overall sizes are matched to the box's three sides in the one order that fits
    the most of them (then the smallest total error, then the order as drawn): a right part standing up passes.
    `stated_sizes_match_strict` keeps the stricter result, every size on the axis the reference is drawn with, as a
    second column that is labelled as such and is not a score;
  - stated hole counts (keys ending in `hole_count`, joined by `slot_count` when needed) are checked with the mesh's
    genus, its number of through holes. They are measured only when the reference part is one closed body whose genus
    is exactly the stated total, so the genus is known to count those holes and nothing else. When two counts make the
    total (the holes in each arm, or holes and slots), the genus measures only their sum: one added fact,
    `holes_total`, is measured and the two counts are marked unmeasured, so the right total in the wrong places passes
    once, not twice. The answer's count is the genus of all its closed surfaces added up, so a second piece brings its
    own holes and a hidden hollow brings none; an answer that is not closed fails the count, since the reference
    showed it can be counted;
  - for a create, every other stated size in mm that is a named size of the reference (a hole diameter, a slot
    width, a floor or a lip, a wall, a spacing: 630 facts on dev, all of them) is read from the answer's code, from
    its named sizes as the compiler lists them for the site's sliders. It passes when the answer's size of the same
    name has the stated value within 0.05 mm, or, when there is none of that name, when another named size has that
    value (for a diameter, a size named as a radius with half of it). This reads the code, not the mesh: a size that
    is hard-coded, or named and then not used as named, is not seen, and an answer that keeps its sizes inside a module
    fails. The site's system prompt asks every engine to put each size, hole and slot sizes included, at the top of the
    file as a named number, so the rule is the same for every row. It exists because the overlap cannot see these
    sizes: a 3.5 mm hole drawn 2.8 mm, or a 1.8 mm floor drawn 1.4 mm, still overlaps the reference by 0.99 or more.
    Edits leave sizes to the size block;
  - every other fact (flags such as countersunk holes or rounded corners, and an edit's stated sizes) is unmeasured
    until a measurer exists.

  Stated sizes match when the answer compiles and every measured fact passes. With no part every measurable fact
  fails. A prompt with nothing measured is left out of that rate and counted on its own. Summaries give the measured
  and unmeasured counts, and the reasons.
- **Shape overlap.** Voxel intersection over union with the reference part (code B for an edit), after moving each
  bounding box's min corner to the origin, best of the 24 ways the answer can be set down on a face of its box (turns
  only, no mirror images), so a right part drawn lying another way scores 1. `iou_as_drawn` is the answer as drawn,
  not turned. Both parts are compiled again for it with `-D $fn=48` (the generator's own value, so a reference keeps
  its mesh), which overrides the file's top-level `$fn`: a right cup with a 1.6 mm wall drawn with `$fn = 32`
  overlapped only 0.93 before, and one with no `$fn` 0.87. A `$fn` given inside one call (`cylinder(..., $fn = 6)` for
  a hexagon) is part of the shape and is kept, so an answer that sets coarse circles call by call is still marked
  down. If either part does not compile that way, both are compared as drawn (`iou_detail.fn` is then empty). The
  voxel size is the longer of the two parts' longest sides divided by 200, and the grid is a little off round numbers
  in x, y and z, so a flat face never sits exactly on a row of voxel centres; the 24 turns take 10 to 100 ms a part.
  0 when there is no part.
- **Edits: the size block.** The answer's named sizes, read by the compiler as the site's sliders read them, against
  code B: every kept size has the same name, value and caption; every changed size has its new value; every removed
  size is gone; every added size is there as a new size (a name code A did not have) with its value. Names of added
  sizes are free, so one is matched by its own name first and then by value. A size left in that no longer does
  anything counts as not removed. An answer that is code A, or whose part is code A's part (same STL), fails the size
  block, so sending code A back never passes an add, or a count edit that changes no named size (two gussets for one).
- **Slider ends** (extra). The answer is compiled at the min and at the max of each of its named sizes (up to 30). An
  answer with no named sizes has no sliders, so it fails this; summaries also give `has_named_sizes`, the share of
  compiled answers with any named size.

Every scored prompt also compiles the reference again and saves whether its STL sha256 still matches the set's label.

### How the right-part threshold was picked

Against the picture review of the two baseline rows (27 Nov): 156 compiled answers it described, each with its
verdict and the measurements `right_part` reads, are in
[bench/tests/fixtures/right_part_review.json](bench/tests/fixtures/right_part_review.json) (answers that did not
compile fail at any threshold and are left out). "Right" means the part asked for; for an edit, shape and sliders
both. "Near miss" means the right body with a small feature the review called wrong.

| Overlap needed | Right (11) | Wrong (142) | Near miss (3) |
|---|---|---|---|
| 0.95 | 11 pass | 3 pass | 3 pass |
| 0.98 | 11 pass | 1 pass | 3 pass |
| **0.99** (used) | **11 pass** | **0 pass** | **2 pass** |
| 0.995 | 10 pass | 0 pass | 1 pass |

- This evidence is thin. 10 of the 11 right answers overlap exactly 1, so they cannot test a threshold: four are code
  B word for word, and one (`e204-000000`, 3-shot) is code B with `$fn` left out, which was 0.9996 before shapes were
  compared at `$fn = 48`. So the cut rests on one right create, `s201-000014` (3-shot, 0.9904, 0.0004 above it), and
  one wrong answer, `s201-000019` (3-shot, 0.9847: the right L with both holes in the base instead of the upright, so
  the hole count matches), the highest wrong one that only the overlap fails. Any threshold above 0.9847 and up to
  0.9904 gives the 0.99 row. Only three other answers that fail nothing but the shape come anywhere near it (0.981,
  0.978 and 0.968).
- The counts above are after the evening rescore (28 Nov), which changed no verdict in the review.
- The two near misses that pass are rounded corners drawn square (`s201-000055`, 0.9968) or chamfered
  (`s203-000444`, 0.9911). A 2 to 4 mm corner is too small a share of the volume for the overlap to see, and no
  measurer reads corner style yet.
- The review had no right answer whose unstated sizes differ from the reference's (the untrained model never got that
  far), so it says nothing about how strict 0.99 is there. The guess ceiling below measures exactly that.

Checked again on built variants of known label, all 300 dev create references scored as answers through
`score_answer` (28 Nov, after the fixes):

| Variant | Should be | Before the fixes | After |
|---|---|---|---|
| Turned 90 degrees on the bed (code wrapped in a module) | right | 0 of 300 fail | 0 of 300 fail the shape (all overlap 1); 279 fail the stated sizes read from code, since the wrapping hides the named sizes |
| Moved by (13.37, -7.1, 0) (wrapped the same way) | right | 1 of 300 fails (a comb at 0.9887: a face on a row of voxel centres) | 0 of 300 fail the shape; 279 fail the sizes read from code, as above |
| `$fn = 32` | right | 9 of 286 fail (cups and grommets with 1.6 to 2 mm walls, down to 0.932) | 0 of 286 fail |
| `$fn` left out | right | 42 of 286 fail, 34 on the shape alone (down to 0.870) | 0 of 286 fail the shape; 8 coasters fail an overall size, since their coarse polygon really is more than 0.5 mm smaller |
| One stated size in mm at 0.8 of its value | wrong | 247 of 630 pass | 0 of 630 pass (the 247 that the shape alone lets through fail the sizes read from code) |
| One stated count plus 1 | wrong | 0 of 130 pass | 0 of 130 pass |
| The reference moved by numpy, against itself (400 dev parts) | right | 3 of 400 under 0.99 | 0 of 400 |

The wrapped variants say nothing new about the sizes read from code: those parts break the site's rule that every size
sits at the top of the file. The size variants keep the changed size named, which is the case the measurer reads; a
wrong size written as a plain number would still pass it.

### The guess ceiling

Some sizes are never stated (a tray's floor, a bracket's gussets), so even a perfect model has to guess them, and a
part with other unstated sizes overlaps the reference less. For each create prompt,
[ceiling.py](bench/gkod_bench/ceiling.py) compiles the reference again with every unstated named size set to its
train median and compares it with the reference by the same overlap. The ceiling is the share that still reaches 0.99.
Summaries give it next to right part for every group of create prompts, with right part on the same prompts. It is not
a hard limit: a model that guesses better than the median can beat it.

- **The guess.** Only `train/create.jsonl` is read (hash checked). The median of the same name over train parts of
  the same family; for a family train does not have (tier 3), over every train part; then the name's last two words
  (`arm1_hole_d` as `hole_d`). The lower middle value is used for an even count, so every guess is a value the
  generator used. A stated `compartment_count` states `divider_count` (one fewer). A name with no train guess at all
  (`arm_width`, `slot_depth`) keeps the reference value, so tier 3's ceiling leans high; summaries count those prompts
  (`kept_a_true_value`).
- **No clamping.** Guesses are not pulled into the reference's slider range: the generator builds each range up to
  30% either way of the true value, so clamping would leak it.
- **Saved** in `results/ceiling/<split>.json` with the sha256 of the split's create file and the train file, and
  worked out again when they change. It uses the create rows the split guard already let through, never more.

On dev (300 create prompts, worked out 28 Nov, and again after the voxel grid change the same evening, with the same
counts):

| Guess reaches | t1 | t2 | t3 | All |
|---|---|---|---|---|
| 0.99 (the ceiling) | 27 | 4 | 62 | 93 (31%) |
| 0.9 | 62 | 47 | 95 | 204 (68%) |

- Tier 2 adds features whose sizes requests seldom state (tray tabs, plate lips, gussets, floor thickness), so a
  median guess almost never reaches 0.99 there. Right part on tier 2 says little until a model guesses those sizes
  better than the median.
- 26 tier 3 prompts kept a true value (`slot_depth` 17, `arm_width` 9). 32 prompts state every named size, so their
  guess is the reference itself.
- An earlier planning count was 211 of 300 at 0.9 (tiers 65, 51 and 95). Clamping each guess into the reference's
  slider range gives exactly 65 and 51 for tiers 1 and 2 here too (212 in all), so the gap is the clamp, which leaks
  the true value. Tier 3 differs by one prompt, not traced.

### Why answers miss (`gkod_bench failures`)

```sh
ml/.venv/bin/python -m gkod_bench failures ROW [--split dev]
```

[gkod_bench/failures.py](bench/gkod_bench/failures.py) counts, from the saved records (nothing is scored again), why
each answer missed the right part: under the first check it missed (so the buckets add up to the misses), the answers
that missed only one check, compile errors by kind (the message with line numbers, names and numbers taken out), the
failed print checks, the failed stated facts by name, the overlap of the compiled misses, and right parts by family.
For creates that missed only on shape (they compiled and passed the print checks, every stated size, the pieces and
the holes) it reads the guess ceiling: if the reference made again with every unstated size at its train median also
misses, the request does not pin the shape down. It writes `results/failures/<row>/<split>.json`. Reading dev failures
is allowed by [PICK_RULE.md](PICK_RULE.md); fixes made from them are general. The test split stays closed without
`--final`.

Run 1's picked checkpoint against the untrained model, on all 400 dev prompts (29 Nov):

| | Untrained, no examples | Run 1, step 699 |
|---|---|---|
| Right | 41 (all edits) | 98 |
| Did not compile | 165 (syntax errors 64, no code 41, no solid 26) | 26 (unknown variable 13, 2D and 3D mixed 7) |
| Print check failures (a part can fail more than one) | 97 (overhang 70) | 48 (overhang 32, not closed 13) |
| New sizes (t1): missed only on shape | 1 of 100 | 75 of 100; for 68 the median guess misses too |
| New feature pairs (t2): missed only on shape | 2 | 68; for 65 the median guess misses too |
| New families (t3): first miss | compiles 53, checks 21, facts 23, shape 3 | compiles 17, checks 26, facts 45, shape 12 |
| Most failed stated facts | width 64, height 50, hole count 50 | thickness 46, hole count (total) 32, length 21 |

What it says: training fixed the code itself (compile failures fell from 165 to 26). On the families it was trained
on, almost every remaining miss is a part with the right sizes where the request leaves other sizes unsaid, and a
median guess would miss those too, so the strict score sits near the guess ceiling (t1 24 right, ceiling 27). The
real gaps are new families (none right; stated thicknesses and hole counts wrong) and overhangs.

### Examples found by search (`--rag K`, built 29 Nov)

```sh
ml/.venv/bin/python -m gkod_bench run --engine local --shots 3 --rag 3      # needs the GKod API with the train split embedded
```

A RAG row gives each create prompt the K train parts whose requests are closest in meaning, found by the GKod API's
`/search` (BAAI/bge-small-en-v1.5 embeddings in pgvector, train split only; see api/README.md), as its examples, in
place of the 3 fixed create examples ([gkod_bench/rag.py](bench/gkod_bench/rag.py)). Edits keep the 3 fixed edit
examples, so against the 3-shot row the only change is which create examples come first. Each record keeps what was
found (the part as `run#index`, its family, the similarity); the row keeps K, the API, the embedding model and the runs
searched. A hit that is not a train part with code stops the row. Retrieval on dev: for every t1 and t2 prompt the
three parts come from its own family; for t3 (families no train part has) they come from the nearest known families.
The row itself has not run yet: it needs the GPU (about 2 hours for the untrained model on full dev).

### The real-world test set (`gkod_bench realset`, made once on 29 Nov)

```sh
ml/.venv/bin/python -m gkod_bench realset --dry-run   # read and filter, print counts, write nothing
ml/.venv/bin/python -m gkod_bench realset             # compile, check, write data/sets/real-1 (refuses if it exists)
```

200 Thingiverse Customizer parts made by people, from the
[redcathode/thingiverse-openscad](https://huggingface.co/datasets/redcathode/thingiverse-openscad) dataset at revision
`2b4206a`, so GKod has a score on real parts next to the program-made test set. The rules are the owner's (28 Nov) and
the source check is in `research/gkod-real-data-sources.md`; the code is
[gkod_bench/realset.py](bench/gkod_bench/realset.py).

- **The Gemini-written column is never downloaded.** The parquet file is read with HTTP range requests: first exactly
  its footer, then only the byte ranges of the 7 allowed columns (id, title, description, licence, creator, upload
  date, code). Every range is checked against the `fakeprompt` chunks before it is fetched. Fetched: 18.1 MB of the
  26.5 MB file, 0 bytes of the 8.1 MB `fakeprompt` column. The footer itself holds a short min/max sample of each
  column; it is parsed in memory and never looked at or kept. A test writes a parquet file with a marker in the banned
  column and checks the marker is in none of the fetched bytes.
- **Rules, in order** (rows dropped, of 7,378): licence not CC BY, CC0 or BSD 4,023; more than one file 177; no
  Customizer line (`name = number; // [`) 1,567; `include`/`use` 173; uploaded on or after 30 Nov 2022 132; same code
  as an earlier upload 3. Pool: 1,303. The `scad` column holds each file under a `name.scad:` line inside a markdown
  fence; both are taken off.
- **Split by creator.** Creators in sha256 order of a fixed salt and their name; of each, the first 4 things in id
  order are compiled and at most 2 stay. All 384 creators looked at are listed in `creators.txt`, so none of their
  things can go into training later.
- **Only printable references.** Each reference is compiled by the site's compiler and must pass all four print checks
  at its default sizes: 200 of 541 did. The other 341: an overhang only 69, other print checks 61, `text()` (no font
  in the site's compiler) 86, `minkowski()` (not allowed on the site) 49, other compile errors 76.
- **Requests by rules, never by a model:** `Make a part: <title>. <first paragraph of the description>`, with HTML,
  markdown and links taken out and paragraphs about print settings, thanks, updates or remixes skipped, cut at a
  sentence end to at most 300 characters. 198 of 200 have a paragraph; median 186 characters.
- **What is in it:** 172 creators, uploads 2011-2022, CC BY 185, CC0 10, BSD 5; the references have 1 to 32 named
  sizes (median 7) and 12 to 1,016 lines (median 100).
- **Locked:** `datagen/real-1.sha256` (in git) holds the sha256 of `test.jsonl`, `creators.txt` and
  `attribution.csv`; the files are read-only and git-ignored. `attribution.csv` has the Thingiverse id, title,
  creator, licence and URL of every part; it goes with any result made on the set.
- **Clean room:** the builder prints counts only. Nobody who writes generator templates or few-shot examples reads the
  rows. No model has seen them; the set is scored only in the final run, closed like the test split.
- **Scoring:** `gkod_bench run --split real --final` (every other command refuses `--split real` without `--final`).
  The rows are create prompts of tier `real` with no stated facts and no guess ceiling. The headline for this set is
  printable part (compiles, the print checks, a named size), plus a picture judge if one is added; right part needs
  an overlap of 0.99 with a reference the request does not pin down, so it is reported only.

### The baseline rows, scored again (28 Nov)

Both untrained rows were scored again from their saved answers with `rescore` (no model run), first when right part
was added (every earlier measurement came back the same), then again in the evening with the stated sizes read from
code, the overlap at `$fn = 48` and the voxel grid offset in z (`e67b943`). No right-part verdict changed; only two
overlaps moved by more than 0.005, both on wrong answers.

| Row (dev, 400 prompts) | Right part | Creates right (300) | Edits right (100) | Stated sizes match | Stated sizes read from code |
|---|---|---|---|---|---|
| `local-qwen2.5-coder-1.5b-instruct-0shot` | 10.2% [7.6, 13.6] | 0 | 41 | 6.9% of 333 (7.8% before the sizes read from code) | 270 of 630 |
| `local-qwen2.5-coder-1.5b-instruct-3shot` | 12.5% [9.6, 16.1] | 4 (2 are corner near misses) | 46 | 21.4% of 332 (22.6% before) | 433 of 630 |

The guess ceiling for both is 93 of 300 creates. The 3 three-shot edits with a right size block but not the right part
(`e204-000006`, `-062`, `-102`) are the three the picture review found wrong despite their size block.

### Files

| File | Holds |
|---|---|
| `results/raw/<row>/<split>/<id>.json` | One prompt: tier, family, the prompt (system sha256, the user words, the few-shot ids), the answer text, the code read from it, the engine's notes, the scores, the times and the harness commit. Written whole or not at all. |
| `results/<row>/<split>/run.json` | The row: engine settings, few-shot record, system prompt sha256, data files and their sha256, scoring settings, the harness commit at the start. |
| `results/<row>/<split>/summary.json` | Rates with 95% Wilson intervals overall, per tier (`t1`, `t2`, `t3`, `edit`) and per tier 3 family: right part (with the threshold and how many answers missed each check), the guess ceiling for create prompts (with right part on the same prompts), compiles, print checks, stated sizes match (and the strict-axes column), measured facts (by measurer), shape overlap (best turn and as drawn, each a mean with a Student t 95% interval, and median), slider ends, edit size blocks, why answers had no code, which checks failed, time per prompt, tokens or cost. It says how many prompts are done, missing or without an answer, and is marked incomplete until every prompt is scored. |
| `results/ceiling/<split>.json` | The split's guess ceiling: for each create prompt, the sizes guessed (reference value, guess, where the guess came from), those kept, and the overlap; the sha256 of the files it came from. |
| `results/curve/<run>/<subset>.json` and `.png` | A training run's learning curve on a dev subset (see "Learning curve"); `-b<N>` in the name when answered in batches. |
| `results/compare/<a>__vs__<b>/<split>.json` | Two rows on the prompts both answered: each rate (right part first), the difference A - B with Newcombe's interval for paired rates and the exact McNemar test, and for overlap the mean paired difference with a Student t interval and the sign test; overall and per tier. |

### Checked so far

- All 400 dev reference parts, compiled again through `gkod batch`, give the STL sha256 the set recorded.
- Each reference's own code scored as the answer (30 create rows and 10 edits from dev): all compile, pass the checks,
  match their stated sizes, overlap 1.0, every slider end compiles and every edit size block is right; on 28 Nov the
  same 40 were scored again and all are the right part. Scoring takes about 0.7 s a prompt with the slider ends.
- What can be measured on dev: for create, 1,501 measured facts for the 1,833 stated, at least one in every prompt.
  On the mesh, 699 overall sizes and 172 hole counts by genus: 129 of those are stated counts, and 43 are
  `holes_total` facts, each standing for two stated counts whose sum is all one genus can measure (33 corner plates, 7
  tool holders, 2 brackets and 1 plate); together they cover 189 of the 191 `hole_count` facts. From the code, 630
  stated sizes read from the named sizes (every other stated size in mm; each is a named size of its reference). Left
  unmeasured: the 135 flags, the 178 counts that are not hole counts, and the hole counts that only a total measures.
  For edits, 38 of 129, and only 27 of the 100 edit prompts state anything measurable, so for edits the size block is
  the score that matters.
- Real calls, to prove the adapters (smoke checks in a throwaway folder, not scored rows): the local model on 8 dev
  prompts, zero-shot (5 compiled; 3 ran to the 1,024-token limit); Gemini 3 calls with gemini-3.1-flash-lite on one
  create prompt, zero-shot and with 3 examples (both compiled, passed the checks and matched the stated sizes; the first
  3-example try was refused because this API version takes earlier turns as steps, now fixed); Claude Code 2 sessions
  (one only read the session's tool list; on one dev prompt the session had exactly the three GKod tools, compiled,
  drew and checked the part in 4 turns and 38 s, and its answer compiled, passed the checks and matched the stated
  sizes, with an overlap of 0.87).

What these numbers do not show: on the mesh, the facts measured are only overall sizes and hole counts. The overlap
does not see a change smaller than about a voxel or a small share of the volume: before the stated sizes were read
from code, 247 of 630 stated sizes changed to 0.8 of their value (one at a time, on the dev references) still passed
as the right part, among them 62 of 68 hole diameters, every base slot width, 23 of 54 lip heights and 3 of 8 floors.
Reading the stated sizes from the code catches those when the answer names them, but not a size it hard-codes, an
unstated size (a floor or a gusset the request never gives), a missing countersink, or a corner radius or small
chamfer (under about 1% of the volume); and on a symmetric part a feature moved to the matching other side can still
overlap 1. Right part also fails a right answer whose unstated sizes are guessed differently from the reference, so
read it next to the guess ceiling. Overall sizes and the overlap are checked whichever way the answer lies, so they
say nothing about whether it lies the way that prints best; the print checks cover that, and the strict columns show
how often an answer also lies as the reference is drawn. Every prompt, test included, comes from our own generator.

`pytest ml/bench` covers the scorer on hand-made meshes (blocks of unit cubes with 0 to 4 through holes, two pieces, a
hidden hollow, open and flipped faces, holes added up over pieces) and on hand-written code through the real compiler
(full marks for the reference, a wrong size and a missing hole, missing holes behind a hidden hollow, the right part
stood up (its stated sizes match, it overlaps 1 and is the right part, and it fails only the strict columns), no code,
broken code, a slider end that breaks the part, an edit, a timeout tried again, a stated hole size drawn wrong and the
same hole given by its radius, a thin-walled cup with a coarser `$fn` or none, and a six-sided cup), the stated sizes
read from named sizes (by name, by value, a radius for a diameter, no named sizes), a flat face on a row of voxel
centres, each right-part check on its own (print checks, a failed fact, the overlap just under and at 0.99, an extra
piece or a hidden hollow, the hole count, an open answer, the edit size block, no part, nothing measured), the
threshold against the picture review's verdicts, records written before the rename (they summarize and rescore), the
guess ceiling (the guess rule, the lower middle median, a changed train file refused, saved once and read back, a
wrong guess lowering the overlap, no file under `test/` opened), the extractor cases, the intervals and paired tests,
the data loader and its hash and split checks, the few-shot rule, a whole row on a small hand-made set, resuming after
a stop or after errors, a resumed row with other settings, other scoring settings or a remade set, prompts turned down
or timed out scored as no code, few-shot turns, the comparison, the printed headline, the closed test split in every
command, and the Gemini and Claude Code adapters against recorded replies (no real calls), and the learning curve with
a scripted engine and fake checkpoints: the subset rule (quotas and shares), the dev-curve file against its rule, a
row on a subset, every checkpoint scored on the same prompts as a plain row, the losses per point, both stopping rules
and the full-dev candidates on made-up numbers, a curve still rising at the end against one that flattens, the trend
test, stages, a stop inside a checkpoint resumed, a run still training refused, a checkpoint that changed refused,
step 0 borrowed from the baseline row only with the same settings, batched rows kept apart, `same-answers`, the
batched engine's queue, and its batched answers against one-at-a-time answers on a tiny random model on the CPU; and
picture rows with a scripted engine (the reference drawn plain in two views, the same bytes twice, a part that is not
the set's label refused, the site's picture words and the pictures sent with each create and none with an edit, the
settings kept in the row and the pictures in each record, other settings, few-shot and text-only engines refused), the
Gemini image parts (after the words, in order, a changed picture refused), the temperature and seed, and the
picture-test subset against its rule and against dev-curve. With
`GKOD_BENCH_LOCAL=1` it also loads the local model and checks that greedy answers repeat exactly.
