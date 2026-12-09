---
license: apache-2.0
base_model: Qwen/Qwen2.5-Coder-1.5B-Instruct
library_name: onnxruntime-genai
pipeline_tag: text-generation
language:
- en
tags:
- openscad
- 3d-printing
- cad
- onnx
- webgpu
- code-generation
---

# GKod in the browser: OpenSCAD parts from plain requests (ONNX, 8-bit, WebGPU)

The browser copy of GKod's fine-tuned model. It turns a plain request, such as "Wall hook, 40 mm tall, with two 4 mm
screw holes", into **OpenSCAD code with named sizes** for a 3D-printable part, and makes typed changes to a part
("make it 10 mm wider"). [GKod](https://github.com/shriyamgera/gkod) downloads it once into the visitor's browser and
runs it on the graphics chip through WebGPU: no key, no server, and nothing a visitor types leaves the computer.

It is **run 1, step 699** (Qwen2.5-Coder-1.5B-Instruct with GKod's LoRA adapter merged in), exported to one ONNX graph
by onnxruntime-genai's model builder for WebGPU, with weights in 8 bits (MatMulNBits, blocks of 32) and activations in
16 bits. It is about 1.9 GB.

## Why the 8-bit copy

Three copies were tried on the same 50 practice requests, answered greedily in headless Chrome on WebGPU through the
site's own code, and scored by code: the answer must compile, pass four print checks (closed, fits the bed, sits flat,
no sagging overhang), match every size the request states, and overlap the reference part by at least 99% to count as
exactly right. The rule for picking was written before the deciding runs
([PICK_RULE.md](https://github.com/shriyamgera/gkod/blob/main/ml/PICK_RULE.md)): the smallest copy whose compile and
stated-size rates are at most 2 requests below the tested model's, with no fewer exact parts than 6.

| 50 practice requests, greedy | Download | Exactly right | Compiles | Print checks | Stated sizes | Same text as the tested model |
|---|---|---|---|---|---|---|
| The tested model (MLX, bf16 + adapter) | | 9 | 50 | 50 | 49 | |
| 4-bit, WebGPU | 850 MB | 13 | 44 | 42 | 40 | 5 |
| 4-bit k-quant, sensitive layers 8-bit, WebGPU | 1.1 GB | 11 | 49 | 47 | 44 | 8 |
| **8-bit, WebGPU (this copy)** | **1.9 GB** | **9** | **50** | **50** | **49** | **23** |

The 8-bit copy makes the same 9 exact parts as the tested model, every answer compiles and passes the print checks,
and 23 of 50 answers are word for word the same. The 4-bit copies break other answers (an unknown variable, a size
that no longer matches); their extra exact parts are no real margin on 50 requests (McNemar p = 0.125).

**The full results of the model are on the adapter's card**, measured on the tested MLX model: on 400 test requests,
run once, 27.3% exactly right and 86.8% ready to print (the untrained base model: 13.0% and 31.8%). This copy was
checked against that model on practice requests only; it was not run on the test set.

## Use

In GKod, pick "GKod model in your browser" in the engine menu (a browser with WebGPU is needed). The site's worker
downloads the files below once into the browser's Cache Storage. `SHA256SUMS` lists their hashes for anyone who
wants to check a download.

With onnxruntime-genai in Python (CPU; the answers differ slightly from WebGPU, because the two do their sums in a
different order):

```python
import onnxruntime_genai as og

model = og.Model(og.Config("<this repo, downloaded>"))
tokenizer = og.Tokenizer(model)
system = open("<this repo, downloaded>/system-prompt.txt").read()
prompt = (f"<|im_start|>system\n{system}<|im_end|>\n"
          "<|im_start|>user\nMake this part: Wall hook, 40 mm tall, with two 4 mm screw holes<|im_end|>\n"
          "<|im_start|>assistant\n")
ids = tokenizer.encode(prompt)
params = og.GeneratorParams(model)
params.set_search_options(do_sample=False, max_length=len(ids) + 1024)
gen = og.Generator(model, params)
gen.append_tokens(ids)
out = []
while not gen.is_done():
    gen.generate_next_token()
    out.append(int(gen.get_next_tokens()[0]))
print(tokenizer.decode(out))
```

It was trained with the site's own system prompt (`system-prompt.txt` here, from
[app/src/engine/prompts.ts](https://github.com/shriyamgera/gkod/blob/main/app/src/engine/prompts.ts)) and the request
wording "Make this part: ...". Answers are a single ` ```openscad ` block; every top-level size has a slider range, such
as `width = 80; // [50:1:160]`.

## Files

`model.onnx` and `model.onnx.data` (the graph and its weights), `genai_config.json`, `tokenizer.json`,
`tokenizer_config.json`, `chat_template.jinja`, `system-prompt.txt`, and `SHA256SUMS` for all of them. Made with onnxruntime-genai 0.20.0
(`ml/scripts/export-onnx.sh int8` in the GKod repo); run in the site with ONNX Runtime Web 1.31.1.

## Speed

26 tokens a second in headless Chrome on a MacBook with an M4 and 16 GB (other jobs were running), so a median part
takes about 14 seconds. The first visit downloads 1.9 GB; later visits load from the cache in a few seconds.

## Training

5,592 rows (new parts and edits) from GKod's seeded generator, which builds every part from a feature tree, compiles it
and runs the print checks. **No row was written by a language model**, and none by Claude, GPT or Gemini. LoRA, rank
16, one pass of 699 updates of 8 rows on a MacBook (M4, 16 GB) with MLX LM. Details on the adapter's card and in
[ml/README.md](https://github.com/shriyamgera/gkod/blob/main/ml/README.md).

## Limits

- **Only the part families it trained on** (15: hooks, brackets, cups, trays, plates, clips and others). A part from
  a family it never saw will usually be a near miss.
- **Sizes a request leaves out are guessed**, as the usual value for that family.
- English requests in the generator's wording and everyday rewordings of them. Photos and sketches are outside its
  training.
- **A part can print and still be wrong.** Look at the part before printing it.
- No moving parts (hinges, threads).

## Licence

Apache-2.0, the licence of the base model. GKod's site code is GPL-3.0-or-later, because it ships a compiled copy of
OpenSCAD.
