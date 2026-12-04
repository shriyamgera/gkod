// More edit pairs, for the kinds of part the frozen train split edits too rarely: parts with two or more features. Most
// v1 train edits are of parts with one feature or none, so a model has seen few examples of changing one feature and
// leaving the others alone.
//
// Two files. train/edit.jsonl is edits of training parts (v1 and v1-ext). practice/edit.jsonl is edits of the practice
// parts (v1-practice), which no edit in training comes from: they measure an edit round without a dev look.
//
// As in `sets extend`, the dev and test trees are never read from their files: the v1 plan is replayed in memory and
// checked against the set's manifest before a single edit is picked.
import { createHash } from 'node:crypto';
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import type { EditKind } from '../edits/ops.ts';
import { type PlannedPair, planPair } from '../edits/pair.ts';
import { type EditRow } from '../edits/run.ts';
import type { Source } from '../git.ts';
import { buildSha256, type Row } from '../run.ts';
import { forbiddenPairs, pairsIn, SET_VERSION, type Split } from './design.ts';
import { EXT_VERSION, readHashLines, replayProblems, replayV1 } from './extend.ts';
import { hashLines, labelEdit, pool, writeRows } from './make.ts';
import { PRACTICE_VERSION } from './practice.ts';
import { type Ledger, REASONS } from './rules.ts';

export const EDITS_VERSION = `${SET_VERSION}-edits`;
/** The edit run seeds; nothing else uses them (v1: 101, 102, 201-204, 301-304; v1-ext: 105; v1-practice: 106; the everyday wording: 107). */
export const EDITS_SEEDS = { train: 109, practice: 110 } as const;

/** Edits of each kind. Removing, counting and moving one feature among several are what v1 train has least of. */
export const EDITS_QUOTAS: Record<'train' | 'practice', Readonly<Record<EditKind, number>>> = {
  train: { size: 400, hole_d: 100, move: 250, count: 500, scale: 400, add: 150, remove: 600 },
  practice: { size: 80, hole_d: 30, move: 40, count: 70, scale: 50, add: 50, remove: 80 },
};

/** Features a part needs to be one of several. */
export const SEVERAL = 2;

export const EDITS_RULES = [
  `Training edits are of v1 and ${EXT_VERSION} training parts with at least ${SEVERAL} features.`,
  `Practice edits are of ${PRACTICE_VERSION} parts: every one with at least ${SEVERAL} features, and as many of the others, the first in the file's order. No training edit is made from a practice part.`,
  'Each kind of edit has a fixed count; a pair whose kind is full is passed over.',
  'The edited part is a tree no part or edit had before: not in train, v1-ext, v1-practice, dev or test, and not within 0.5 mm of a dev or test tree. It has no held-out feature pair.',
  'Dev and test trees come from an in-memory replay of the v1 plan, checked against the manifest; no dev or test file is opened.',
  'Both sides of every pair compiled with the pinned build, the edited part passed every print check, and only the edited sizes differ.',
];

const KIND_FULL = 'Its kind of edit already has its share.';
const SEEN_TREE = 'The edited part was already made before.';

const sha256 = (data: string) => createHash('sha256').update(data).digest('hex');
const sorted = (counts: Record<string, number>) => Object.fromEntries(Object.keys(counts).sort().map((key) => [key, counts[key]!]));

export type EditSource = { row: Row; fileSha256: string };
export type EditSetPlan = { pairs: PlannedPair[]; tried: number; skipped: Record<string, number>; short: Record<string, number> };

/**
 * Picks pairs in index order from `seed` until every kind has its count, or at `limit` indices. Each edited part is new
 * to the ledger and is added to it as a training tree, so no two pairs give the same part.
 */
export function pickEdits(opts: { seed: number; quotas: Readonly<Record<string, number>>; sources: readonly EditSource[]; ledger: Ledger; generator: Source; limit: number }): EditSetPlan {
  const left = new Map(Object.entries(opts.quotas).filter(([, n]) => n > 0));
  const rows = opts.sources.map((s) => s.row);
  const fileOf = new Map(opts.sources.map((s) => [s.row.id, s.fileSha256]));
  const pairOptions = { seed: opts.seed, generator: opts.generator, sources: rows, fileSha256: '', avoid: opts.ledger.others('train') };
  const pairs: PlannedPair[] = [];
  const skipped: Record<string, number> = {};
  const skip = (reason: string) => (skipped[reason] = (skipped[reason] ?? 0) + 1);
  let index = 0;
  for (; left.size && index < opts.limit; index++) {
    const planned = planPair(pairOptions, index);
    const pair = planned.pair;
    if (!pair) {
      skip(planned.skip!.reasons[0]!);
      continue;
    }
    const kind = pair.op.kind;
    if (!left.has(kind)) {
      skip(KIND_FULL);
      continue;
    }
    if (pairsIn(pair.b.tree, forbiddenPairs('train')).length) {
      skip(REASONS.heldOut);
      continue;
    }
    const reason = opts.ledger.clash('train', pair.b.tree, pair.b.tree_sha256);
    if (reason) {
      skip(reason);
      continue;
    }
    if (opts.ledger.hashes.has(pair.b.tree_sha256)) {
      skip(SEEN_TREE);
      continue;
    }
    opts.ledger.add('train', pair.b.tree, pair.b.tree_sha256);
    pair.source.file_sha256 = fileOf.get(pair.source.id)!;
    pairs.push(planned);
    const n = left.get(kind)! - 1;
    if (n) left.set(kind, n);
    else left.delete(kind);
  }
  return { pairs, tried: index, skipped: sorted(skipped), short: sorted(Object.fromEntries(left)) };
}

