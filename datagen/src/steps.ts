// gkod-datagen steps: the early steps of a step-by-step create, written as an overlay (id, the flat sketch's code, and for
// the `body` plan the main body's code) that the training row builder reads beside the frozen rows. The frozen files are
// never changed. Run 5a uses the `sketch` plan and run 5b the `body` plan.
//
// Every sketch is compiled and must be one closed shape lying flat, exactly 1 mm high. Every body is compiled and must pass
// the print checks, like a part. Every size either one names must be the very line the part's own code has, and an outline
// the body is made from, and every module of the body, must be that code's own. A part with no features is its body (and so
// is one whose only feature is drawn in the body's outline: a channel's lips, a knob's flat). A row that fails any of these
// stops the run.
import { createHash } from 'node:crypto';
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join, relative, sep } from 'node:path';
import { checkStl } from '@gkod/checks';
import { compileScad } from '../../tools/src/compile.ts';
import { PRINTERS } from '../../tools/src/printers.ts';
import { REPO, type Source, sourceOf } from './git.ts';
import { parsePlanOptions, UsageError } from './plans.ts';
import { OVERHANG_DEG, PRINTER } from './run.ts';
import { bodyCode, SKETCH_HEIGHT, sketchCode } from './sketch.ts';
import { pool } from './splits/make.ts';
import { STEP_PLANS, type StepPlan } from './stepwords.ts';
import type { Tree } from './tree.ts';

export const STEPS_VERSION: Record<StepPlan, string> = { sketch: 'sketch-1', body: 'body-1' };

export const USAGE = `Usage: gkod-datagen steps --in <create.jsonl> --out data/steps/<name>/rows.jsonl [--plan sketch|body] [--workers 8]

Writes the flat sketch of every train part of the file: the outline its main body is made from, with the named sizes
that outline uses, extruded ${SKETCH_HEIGHT} mm. With --plan body it also writes the main body's own code, without the part's
features. Each one is compiled and checked, and its size lines must be the part's own. Writes manifest.json and
sets.sha256 next to the overlay. Train rows only; a path under a test split is refused.`;

type InRow = { id: string; split: string; tree: Tree; tree_sha256: string; code: string };

export type StepRow = {
  id: string;
  split: string;
  steps: string;
  tree_sha256: string;
  sketch: string;
  stl_sha256: string;
  size: number[];
  body?: string;
  body_stl_sha256?: string;
  body_size?: number[];
  generator: Source;
};

