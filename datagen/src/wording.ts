// gkod-datagen wording: everyday wording for a share of the parts in one or more create files, written as an overlay
// (id, new request, its facts) that the training row builder reads beside the frozen rows. The frozen files are never
// changed. Training rows use the training pieces only; the held pieces are for dev rows (a visitor set).
import { createHash } from 'node:crypto';
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join, relative, resolve, sep } from 'node:path';
import { REPO, type Source, sourceOf } from './git.ts';
import { modelOf } from './part.ts';
import type { Fact } from './phrases.ts';
import { Rng } from './rng.ts';
import { factsMatch } from './run.ts';
import type { Tree } from './tree.ts';
import { composeEveryday, type Pieces, VOICE_CHANCES, VOICE_VERSION } from './voice.ts';

export const USAGE = `Usage: gkod-datagen wording --in <create.jsonl> [--in <create.jsonl> ...] --out data/wording/<name>/rows.jsonl
                            [--share 0.45] [--seed 107] [--pieces train|held]

Writes everyday wording for a share of the parts (picked by seed), as an overlay: one line per reworded part with
its id, the new request and the facts it states, plus manifest.json and sets.sha256 next to it. Each new request's
overall sizes are checked against the part's mesh. --pieces train (the default) takes train rows only; held takes
dev rows only. A path under a test split is refused before it is opened.`;

export class UsageError extends Error {}

type Options = { inputs: string[]; out: string; share: number; seed: number; pieces: Pieces };

type InRow = { id: string; split: string; seed: number; index: number; family: string; tree: Tree; tree_sha256: string; labels?: { mesh?: { size?: number[] } } };

export type OverlayRow = {
  id: string;
  split: string;
  wording: string;
  pieces: Pieces;
  tree_sha256: string;
  request: string;
  facts: Fact[];
  changes: string[];
  generator: Source;
};

const sha256 = (data: string) => createHash('sha256').update(data).digest('hex');

/** Refuses a path inside any folder named test that sits beside a train or dev folder, and data/sets/<v>/test. */
export function refuseTest(path: string): void {
  let dir = resolve(path);
  while (dir !== dirname(dir)) {
    const name = dir.split(sep).pop();
    if (name === 'test' && (existsSync(join(dirname(dir), 'train')) || existsSync(join(dirname(dir), 'dev')))) {
      throw new UsageError(`${path} is under a test split. Wording never reads it.`);
    }
    dir = dirname(dir);
  }
}

export function parseWordingOptions(argv: string[], cwd = process.cwd()): Options {
  const inputs: string[] = [];
  const given = new Map<string, string>();
  for (let i = 0; i < argv.length; i++) {
    const flag = argv[i]!;
    const value = argv[++i];
    if (!value) throw new UsageError(`${flag} needs a value.`);
    if (flag === '--in') inputs.push(resolve(cwd, value));
    else if (['--out', '--share', '--seed', '--pieces'].includes(flag)) given.set(flag, value);
    else throw new UsageError(`Unknown option: ${flag}`);
  }
  if (!inputs.length) throw new UsageError('--in is needed.');
  if (!given.get('--out')) throw new UsageError('--out is needed.');
  for (const input of inputs) refuseTest(input);
  const out = resolve(cwd, given.get('--out')!);
  const data = join(REPO, 'data');
  if ((out + sep).startsWith(REPO) && !(out + sep).startsWith(data + sep)) throw new UsageError(`--out must be inside ${data} or outside the repo.`);
  refuseTest(out);
  const share = Number(given.get('--share') ?? '0.45');
  if (!(share > 0 && share <= 1)) throw new UsageError('--share takes a number above 0, up to 1.');
  const seed = Number(given.get('--seed') ?? '107');
  if (!Number.isInteger(seed) || seed < 0 || seed > 0xffffffff) throw new UsageError('--seed takes a whole number.');
  const pieces = (given.get('--pieces') ?? 'train') as Pieces;
  if (pieces !== 'train' && pieces !== 'held') throw new UsageError('--pieces is train or held.');
  return { inputs, out, share, seed, pieces };
}