/** Every part with several features, then as many of the others, in the file's order. */
export function practiceSources(rows: readonly Row[]): Row[] {
  const several = rows.filter((row) => row.tree.features.length >= SEVERAL);
  return [...several, ...rows.filter((row) => row.tree.features.length < SEVERAL).slice(0, several.length)];
}

export type EditSetOptions = {
  sets: string;
  hashes: string;
  ext: string;
  extHashes: string;
  practice: string;
  practiceHashes: string;
  out: string;
  workers: number;
  generator: Source;
  /** smaller counts for tests */
  quotas?: typeof EDITS_QUOTAS;
  limit?: number;
  progress?: (line: string) => void;
};

type Piece = 'train' | 'practice';
export type EditSetRow = EditRow & { split: Piece; tier: 'edit' | 'practice'; source_tier: Piece; edits: string };

export type EditSetManifest = {
  set: string;
  base: { set: string; manifest_sha256: string; replay: 'matches the manifest for train, dev and test'; files: Record<string, string> };
  generator: Source;
  compiler: { wasm_sha256: string };
  seeds: typeof EDITS_SEEDS;
  quotas: typeof EDITS_QUOTAS;
  rules: string[];
  pieces: Record<Piece, {
    sources: number;
    tried: number;
    skipped: Record<string, number>;
    short: Record<string, number>;
    kinds: Record<string, number>;
    families: Record<string, number>;
    /** how many features the part had before the edit */
    features: Record<string, number>;
  }>;
  files: Record<string, { rows: number; bytes: number; sha256: string }>;
};

/** A set's rows, after checking the file against its committed hashes. */
function readChecked(dir: string, path: string, hashes: string): { rows: Row[]; sha: string } {
  const text = readFileSync(join(dir, path), 'utf8');
  const sha = sha256(text);
  if (sha !== readHashLines(hashes)[path]) throw new Error(`${join(dir, path)} does not match its committed hashes.`);
  return { rows: text.split('\n').filter(Boolean).map((line) => JSON.parse(line) as Row), sha };
}

const tally = (values: (string | number)[]) => {
  const out: Record<string, number> = {};
  for (const value of values) out[value] = (out[value] ?? 0) + 1;
  return sorted(out);
};

/** Writes train/edit.jsonl, practice/edit.jsonl, manifest.json and sets.sha256 into `out`. */
export async function editSets(opts: EditSetOptions): Promise<EditSetManifest> {
  const say = opts.progress ?? (() => {});
  const quotas = opts.quotas ?? EDITS_QUOTAS;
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

  const train = readChecked(opts.sets, 'train/create.jsonl', opts.hashes);
  const ext = readChecked(opts.ext, 'train/create.jsonl', opts.extHashes);
  const practice = readChecked(opts.practice, 'practice/create.jsonl', opts.practiceHashes);
  // the extension's and the practice set's parts are taken too, so no edit gives one of them
  for (const row of [...ext.rows, ...practice.rows]) replay.ledger.add('train', row.tree, row.tree_sha256);

  const several = (row: Row) => row.tree.features.length >= SEVERAL;
  const sources: Record<Piece, EditSource[]> = {
    practice: practiceSources(practice.rows).map((row) => ({ row, fileSha256: practice.sha })),
    train: [...train.rows.filter(several).map((row) => ({ row, fileSha256: train.sha })), ...ext.rows.filter(several).map((row) => ({ row, fileSha256: ext.sha }))],
  };

  const files: EditSetManifest['files'] = {};
  const pieces = {} as EditSetManifest['pieces'];
  // practice first, so no training edit can give a practice edit's part
  for (const piece of ['practice', 'train'] as const) {
    const plan = pickEdits({ seed: EDITS_SEEDS[piece], quotas: quotas[piece], sources: sources[piece], ledger: replay.ledger, generator: opts.generator, limit: opts.limit ?? 1_000_000 });
    say(`picked ${plan.pairs.length} ${piece} edits from ${plan.tried} indices`);
    const rows = await pool(
      plan.pairs,
      opts.workers,
      async (planned): Promise<EditSetRow> => {
        const { id, ...row } = await labelEdit(planned);
        return { id, split: piece, tier: piece === 'train' ? 'edit' : 'practice', source_tier: piece, ...row, edits: EDITS_VERSION };
      },
      (n) => n % 200 === 0 && say(`labelled ${piece} edits: ${n} / ${plan.pairs.length}`),
    );
    const path = `${piece}/edit.jsonl`;
    files[path] = writeRows(opts.out, path, rows);
    pieces[piece] = {
      sources: sources[piece].length,
      tried: plan.tried,
      skipped: plan.skipped,
      short: plan.short,
      kinds: tally(rows.map((row) => row.op.kind)),
      families: tally(rows.map((row) => row.family)),
      features: tally(rows.map((row) => row.a.tree.features.length)),
    };
  }

  const manifest: EditSetManifest = {
    set: EDITS_VERSION,
    base: {
      set: base.set,
      manifest_sha256: fileHashes['manifest.json']!,
      replay: 'matches the manifest for train, dev and test',
      files: { [`${SET_VERSION}/train/create.jsonl`]: train.sha, [`${EXT_VERSION}/train/create.jsonl`]: ext.sha, [`${PRACTICE_VERSION}/practice/create.jsonl`]: practice.sha },
    },
    generator: opts.generator,
    compiler: { wasm_sha256: wasm },
    seeds: EDITS_SEEDS,
    quotas,
    rules: EDITS_RULES,
    pieces,
    files,
  };
  const manifestOut = `${JSON.stringify(manifest, null, 2)}\n`;
  writeFileSync(join(opts.out, 'manifest.json'), manifestOut);
  writeFileSync(join(opts.out, 'sets.sha256'), hashLines({ ...files, 'manifest.json': { sha256: sha256(manifestOut) } }));
  return manifest;
}
