import { existsSync } from 'node:fs';
import { availableParallelism } from 'node:os';
import { join, relative, resolve, sep } from 'node:path';
import { BUILD_DIR } from '../../../tools/src/compile.ts';
import { REPO, sourceOf } from '../git.ts';
import { BUILD_MISSING } from '../run.ts';
import { checkSets } from './check.ts';
import { SET_VERSION } from './design.ts';
import { EDITS_SEEDS, EDITS_VERSION, editSets } from './editset.ts';
import { EXT_SEED, EXT_TARGET, EXT_VERSION, extendSets } from './extend.ts';
import { makeSets } from './make.ts';
import { PRACTICE_COUNT, PRACTICE_SEED, PRACTICE_VERSION, practiceSets } from './practice.ts';

export const USAGE = `Usage: gkod-datagen sets make --out data/sets/${SET_VERSION} [--workers 8]
       gkod-datagen sets check [--dir data/sets/${SET_VERSION}] [--hashes datagen/sets-${SET_VERSION}.sha256]
       gkod-datagen sets extend --out data/sets/${EXT_VERSION} [--seed ${EXT_SEED}] [--target ${EXT_TARGET}] [--workers 8]
       gkod-datagen sets practice --out data/sets/${PRACTICE_VERSION} [--seed ${PRACTICE_SEED}] [--count ${PRACTICE_COUNT}] [--workers 8]
       gkod-datagen sets edits --out data/sets/${EDITS_VERSION} [--workers 8]

make  writes the frozen train, dev and test sets of the design in datagen/src/splits/design.ts: each split's parts
      (create.jsonl) and edit pairs (edit.jsonl), manifest.json and sets.sha256. Only from a clean commit, into a
      new folder inside data/ or outside the repo.
check verifies every file against the committed hashes, and that no tree is in two splits, no tree has a near-copy
      in another split, and every row follows the design. Prints counts only.
extend writes extra training parts (train/create.jsonl, manifest.json, sets.sha256) for each (family, feature) of a
      train family that v1 has fewer than --target parts of. The dev and test trees it must stay clear of come from
      an in-memory replay of the v1 plan, checked against the set's manifest; no dev or test file is opened. Only
      from a clean commit, into a new folder inside data/ or outside the repo.
practice writes fresh training-family create requests for the self-check round (practice/create.jsonl, manifest.json,
      sets.sha256): never in train, the extension, dev or test, nor within 0.5 mm of a dev or test tree. Same replay
      as extend; no dev or test file is opened. Not a benchmark split. Only from a clean commit, into a new folder
      inside data/ or outside the repo.
edits writes more edit pairs: train/edit.jsonl, edits of training parts with two or more features (seed ${EDITS_SEEDS.train}), and
      practice/edit.jsonl, edits of the practice parts (seed ${EDITS_SEEDS.practice}), to measure an edit round without a dev look. Same
      replay as extend; no dev or test file is opened. Only from a clean commit, into a new folder inside data/ or
      outside the repo.`;

export class UsageError extends Error {}

type Parsed =
  | { command: 'make'; out: string; workers: number }
  | { command: 'check'; dir: string; hashes: string }
  | { command: 'extend'; out: string; workers: number; seed: number; target: number; sets: string; hashes: string }
  | { command: 'practice'; out: string; workers: number; seed: number; count: number; sets: string; hashes: string; ext: string; extHashes: string }
  | { command: 'edits'; out: string; workers: number; sets: string; hashes: string; ext: string; extHashes: string; practice: string; practiceHashes: string };

function whole(flag: string, text: string | undefined, lo: number, hi: number): number {
  const value = Number(text);
  if (text === undefined || !/^\d+$/.test(text) || value < lo || value > hi) throw new UsageError(`${flag} takes a whole number from ${lo} to ${hi}.`);
  return value;
}