/** A part's own generator: from the run seed, the part's run seed and its index, so ids from two files never share one. */
export const rngFor = (seed: number, row: { seed: number; index: number }) => new Rng(seed).child(row.seed).child(row.index);

/** The overlay row for one part, or null when it is not picked; throws when a stated overall size misses the mesh. */
export function reword(row: InRow, opts: { seed: number; share: number; pieces: Pieces; generator: Source }): OverlayRow | null {
  const rng = rngFor(opts.seed, row);
  if (!rng.child(0).chance(opts.share)) return null;
  const said = composeEveryday(row.tree, modelOf(row.tree), rng.child(1), opts.pieces);
  const size = row.labels?.mesh?.size;
  if (!size || !factsMatch(said.facts, size)) throw new Error(`The everyday request for ${row.id} states an overall size its mesh does not have.`);
  return {
    id: row.id,
    split: row.split,
    wording: VOICE_VERSION,
    pieces: opts.pieces,
    tree_sha256: row.tree_sha256,
    request: said.request,
    facts: said.facts,
    changes: said.changes,
    generator: opts.generator,
  };
}

export async function main(argv: string[]): Promise<number> {
  if (argv.includes('--help') || argv.includes('-h')) {
    console.log(USAGE);
    return 0;
  }
  let opts: Options;
  try {
    opts = parseWordingOptions(argv);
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
    console.error('The repo has uncommitted changes. Wording for training is made only from a clean commit, so it can be made again.');
    return 2;
  }
  const want = opts.pieces === 'train' ? 'train' : 'dev';
  const inputs: Record<string, { rows: number; sha256: string }> = {};
  const out: OverlayRow[] = [];
  const seen = new Set<string>();
  let rows = 0;
  for (const input of opts.inputs) {
    const text = readFileSync(input, 'utf8');
    inputs[relative(REPO, input)] = { rows: 0, sha256: sha256(text) };
    for (const line of text.split('\n')) {
      if (!line.trim()) continue;
      const row = JSON.parse(line) as InRow;
      if (row.split !== want) throw new Error(`${row.id} is a ${row.split} row; --pieces ${opts.pieces} takes ${want} rows only.`);
      if (seen.has(row.id)) throw new Error(`${row.id} is in more than one input.`);
      seen.add(row.id);
      inputs[relative(REPO, input)]!.rows++;
      rows++;
      const o = reword(row, { ...opts, generator });
      if (o) out.push(o);
    }
  }
  const changes: Record<string, number> = {};
  for (const o of out) for (const c of o.changes) changes[c] = (changes[c] ?? 0) + 1;
  const text = out.map((o) => `${JSON.stringify(o)}\n`).join('');
  mkdirSync(dirname(opts.out), { recursive: true });
  writeFileSync(opts.out, text);
  const manifest = {
    wording: VOICE_VERSION,
    pieces: opts.pieces,
    generator,
    seed: opts.seed,
    share: opts.share,
    chances: VOICE_CHANCES,
    inputs,
    rows_read: rows,
    rows_reworded: out.length,
    changes: Object.fromEntries(Object.keys(changes).sort().map((k) => [k, changes[k]!])),
    file: { name: opts.out.split(sep).pop(), rows: out.length, sha256: sha256(text) },
  };
  const manifestText = `${JSON.stringify(manifest, null, 2)}\n`;
  writeFileSync(join(dirname(opts.out), 'manifest.json'), manifestText);
  writeFileSync(join(dirname(opts.out), 'sets.sha256'), `${sha256(manifestText)}  manifest.json\n${sha256(text)}  ${manifest.file.name}\n`);
  console.log(`${out.length} of ${rows} parts reworded -> ${relative(REPO, opts.out)}\nchanges: ${JSON.stringify(manifest.changes)}\n${manifest.file.sha256}  ${manifest.file.name}`);
  return 0;
}
