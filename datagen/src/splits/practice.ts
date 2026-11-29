// Practice requests for run 3, the self-check round: fresh training-family parts that the trained model answers and
// our own scorer judges. Nothing here is a benchmark split. The rows are new parts, never in train, the extension
// (v1-ext) or dev and test, and never within 0.5 mm of a dev or test tree.
//
// As in `sets extend`, the dev and test trees are never read from their files: the v1 plan is replayed in memory and
// checked against the set's manifest before a single part is picked. The extension's parts are read from its own
// file (checked against its committed hashes) and count as training trees.
import { createHash } from 'node:crypto';
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { sampleTree } from '../families/index.ts';
import type { Source } from '../git.ts';
import { Rng } from '../rng.ts';
import { buildSha256, label, plan, type Row } from '../run.ts';
import { FAMILY_SPLIT, SET_VERSION, type Split } from './design.ts';
import { readHashLines, replayProblems, replayV1, EXT_VERSION } from './extend.ts';
import { pool, TRIES } from './make.ts';
import type { PlannedPart } from './plan.ts';
import { judge, type Piece, REASONS } from './rules.ts';

export const PRACTICE_VERSION = `${SET_VERSION}-practice`;
/** The practice run seed; no other set uses it (v1: 101, 102, 201-204, 301-304; v1-ext: 105). */
export const PRACTICE_SEED = 106;
/** Parts to pick (a few fail their labels and are left out). */
export const PRACTICE_COUNT = 1600;

const FAILED = 'It failed a label three times.';
const sha256 = (data: string) => createHash('sha256').update(data).digest('hex');
const sorted = (counts: Record<string, number>) => Object.fromEntries(Object.keys(counts).sort().map((key) => [key, counts[key]!]));

export const PRACTICE_RULES = [
  'Training families only, picked in index order from the practice seed until the count is reached.',
  'No held-out feature pair; no tree already in train or in the v1-ext extension; no tree in, or within 0.5 mm of a tree of, dev or test (parts and both sides of every edit pair).',
  'Dev and test trees come from an in-memory replay of the v1 plan, checked against the manifest; no dev or test file is opened. The extension is read from its own file, checked against its committed hashes.',
  'Every part compiled with the pinned build, passed every print check, and its size block and stated sizes matched; a part that fails three times is left out and counted.',
  'Requests in the generator\'s plain wording, as in v1 train. Create requests only: the self-check round keeps edits from v1 train.',
];

export type PracticePlan = { parts: PlannedPart[]; tried: number; skipped: Record<string, number> };

/** Picks `count` practice parts in index order from `seed`, each judged against every tree in the ledger. */
export function pickPractice(opts: { seed: number; count: number; ledger: ReturnType<typeof replayV1>['ledger']; generator: Source; limit: number }): PracticePlan {
  const piece: Piece = { split: 'train', tier: 'train', seed: opts.seed, count: Number.POSITIVE_INFINITY, families: FAMILY_SPLIT.train };
  const taken = new Map<string, number>();
  const parts: PlannedPart[] = [];
  const skipped: Record<string, number> = {};
  const skip = (reason: string) => (skipped[reason] = (skipped[reason] ?? 0) + 1);
  let index = 0;
  for (; parts.length < opts.count && index < opts.limit; index++) {
    // the same tree plan() makes, looked at first so parts of other families cost no request or code
    const tree = sampleTree(new Rng(opts.seed).child(index));
    if (!piece.families.includes(tree.family)) {
      skip(REASONS.family);
      continue;
    }
    const part = plan(opts.seed, index, opts.generator);
    if (!part.row) {
      skip(part.skip!.reasons[0]!);
      continue;
    }
    const verdict = judge(piece, part.row.tree, part.row.tree_sha256, opts.ledger, taken);
    if ('reason' in verdict) {
      skip(verdict.reason);
      continue;
    }
    // counts as a training tree from here on, so a later index cannot repeat it or come within 0.5 mm of it
    opts.ledger.add('train', part.row.tree, part.row.tree_sha256);
    parts.push(part);
  }
  return { parts, tried: index, skipped: sorted(skipped) };
}

export type PracticeOptions = {
  sets: string;
  hashes: string;
  ext: string;
  extHashes: string;
  out: string;
  seed: number;
  count: number;
  workers: number;
  generator: Source;
  limit?: number;
  progress?: (line: string) => void;
};

export type PracticeRow = Row & { split: 'practice'; tier: 'practice'; held_out_pair: null; practice: string };

export type PracticeManifest = {
  set: string;
  base: { set: string; manifest_sha256: string; replay: 'matches the manifest for train, dev and test'; extension: { set: string; file_sha256: string; trees: number } };
  generator: Source;
  compiler: { wasm_sha256: string };
  seed: number;
  count: number;
  rules: string[];
  families: Record<string, number>;
  tried: number;
  skipped: Record<string, number>;
  rows: number;
  files: Record<string, { rows: number; bytes: number; sha256: string }>;
};