export function parseSetOptions(argv: string[], cwd = process.cwd()): Parsed {
  const [command, ...rest] = argv;
  if (command !== 'make' && command !== 'check' && command !== 'extend' && command !== 'practice' && command !== 'edits') throw new UsageError('Say make, check, extend, practice or edits.');
  const flags = { make: ['--out', '--workers'], check: ['--dir', '--hashes'], extend: ['--out', '--workers', '--seed', '--target'], practice: ['--out', '--workers', '--seed', '--count'], edits: ['--out', '--workers'] }[command];
  const given = new Map<string, string | undefined>();
  for (let i = 0; i < rest.length; i++) {
    const flag = rest[i]!;
    if (!flags.includes(flag)) throw new UsageError(`Unknown option for ${command}: ${flag}`);
    given.set(flag, rest[++i]);
    if (!given.get(flag)) throw new UsageError(`${flag} needs a value.`);
  }
  if (command === 'check') {
    return {
      command,
      dir: resolve(cwd, given.get('--dir') ?? join(REPO, 'data', 'sets', SET_VERSION)),
      hashes: resolve(cwd, given.get('--hashes') ?? join(REPO, 'datagen', `sets-${SET_VERSION}.sha256`)),
    };
  }
  if (!given.get('--out')) throw new UsageError('--out is needed.');
  const out = resolve(cwd, given.get('--out')!);
  const data = join(REPO, 'data');
  // generated rows stay out of the repo's tracked files: in data/, which git ignores, or outside the repo
  if ((out + sep).startsWith(REPO) && (!(out + sep).startsWith(data + sep) || out === data)) throw new UsageError(`--out must be a folder inside ${data} or outside the repo.`);
  const workers = whole('--workers', given.get('--workers') ?? String(Math.min(8, availableParallelism())), 1, 64);
  if (command === 'extend') {
    return {
      command,
      out,
      workers,
      seed: whole('--seed', given.get('--seed') ?? String(EXT_SEED), 0, 0xffffffff),
      target: whole('--target', given.get('--target') ?? String(EXT_TARGET), 1, 10_000),
      sets: join(REPO, 'data', 'sets', SET_VERSION),
      hashes: join(REPO, 'datagen', `sets-${SET_VERSION}.sha256`),
    };
  }
  if (command === 'practice') {
    return {
      command,
      out,
      workers,
      seed: whole('--seed', given.get('--seed') ?? String(PRACTICE_SEED), 0, 0xffffffff),
      count: whole('--count', given.get('--count') ?? String(PRACTICE_COUNT), 1, 100_000),
      sets: join(REPO, 'data', 'sets', SET_VERSION),
      hashes: join(REPO, 'datagen', `sets-${SET_VERSION}.sha256`),
      ext: join(REPO, 'data', 'sets', EXT_VERSION),
      extHashes: join(REPO, 'datagen', `sets-${EXT_VERSION}.sha256`),
    };
  }
  if (command === 'edits') {
    const at = (set: string) => join(REPO, 'data', 'sets', set);
    const hashesOf = (set: string) => join(REPO, 'datagen', `sets-${set}.sha256`);
    return {
      command,
      out,
      workers,
      sets: at(SET_VERSION),
      hashes: hashesOf(SET_VERSION),
      ext: at(EXT_VERSION),
      extHashes: hashesOf(EXT_VERSION),
      practice: at(PRACTICE_VERSION),
      practiceHashes: hashesOf(PRACTICE_VERSION),
    };
  }
  return { command, out, workers };
}

const shown = (path: string) => ((path + sep).startsWith(REPO) ? relative(REPO, path) : path);

