// Builds app/src/compare/saved-answers.json, the saved comparisons the before and after screen shows where the two
// models cannot run (no WebGPU, or a build without their addresses). Both answers of each request were written in
// Google Chrome on WebGPU by the same 8-bit browser copies the screen downloads (e2e/onnx/answer.mjs), from the
// practice split only: the untrained one in results/onnx/answers-webgpu-base-int8.jsonl, ours in
// results/onnx/answers-webgpu-int8.jsonl. The raw answers are kept, so the page reads the code out of them, compiles
// it and runs the print checks itself, as it does for a live answer.
//
//   node scripts/compare-saved.mjs
import { readFileSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';

const ROOT = resolve(import.meta.dirname, '..');
const RESULTS = resolve(ROOT, 'results/onnx');
const OUT = resolve(ROOT, 'app/src/compare/saved-answers.json');

// Six of the first 20 practice requests, picked for variety: three the untrained model's code did not compile for,
// two where it compiled but failed print checks, and one where it passed them all.
const PICKED = ['s106-002015', 's106-000057', 's106-001914', 's106-001922', 's106-002058', 's106-002480'];

const rows = (name) =>
  readFileSync(resolve(RESULTS, name), 'utf8')
    .split('\n')
    .filter(Boolean)
    .map((line) => JSON.parse(line));

const prompts = rows('practice-50.jsonl');
const [baseHead, ...base] = rows('answers-webgpu-base-int8.jsonl');
const [trainedHead, ...trained] = rows('answers-webgpu-int8.jsonl');
const PREFIX = 'Make this part: ';

const saved = PICKED.map((id) => {
  const p = prompts.find((row) => row.id === id);
  if (!p) throw new Error(`${id} is not in the practice prompts`);
  const user = p.chat[1].content;
  if (!user.startsWith(PREFIX)) throw new Error(`${id} is not a create request`);
  const side = (answers) => {
    const a = answers.find((row) => row.key === p.key);
    if (!a) throw new Error(`${id} has no answer`);
    return { text: a.text, tokens: a.meta.tokens, finish: a.meta.finish };
  };
  return { id, split: 'practice', request: user.slice(PREFIX.length), base: side(base), trained: side(trained) };
});

const source = (head) => ({ model: head.header.model, weights_sha256: head.header.model_sha256, runtime: head.header.runtime });
writeFileSync(
  OUT,
  `${JSON.stringify({ base: source(baseHead), trained: source(trainedHead), decoding: baseHead.header.decoding, saved }, null, 1)}\n`,
);
console.log(`wrote ${saved.length} saved comparisons to ${OUT}`);