/** Writes practice/create.jsonl, manifest.json and sets.sha256 into `out`. */
export async function practiceSets(opts: PracticeOptions): Promise<PracticeManifest> {
  const say = opts.progress ?? (() => {});
  const wasm = buildSha256();
  if (existsSync(join(opts.out, 'manifest.json'))) throw new Error('The output folder already holds a set.');
  const fileHashes = readHashLines(opts.hashes);
  const manifestText = readFileSync(join(opts.sets, 'manifest.json'), 'utf8');
  if (sha256(manifestText) !== fileHashes['manifest.json']) throw new Error('The set\'s manifest.json does not match the committed hashes.');
  const base = JSON.parse(manifestText) as { set: string; trees: Record<Split, { unique: number; sha256: string }> };

  say('replaying the v1 plan in memory');
  const replay = replayV1(opts.generator, fileHashes);
  const problems = replayProblems(replay, base);
  if (problems.length) throw new Error(`The replay does not match set ${base.set}, so nothing was picked: ${problems.join(' ')}`);
  say(`replay matches: train ${replay.trees.train.size}, dev ${replay.trees.dev.size}, test ${replay.trees.test.size} trees`);

  // the extension's parts are training trees too
  const extFile = join(opts.ext, 'train', 'create.jsonl');
  const extText = readFileSync(extFile, 'utf8');
  const extSha = sha256(extText);
  if (extSha !== readHashLines(opts.extHashes)['train/create.jsonl']) throw new Error(`${EXT_VERSION}'s train/create.jsonl does not match its committed hashes.`);
  const extRows = extText.split('\n').filter(Boolean).map((line) => JSON.parse(line) as Row);
  for (const row of extRows) replay.ledger.add('train', row.tree, row.tree_sha256);
  say(`added ${extRows.length} ${EXT_VERSION} trees as training trees`);

  const picked = pickPractice({ seed: opts.seed, count: opts.count, ledger: replay.ledger, generator: opts.generator, limit: opts.limit ?? 5_000_000 });
  say(`picked ${picked.parts.length} parts from ${picked.tried} indices`);

  const failed: string[] = [];
  const labelled = await pool(
    picked.parts,
    opts.workers,
    async (part): Promise<PracticeRow | null> => {
      for (let attempt = 1; attempt <= TRIES; attempt++) {
        const row = (await label(part)).row!;
        const l = row.labels;
        if (l.compile.ok && l.checks?.ok && l.params_ok && l.facts_ok) {
          const { id, ...rest } = row;
          return { id, split: 'practice', tier: 'practice', held_out_pair: null, ...rest, practice: PRACTICE_VERSION };
        }
      }
      failed.push(part.row!.id);
      return null;
    },
    (n) => n % 200 === 0 && say(`labelled ${n} / ${picked.parts.length}`),
  );
  const rows = labelled.filter((row): row is PracticeRow => row !== null);

  const families: Record<string, number> = {};
  for (const row of rows) families[row.family] = (families[row.family] ?? 0) + 1;
  const text = rows.map((row) => `${JSON.stringify(row)}\n`).join('');
  const file = join(opts.out, 'practice', 'create.jsonl');
  mkdirSync(dirname(file), { recursive: true });
  writeFileSync(file, text);
  const files = { 'practice/create.jsonl': { rows: rows.length, bytes: Buffer.byteLength(text), sha256: sha256(text) } };
  const skipped = { ...picked.skipped, ...(failed.length ? { [FAILED]: failed.length } : {}) };
  const manifest: PracticeManifest = {
    set: PRACTICE_VERSION,
    base: {
      set: base.set,
      manifest_sha256: fileHashes['manifest.json']!,
      replay: 'matches the manifest for train, dev and test',
      extension: { set: EXT_VERSION, file_sha256: extSha, trees: extRows.length },
    },
    generator: opts.generator,
    compiler: { wasm_sha256: wasm },
    seed: opts.seed,
    count: opts.count,
    rules: PRACTICE_RULES,
    families: sorted(families),
    tried: picked.tried,
    skipped: sorted(skipped),
    rows: rows.length,
    files,
  };
  const manifestOut = `${JSON.stringify(manifest, null, 2)}\n`;
  writeFileSync(join(opts.out, 'manifest.json'), manifestOut);
  const lines = { ...files, 'manifest.json': { sha256: sha256(manifestOut) } };
  writeFileSync(join(opts.out, 'sets.sha256'), Object.keys(lines).sort().map((path) => `${lines[path as keyof typeof lines]!.sha256}  ${path}\n`).join(''));
  return manifest;
}
