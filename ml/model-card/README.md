---
license: apache-2.0
base_model: Qwen/Qwen2.5-Coder-1.5B-Instruct
library_name: mlx
pipeline_tag: text-generation
language:
- en
tags:
- openscad
- 3d-printing
- cad
- lora
- mlx
- code-generation
---

# GKod: OpenSCAD parts from plain requests (LoRA for Qwen2.5-Coder-1.5B)

A LoRA adapter that turns a plain request, such as "Wall hook, 40 mm tall, with two 4 mm screw holes", into
**OpenSCAD code with named sizes** for a 3D-printable part. It also makes typed changes to a part ("make it 10 mm
wider"). It is the model behind the "GKod model" engine of [GKod](https://github.com/shriyamgera/gkod), a site that
shows the part in 3D, checks that it will print and slices it in the browser.

This is **run 1, step 699**, the model picked by a rule written before any training
([PICK_RULE.md](https://github.com/shriyamgera/gkod/blob/main/ml/PICK_RULE.md)).

## Results

Measured by code, never by eye: the answer must compile, pass four print checks (closed, fits the bed, sits flat, no
sagging overhang), match every size the request states, and overlap the reference part by at least 99% to count as
**exactly right**. A difference counts only if a paired McNemar test gives p < 0.05.

The test set and a real-world set were scored once, on 8 December, after this adapter was picked on the dev set;
nothing was changed after.

| 400 test requests (300 new parts, 100 edits), run once | Exactly right | Ready to print | Compiles |
|---|---|---|---|
| Qwen2.5-Coder-1.5B-Instruct, untrained | 13.0% | 31.8% | 53.2% |
| The untrained model with 3 examples found by search | 22.0% | 80.0% | 84.2% |
| **This adapter** | **27.3%** | **86.8%** | **92.2%** |

| 200 real Thingiverse Customizer parts, run once | Ready to print | Compiles |
|---|---|---|
| Qwen2.5-Coder-1.5B-Instruct, untrained | 17.0% | 30.0% |
| **This adapter** | **64.0%** | **76.0%** |

- On test, the adapter beats the untrained model with search examples by a real margin (35 requests gained, 14 lost,
  p = 0.004). Its exact parts are 42 of 300 new parts and 67 of 100 edits.
- On the real parts none of its answers is exactly the part asked for: the requests state no sizes and describe parts
  outside the training families. Ready to print there means a part that prints came back, not the right one.
- On the 400 dev requests it was picked on: 24.5% exactly right, 82.5% ready to print (untrained 10.2% and 39.8%).
  Every row scored a little higher on test than on dev. On 1,600 further practice requests it gets 392 exactly right
  (24.5%), and 294 of 400 practice edits (73.5%).

## Use

The adapter is for [MLX LM](https://github.com/ml-explore/mlx-lm) on Apple silicon.

```bash
pip install mlx-lm
mlx_lm.generate --model Qwen/Qwen2.5-Coder-1.5B-Instruct --adapter-path <this repo, downloaded> \
  --system-prompt "$(cat system-prompt.txt)" --max-tokens 1024 --temp 0 \
  --prompt "Make this part: Wall hook, 40 mm tall, with two 4 mm screw holes"
```

It was trained with the site's own system prompt (`system-prompt.txt` here, from
[app/src/engine/prompts.ts](https://github.com/shriyamgera/gkod/blob/main/app/src/engine/prompts.ts)) and the request
wording "Make this part: ...". An edit sends the current code and the change in one message. Answers are a single
` ```openscad ` block; every top-level size has a slider range, such as `width = 80; // [50:1:160]`.

## Training

- **Data:** 5,592 rows (new parts and edits) from GKod's seeded generator. It builds every part from a feature tree,
  writes the code from small fixed pieces, compiles it and runs the print checks; the request text is put together by
  the same program from word lists. **No row was written by a language model**, and none by Claude, GPT or Gemini.
  Every row records its generator commit and seed.
- **Method:** LoRA, rank 16, scale 20, dropout 0.05, on the last 16 of 28 blocks; Adam at 2e-5 with 35 warm-up steps
  and a cosine decay; 699 updates of 8 rows (one pass), prompts masked, rows up to 2,048 tokens.
- **Hardware:** a MacBook with an M4 and 16 GB of memory, about 6 hours, 5.6 GB peak memory, with MLX LM.
- The base weights are Qwen's own bf16 release at revision `2e1fd39`, checked by sha256.

## Limits

- **Only the part families it trained on** (15: hooks, brackets, cups, trays, plates, clips and others). For families
  it never saw it makes 0 of 100 exactly right on dev, and 7 of 100 on test, all of them washers (a flat ring, close
  to the spacers it trained on); the other five new families on test gave 0 of 83. A part from a new family will
  usually be a near miss, and on 200 real Thingiverse requests none of its answers is exactly the part asked for.
- **Sizes a request leaves out are guessed**, as the usual value for that family. Most of the gap to 100% is here:
  guessing tops out at about 27% exactly right on simple parts (dev; 29% on test).
- English requests in the generator's wording, and everyday rewordings of them. Free-form descriptions, photos and
  sketches are outside its training (the site uses Gemini for pictures).
- **A part can print and still be wrong.** For the example request above it makes a hook that prints, but its two
  screw holes are placed off the back plate (tried 7 Dec, greedy). Look at the part before printing it.
- No moving parts (hinges, threads).

## Licence

The adapter is released under Apache-2.0, the licence of its base model. GKod's site code is GPL-3.0-or-later, because
it ships a compiled copy of OpenSCAD.