const sha256 = (data: string | Uint8Array) => createHash('sha256').update(data).digest('hex');
const SIZE_LINE = /^[A-Za-z_]\w* = -?[\d.]+; \/\/ \[/;

function titleOf(row: InRow): string {
  const title = /^\/\/ (.+)\n/.exec(row.code)?.[1];
  if (!title) throw new Error(`The code of ${row.id} does not start with a title line.`);
  return title;
}

/** Throws unless every size line of the code (with its caption) is the part's own, and there is at least one. */
function proveSizes(row: InRow, code: string, what: string): void {
  const lines = code.split('\n');
  let sizes = 0;
  lines.forEach((line, i) => {
    if (!SIZE_LINE.test(line)) return;
    sizes++;
    if (!row.code.includes(`\n${lines[i - 1]}\n${line}\n`)) throw new Error(`The ${what} of ${row.id} has a size the part does not have: ${line}`);
  });
  if (!sizes) throw new Error(`The ${what} of ${row.id} has no named size.`);
}

/** The sketch for one part, with every size line (and its caption) proved to be the part's own. */
export function sketched(row: InRow): string {
  const sketch = sketchCode(row.tree, titleOf(row));
  if ('reason' in sketch) throw new Error(`${row.id} has no sketch: ${sketch.reason}`);
  proveSizes(row, sketch.code, 'sketch');
  const module = /\nmodule (?:outline|profile)\(\) \{\n[\s\S]*?\n\}\n/.exec(sketch.code)?.[0];
  if (!module) throw new Error(`The sketch of ${row.id} has no outline.`);
  if (/\nmodule (outline|profile)\(/.test(row.code) && !row.code.includes(module)) throw new Error(`The outline of ${row.id}'s sketch is not the part's own.`);
  return sketch.code;
}

/** The main body of one part, with every size line and every module proved to be the part's own. */
export function bodied(row: InRow): string {
  const title = titleOf(row);
  const body = bodyCode(row.tree, title);
  if ('reason' in body) throw new Error(`${row.id} has no body: ${body.reason}`);
  proveSizes(row, body.code, 'body');
  for (const module of body.code.match(/\nmodule \w+\(\) \{\n[\s\S]*?\n\}\n/g) ?? []) {
    if (!row.code.includes(module)) throw new Error(`The body of ${row.id} has a module the part does not have.`);
  }
  if (!row.tree.features.length && body.code.replace(`// ${title}: main body\n`, `// ${title}\n`) !== row.code) throw new Error(`${row.id} has no features, but its body is not the part.`);
  return body.code;
}

/** Compiles a sketch: one closed shape, flat on the bed, as high as a sketch is. Gives its STL's sha256 and size. */
export async function proveFlat(id: string, code: string): Promise<{ stl: string; size: number[] }> {
  const { stl, size, failed } = await compiled(id, code, 'sketch');
  // a part that prints standing up can have an outline longer than the bed is wide; the sketch itself is never printed
  if (failed.some((check) => check !== 'fits-bed')) throw new Error(`The sketch of ${id} fails ${failed.join(', ')}.`);
  if (Math.abs(size[2]! - SKETCH_HEIGHT) > 1e-3) throw new Error(`The sketch of ${id} is ${size[2]} mm high, not ${SKETCH_HEIGHT}.`);
  return { stl, size };
}

/** Compiles a main body, which must pass every print check. Gives its STL's sha256 and size. */
export async function proveBody(id: string, code: string): Promise<{ stl: string; size: number[] }> {
  const { stl, size, failed } = await compiled(id, code, 'body');
  if (failed.length) throw new Error(`The body of ${id} fails ${failed.join(', ')}.`);
  return { stl, size };
}

async function compiled(id: string, code: string, what: string): Promise<{ stl: string; size: number[]; failed: string[] }> {
  const result = await compileScad(code);
  if (!result.ok || !result.stl) throw new Error(`The ${what} of ${id} did not compile: ${result.error}`);
  const report = checkStl(result.stl, { bed: PRINTERS[PRINTER]!.bed, overhangDeg: OVERHANG_DEG });
  return { stl: sha256(result.stl), size: report.stats.size.map((v) => Number(v.toFixed(4))), failed: report.results.filter((r) => !r.ok).map((r) => r.id) };
}

/** Takes `--plan <plan>` out of the options; the rest are the ones every overlay command has. */
export function takePlan(argv: string[]): { plan: StepPlan; rest: string[] } {
  const at = argv.indexOf('--plan');
  if (at < 0) return { plan: 'sketch', rest: argv };
  const plan = argv[at + 1];
  if (!(STEP_PLANS as readonly unknown[]).includes(plan)) throw new UsageError(`--plan takes one of ${STEP_PLANS.join(', ')}.`);
  return { plan: plan as StepPlan, rest: [...argv.slice(0, at), ...argv.slice(at + 2)] };
}

export async function main(argv: string[]): Promise<number> {
  if (argv.includes('--help') || argv.includes('-h')) {
    console.log(USAGE);
    return 0;
  }
  let opts: ReturnType<typeof parsePlanOptions>;
  let plan: StepPlan;
  try {
    const taken = takePlan(argv);
    plan = taken.plan;
    opts = parsePlanOptions(taken.rest);
  } catch (error) {
    if (!(error instanceof UsageError)) throw error;
    console.error(`${error.message}\n\n${USAGE}`);
    return 2;
  }
  if (existsSync(opts.out)) {
    console.error(`${relative(REPO, opts.out)} already exists. Pick a new --out file.`);
    return 2;
  }
  const generator = sourceOf();
  if (generator.dirty || generator.commit === 'unknown') {
    console.error('The repo has uncommitted changes. Steps for training are made only from a clean commit, so they can be made again.');
    return 2;
  }
  const text = readFileSync(opts.input, 'utf8');
  const rows = text.split('\n').filter((line) => line.trim()).map((line) => JSON.parse(line) as InRow);
  for (const row of rows) if (row.split !== 'train') throw new Error(`${row.id} is a ${row.split} row; steps are made for train rows only.`);
  const started = performance.now();
  const out = await pool(
    rows,
    opts.workers,
    async (row): Promise<StepRow> => {
      const sketch = sketched(row);
      const { stl, size } = await proveFlat(row.id, sketch);
      const out: StepRow = { id: row.id, split: row.split, steps: STEPS_VERSION[plan], tree_sha256: row.tree_sha256, sketch, stl_sha256: stl, size, generator };
      if (plan === 'body') {
        const body = bodied(row);
        const proof = await proveBody(row.id, body);
        Object.assign(out, { body, body_stl_sha256: proof.stl, body_size: proof.size });
      }
      return out;
    },
    (n) => n % 1000 === 0 && console.error(`sketched and compiled ${n} / ${rows.length}`),
  );
  const body = out.map((o) => `${JSON.stringify(o)}\n`).join('');
  mkdirSync(dirname(opts.out), { recursive: true });
  writeFileSync(opts.out, body);
  const manifest = {
    steps: STEPS_VERSION[plan],
    generator,
    input: { file: relative(REPO, opts.input), rows: rows.length, sha256: sha256(text) },
    rule: `Every sketch compiles to closed flat geometry ${SKETCH_HEIGHT} mm high; every size in it is a line of the part's own code, and an outline the body is made from is that code's own module.${
      plan === 'body' ? ' Every body compiles and passes the print checks, and every size and module in it is that code\'s own.' : ''
    }`,
    file: { name: opts.out.split(sep).pop(), rows: out.length, sha256: sha256(body) },
  };
  const manifestText = `${JSON.stringify(manifest, null, 2)}\n`;
  writeFileSync(join(dirname(opts.out), 'manifest.json'), manifestText);
  writeFileSync(join(dirname(opts.out), 'sets.sha256'), `${sha256(manifestText)}  manifest.json\n${sha256(body)}  ${manifest.file.name}\n`);
  const seconds = ((performance.now() - started) / 1000).toFixed(1);
  console.log(`${out.length} ${plan === 'body' ? 'sketches and main bodies' : 'sketches'}, each compiled and checked (${seconds} s) -> ${relative(REPO, opts.out)}\n${manifest.file.sha256}  ${manifest.file.name}`);
  return 0;
}
