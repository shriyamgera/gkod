// gkod-datagen plans: Plan-first answers for training (run 4), written as an overlay (id, the code with its plan) that
// the training row builder reads beside the frozen rows. The frozen files are never changed.
//
// Every planned answer is compiled next to the part's own code and must give byte-identical STL and the same named
// sizes; every module the plan names must be defined in the code. A row that fails any of these stops the run.
import { createHash } from 'node:crypto';
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { availableParallelism } from 'node:os';
import { dirname, join, relative, resolve, sep } from 'node:path';
import { compileScad } from '../../tools/src/compile.ts';
import { REPO, type Source, sourceOf } from './git.ts';
import type { Fact } from './phrases.ts';
import { planLines, withPlan } from './plan.ts';
import { pool } from './splits/make.ts';
import type { Tree } from './tree.ts';
import { refuseTest } from './wording.ts';

export const PLAN_VERSION = 'plan-1';

export const USAGE = `Usage: gkod-datagen plans --in <create.jsonl> --out data/plans/<name>/rows.jsonl [--workers 8]

Writes a Plan-first answer for every train part of the file: its code with a short plan in comments under the title
line (the modules it builds, which add and which cut, and the named sizes the request leaves open). Each planned
answer is compiled beside the part's own code and must give the same STL, byte for byte, and the same named sizes.
Writes manifest.json and sets.sha256 next to the overlay. Train rows only; a path under a test split is refused.`;

export class UsageError extends Error {}

type Options = { input: string; out: string; workers: number };

type InRow = { id: string; split: string; family: string; tree: Tree; tree_sha256: string; code: string; facts: Fact[]; labels?: { stl_sha256?: string | null } };

export type PlanRow = { id: string; split: string; plan: string; tree_sha256: string; lines: string[]; code: string; stl_sha256: string; generator: Source };

const sha256 = (data: string | Uint8Array) => createHash('sha256').update(data).digest('hex');

export function parsePlanOptions(argv: string[], cwd = process.cwd()): Options {
  const given = new Map<string, string>();
  for (let i = 0; i < argv.length; i++) {
    const flag = argv[i]!;
    const value = argv[++i];
    if (!['--in', '--out', '--workers'].includes(flag)) throw new UsageError(`Unknown option: ${flag}`);
    if (!value) throw new UsageError(`${flag} needs a value.`);
    given.set(flag, value);
  }
  if (!given.get('--in')) throw new UsageError('--in is needed.');
  if (!given.get('--out')) throw new UsageError('--out is needed.');
  const input = resolve(cwd, given.get('--in')!);
  refuseTest(input);
  const out = resolve(cwd, given.get('--out')!);
  const data = join(REPO, 'data');
  if ((out + sep).startsWith(REPO) && !(out + sep).startsWith(data + sep)) throw new UsageError(`--out must be inside ${data} or outside the repo.`);
  refuseTest(out);
  const workers = Number(given.get('--workers') ?? String(Math.min(8, availableParallelism())));
  if (!Number.isInteger(workers) || workers < 1 || workers > 64) throw new UsageError('--workers takes a whole number from 1 to 64.');
  return { input, out, workers };
}

/** The planned answer for one part, with the reason it cannot be used if a module it names is not in the code. */
export function planned(row: InRow): { lines: string[]; code: string } {
  const lines = planLines(row.tree, row.code, row.facts);
  for (const name of lines[0]!.matchAll(/(\w+)\(\)/g)) {
    if (!row.code.includes(`module ${name[1]}(`)) throw new Error(`The plan for ${row.id} names ${name[1]}(), which its code does not define.`);
  }
  return { lines, code: withPlan(row.code, lines) };
}

/** Compiles both versions: the same STL bytes and the same named sizes, or an error naming the row. */
export async function proveSame(row: InRow, code: string): Promise<string> {
  const [a, b] = [await compileScad(row.code), await compileScad(code)];
  if (!a.ok || !a.stl || !b.ok || !b.stl) throw new Error(`${row.id} did not compile${a.ok ? ' with its plan' : ''}.`);
  const sa = sha256(a.stl);
  if (sa !== sha256(b.stl)) throw new Error(`The plan changes the part of ${row.id}.`);
  if (row.labels?.stl_sha256 && row.labels.stl_sha256 !== sa) throw new Error(`${row.id} no longer compiles to its labelled STL.`);
  if (JSON.stringify(a.params) !== JSON.stringify(b.params)) throw new Error(`The plan changes the named sizes of ${row.id}.`);
  return sa;
}

export async function main(argv: string[]): Promise<number> {
  if (argv.includes('--help') || argv.includes('-h')) {
    console.log(USAGE);
    return 0;
  }
  let opts: Options;
  try {
    opts = parsePlanOptions(argv);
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
    console.error('The repo has uncommitted changes. Plans for training are made only from a clean commit, so they can be made again.');
    return 2;
  }
  const text = readFileSync(opts.input, 'utf8');
  const rows = text.split('\n').filter((line) => line.trim()).map((line) => JSON.parse(line) as InRow);
  for (const row of rows) if (row.split !== 'train') throw new Error(`${row.id} is a ${row.split} row; plans are made for train rows only.`);
  const started = performance.now();
  const out = await pool(
    rows,
    opts.workers,
    async (row): Promise<PlanRow> => {
      const p = planned(row);
      const stl = await proveSame(row, p.code);
      return { id: row.id, split: row.split, plan: PLAN_VERSION, tree_sha256: row.tree_sha256, lines: p.lines, code: p.code, stl_sha256: stl, generator };
    },
    (n) => n % 1000 === 0 && console.error(`planned and compiled ${n} / ${rows.length}`),
  );
  const body = out.map((o) => `${JSON.stringify(o)}\n`).join('');
  mkdirSync(dirname(opts.out), { recursive: true });
  writeFileSync(opts.out, body);
  const manifest = {
    plan: PLAN_VERSION,
    generator,
    input: { file: relative(REPO, opts.input), rows: rows.length, sha256: sha256(text) },
    rule: 'Every planned answer compiles to the same STL bytes and the same named sizes as the part\'s own code; every module the plan names is defined in the code.',
    file: { name: opts.out.split(sep).pop(), rows: out.length, sha256: sha256(body) },
  };
  const manifestText = `${JSON.stringify(manifest, null, 2)}\n`;
  writeFileSync(join(dirname(opts.out), 'manifest.json'), manifestText);
  writeFileSync(join(dirname(opts.out), 'sets.sha256'), `${sha256(manifestText)}  manifest.json\n${sha256(body)}  ${manifest.file.name}\n`);
  const seconds = ((performance.now() - started) / 1000).toFixed(1);
  console.log(`${out.length} planned answers, each the same part as its code (${seconds} s) -> ${relative(REPO, opts.out)}\n${manifest.file.sha256}  ${manifest.file.name}`);
  return 0;
}