export async function main(argv: string[], build: URL = BUILD_DIR): Promise<number> {
  if (argv.includes('--help') || argv.includes('-h')) {
    console.log(USAGE);
    return 0;
  }
  let options: Parsed;
  try {
    options = parseSetOptions(argv);
  } catch (error) {
    if (!(error instanceof UsageError)) throw error;
    console.error(`${error.message}\n\n${USAGE}`);
    return 2;
  }

  if (options.command === 'check') {
    const result = checkSets(options.dir, options.hashes);
    for (const line of result.done) console.log(`ok   ${line}`);
    for (const line of result.problems) console.log(`FAIL ${line}`);
    console.log(result.ok ? `The set at ${shown(options.dir)} matches ${shown(options.hashes)} and its design.` : `The set at ${shown(options.dir)} failed the check.`);
    return result.ok ? 0 : 1;
  }

  if (!existsSync(new URL('openscad.wasm', build))) {
    console.error(BUILD_MISSING);
    return 2;
  }
  if (existsSync(join(options.out, 'manifest.json'))) {
    console.error(`${shown(options.out)} already holds a set. Pick a new --out folder.`);
    return 2;
  }
  const generator = sourceOf();
  if (generator.dirty || generator.commit === 'unknown') {
    console.error('The repo has uncommitted changes. A frozen set is made only from a clean commit, so it can be made again.');
    return 2;
  }
  const started = performance.now();
  if (options.command === 'practice') {
    const set = await practiceSets({ ...options, generator, progress: (line) => console.error(line) });
    const seconds = ((performance.now() - started) / 1000).toFixed(1);
    console.log(
      [
        `Set ${set.set} made in ${seconds} s at ${generator.commit.slice(0, 7)} -> ${shown(options.out)}`,
        `${set.rows} practice parts from ${set.tried} indices (seed ${set.seed}, count ${set.count})`,
        `by family: ${Object.entries(set.families).map(([k, n]) => `${k} ${n}`).join(', ')}`,
        ...Object.entries(set.files).map(([path, file]) => `${file.sha256}  ${path}`),
      ].join('\n'),
    );
    return 0;
  }
  if (options.command === 'extend') {
    const ext = await extendSets({ ...options, generator, progress: (line) => console.error(line) });
    const seconds = ((performance.now() - started) / 1000).toFixed(1);
    console.log(
      [
        `Set ${ext.set} made in ${seconds} s at ${generator.commit.slice(0, 7)} -> ${shown(options.out)}`,
        `${ext.rows} extra training parts from ${ext.tried} indices (seed ${ext.seed}, target ${ext.target} parts per family and feature)`,
        `by family: ${Object.entries(ext.families).map(([k, n]) => `${k} ${n}`).join(', ')}`,
        `still short: ${Object.entries(ext.short).map(([k, n]) => `${k} ${n}`).join(', ') || 'none'}`,
        ...Object.entries(ext.files).map(([path, file]) => `${file.sha256}  ${path}`),
      ].join('\n'),
    );
    return 0;
  }
  if (options.command === 'edits') {
    const set = await editSets({ ...options, generator, progress: (line) => console.error(line) });
    const seconds = ((performance.now() - started) / 1000).toFixed(1);
    const list = (counts: Record<string, number>) => Object.entries(counts).map(([k, n]) => `${k} ${n}`).join(', ') || 'none';
    console.log(
      [
        `Set ${set.set} made in ${seconds} s at ${generator.commit.slice(0, 7)} -> ${shown(options.out)}`,
        ...Object.entries(set.pieces).flatMap(([piece, p]) => [
          `${piece}: ${set.files[`${piece}/edit.jsonl`]!.rows} edits of ${p.sources} parts, from ${p.tried} indices; by kind: ${list(p.kinds)}; still short: ${list(p.short)}`,
          `${piece}, features before the edit: ${list(p.features)}`,
        ]),
        ...Object.entries(set.files).map(([path, file]) => `${file.sha256}  ${path}`),
      ].join('\n'),
    );
    return 0;
  }
  const manifest = await makeSets({ out: options.out, workers: options.workers, generator, progress: (line) => console.error(line) });
  const seconds = ((performance.now() - started) / 1000).toFixed(1);
  const c = manifest.counts;
  const t = manifest.tokens;
  console.log(
    [
      `Set ${manifest.set} made in ${seconds} s at ${generator.commit.slice(0, 7)} -> ${shown(options.out)}`,
      `train ${c.train.create} parts + ${c.train.edit} edits; dev ${c.dev.t1} + ${c.dev.t2} + ${c.dev.t3} parts + ${c.dev.edit} edits; ` +
        `test ${c.test.t1} + ${c.test.t2} + ${c.test.t3} parts + ${c.test.edit} edits`,
      `trees: train ${manifest.trees.train.unique}, dev ${manifest.trees.dev.unique}, test ${manifest.trees.test.unique}; in two splits ${manifest.trees.in_two_splits}`,
      `train tokens, about (characters / ${t.chars_per_token}): create ${t.create.tokens}, edit ${t.edit.tokens}, total ${t.total}`,
      ...Object.entries(manifest.files).map(([path, file]) => `${file.sha256}  ${path}`),
    ].join('\n'),
  );
  return 0;
}
