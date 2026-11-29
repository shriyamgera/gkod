// Extra training parts for the features the frozen train split has few of (run 2, "Data-first"). Train families only,
// no held-out pair, no tree that is in, or within 0.5 mm of, a dev or test tree, and no tree already in train.
//
// The dev and test trees are never read from their files. The v1 plan is replayed in memory from its seeds, with the
// same code that made the set, and the replay is checked against the per-split tree hashes in the set's manifest
// (itself checked against the committed hashes) before a single part is picked. A replay that differs stops the run.
import { createHash } from 'node:crypto';
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { sampleTree } from '../families/index.ts';
import type { Source } from '../git.ts';
import { Rng } from '../rng.ts';
import { buildSha256, label, plan, type Row } from '../run.ts';
import { COUNTS, FAMILY_SPLIT, featureTokens, SEEDS, SET_VERSION, type Split, SPLITS } from './design.ts';
import { pool, TRIES, treesOf } from './make.ts';
import { planEdits, planPiece, type PiecePlan, type PlannedPart } from './plan.ts';
import { createPieces, judge, Ledger, type Piece, REASONS } from './rules.ts';

export const EXT_VERSION = `${SET_VERSION}-ext`;
/** The extension's run seed; no piece of v1 uses it (v1: 101, 102, 201-204, 301-304). */
export const EXT_SEED = 105;
/** Training parts each (family, feature) of a train family should have, counting v1's own. */
export const EXT_TARGET = 150;

const NOT_NEEDED = 'It has no feature that is still short of its target.';
const FAILED = 'It failed a label three times.';

const sha256 = (data: string) => createHash('sha256').update(data).digest('hex');
const sortedHashes = (hashes: Set<string>) => sha256([...hashes].sort().map((hash) => `${hash}\n`).join(''));
const sorted = (counts: Record<string, number>) => Object.fromEntries(Object.keys(counts).sort().map((key) => [key, counts[key]!]));

/** "plate|lip": a family and one of its feature tokens. */
export const keysOf = (row: { family: string; tree: Parameters<typeof featureTokens>[0] }) => featureTokens(row.tree).map((token) => `${row.family}|${token}`);

/** The committed sha256 of each file of the set, from sets-v1.sha256. */
export function readHashLines(path: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (const line of readFileSync(path, 'utf8').split('\n')) {
    const m = /^([0-9a-f]{64}) {2}(.+)$/.exec(line.trim());
    if (m) out[m[2]!] = m[1]!;
  }
  return out;
}

/** A part as plan() picks it: everything but the labels, which need the compiler. */
type PlannedRow = Omit<Row, 'labels'>;

export type Replay = { ledger: Ledger; train: PlannedRow[]; trees: Record<Split, Set<string>> };

/**
 * The v1 plan replayed without the compiler: every split's parts and edit pairs, picked the way `sets make` picked
 * them, into one ledger. Labels are not made, so this takes seconds and never opens a split's files.
 */
export function replayV1(generator: Source, fileHashes: Record<string, string>): Replay {
  const ledger = new Ledger();
  const plans: PiecePlan[] = [];
  for (const piece of createPieces({ train: COUNTS.train.create, ...COUNTS.holdout }, { train: SEEDS.train.create, dev: SEEDS.dev, test: SEEDS.test })) {
    plans.push(planPiece(piece, ledger, generator));
  }
  const creates = {} as Record<Split, PlannedRow[]>;
  for (const split of SPLITS) {
    creates[split] = plans.filter((p) => p.piece.split === split).flatMap((p) => p.parts.map((x) => x.part.row!));
  }
  const edits = {} as Record<Split, { a: { tree_sha256: string }; b: { tree_sha256: string } }[]>;
  // the order sets make used: test, then dev, then train
  for (const split of ['test', 'dev', 'train'] as const) {
    const fileSha256 = fileHashes[`${split}/create.jsonl`];
    if (!fileSha256) throw new Error(`The hashes file has no line for ${split}/create.jsonl.`);
    const planned = planEdits({
      split,
      seed: SEEDS[split].edit,
      count: split === 'train' ? COUNTS.train.edit : COUNTS.holdout.edit,
      // planPair reads a source's tree, ids, request and code, never its labels
      sources: creates[split] as unknown as readonly Row[],
      fileSha256,
      ledger,
      generator,
    });
    edits[split] = planned.pairs.map((p) => p.pair!);
  }
  const trees = Object.fromEntries(SPLITS.map((split) => [split, treesOf(creates[split], edits[split])])) as Record<Split, Set<string>>;
  return { ledger, train: creates.train, trees };
}

/** Problems between the replay and the set's manifest (each split's tree count and the sha256 of its sorted tree hashes). */
export function replayProblems(replay: Replay, manifest: { trees: Record<Split, { unique: number; sha256: string }> }): string[] {
  const problems: string[] = [];
  for (const split of SPLITS) {
    const want = manifest.trees[split];
    const got = replay.trees[split];
    if (!want) problems.push(`The manifest has no tree record for ${split}.`);
    else if (want.unique !== got.size || want.sha256 !== sortedHashes(got)) problems.push(`The replayed ${split} trees differ from the manifest (${got.size} against ${want.unique}).`);
  }
  return problems;
}

/** How many v1 training parts have each (family, feature), and how many more each needs to reach `target`. */
export function needsOf(train: readonly PlannedRow[], target: number): { before: Record<string, number>; needs: Map<string, number> } {
  const before: Record<string, number> = {};
  for (const row of train) for (const key of keysOf(row)) before[key] = (before[key] ?? 0) + 1;
  const needs = new Map<string, number>();
  for (const [key, n] of Object.entries(before)) if (n < target) needs.set(key, target - n);
  return { before: sorted(before), needs };
}

export type ExtensionPlan = { parts: PlannedPart[]; tried: number; skipped: Record<string, number>; short: Record<string, number> };

/**
 * Picks extra training parts in index order from `seed`: a part is taken only when one of its (family, feature)
 * keys is still short, it passes every rule of a training part (judge, against every tree in the ledger), and it is
 * not already in train. Every key it has counts down. Stops when nothing is short or at `limit` indices.
 */
export function pickExtension(opts: { seed: number; needs: Map<string, number>; ledger: Ledger; generator: Source; limit: number }): ExtensionPlan {
  const needs = new Map(opts.needs);
  const piece: Piece = { split: 'train', tier: 'train', seed: opts.seed, count: Number.POSITIVE_INFINITY, families: FAMILY_SPLIT.train };
  const taken = new Map<string, number>();
  const parts: PlannedPart[] = [];
  const skipped: Record<string, number> = {};
  const skip = (reason: string) => (skipped[reason] = (skipped[reason] ?? 0) + 1);
  const short = () => [...needs.values()].some((n) => n > 0);
  let index = 0;
  for (; short() && index < opts.limit; index++) {
    // the same tree plan() makes, looked at first so parts that are not needed cost no request or code
    const tree = sampleTree(new Rng(opts.seed).child(index));
    if (!piece.families.includes(tree.family)) {
      skip(REASONS.family);
      continue;
    }
    const keys = keysOf({ family: tree.family, tree });
    if (!keys.some((key) => (needs.get(key) ?? 0) > 0)) {
      skip(NOT_NEEDED);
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
    opts.ledger.add('train', part.row.tree, part.row.tree_sha256);
    parts.push(part);
    for (const key of keys) if (needs.has(key)) needs.set(key, needs.get(key)! - 1);
  }
  const left = Object.fromEntries([...needs].filter(([, n]) => n > 0));
  return { parts, tried: index, skipped: sorted(skipped), short: sorted(left) };
}

export type ExtendOptions = {
  sets: string;
  hashes: string;
  out: string;
  seed: number;
  target: number;
  workers: number;
  generator: Source;
  limit?: number;
  progress?: (line: string) => void;
};

export type ExtensionRow = Row & { split: 'train'; tier: 'train'; held_out_pair: null; extension: string };

export type ExtendManifest = {
  set: string;
  base: { set: string; manifest_sha256: string; replay: 'matches the manifest for train, dev and test' };
  generator: Source;
  compiler: { wasm_sha256: string };
  seed: number;
  target: number;
  rules: string[];
  before: Record<string, number>;
  added: Record<string, number>;
  after: Record<string, number>;
  short: Record<string, number>;
  families: Record<string, number>;
  tried: number;
  skipped: Record<string, number>;
  rows: number;
  files: Record<string, { rows: number; bytes: number; sha256: string }>;
};

export const EXT_RULES = [
  'Training families only, picked in index order from the extension seed; a part is taken only when one of its (family, feature) pairs is short of the target.',
  'No held-out feature pair; no tree already in train; no tree in, or within 0.5 mm of a tree of, dev or test (parts and both sides of every edit pair).',
  'Dev and test trees come from an in-memory replay of the v1 plan, checked against the manifest; no dev or test file is opened.',
  'Every part compiled with the pinned build, passed every print check, and its size block and stated sizes matched; a part that fails three times is left out and counted.',
];

/** Writes train/create.jsonl, manifest.json and sets.sha256 into `out`. */
export async function extendSets(opts: ExtendOptions): Promise<ExtendManifest> {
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

  const { before, needs } = needsOf(replay.train, opts.target);
  say(`${needs.size} (family, feature) pairs are short of ${opts.target}`);
  const picked = pickExtension({ seed: opts.seed, needs, ledger: replay.ledger, generator: opts.generator, limit: opts.limit ?? 5_000_000 });
  say(`picked ${picked.parts.length} parts from ${picked.tried} indices`);

  const failed: string[] = [];
  const labelled = await pool(
    picked.parts,
    opts.workers,
    async (part): Promise<ExtensionRow | null> => {
      for (let attempt = 1; attempt <= TRIES; attempt++) {
        const row = (await label(part)).row!;
        const l = row.labels;
        if (l.compile.ok && l.checks?.ok && l.params_ok && l.facts_ok) {
          const { id, ...rest } = row;
          return { id, split: 'train', tier: 'train', held_out_pair: null, ...rest, extension: EXT_VERSION };
        }
      }
      failed.push(part.row!.id);
      return null;
    },
    (n) => n % 200 === 0 && say(`labelled ${n} / ${picked.parts.length}`),
  );
  const rows = labelled.filter((row): row is ExtensionRow => row !== null);

  const added: Record<string, number> = {};
  for (const row of rows) for (const key of keysOf(row)) added[key] = (added[key] ?? 0) + 1;
  const after: Record<string, number> = { ...before };
  for (const [key, n] of Object.entries(added)) after[key] = (after[key] ?? 0) + n;
  const families: Record<string, number> = {};
  for (const row of rows) families[row.family] = (families[row.family] ?? 0) + 1;
  const short: Record<string, number> = {};
  for (const key of needs.keys()) if ((after[key] ?? 0) < opts.target) short[key] = opts.target - (after[key] ?? 0);

  const text = rows.map((row) => `${JSON.stringify(row)}\n`).join('');
  const file = join(opts.out, 'train', 'create.jsonl');
  mkdirSync(dirname(file), { recursive: true });
  writeFileSync(file, text);
  const files = { 'train/create.jsonl': { rows: rows.length, bytes: Buffer.byteLength(text), sha256: sha256(text) } };
  const skipped = { ...picked.skipped, ...(failed.length ? { [FAILED]: failed.length } : {}) };
  const manifest: ExtendManifest = {
    set: EXT_VERSION,
    base: { set: base.set, manifest_sha256: fileHashes['manifest.json']!, replay: 'matches the manifest for train, dev and test' },
    generator: opts.generator,
    compiler: { wasm_sha256: wasm },
    seed: opts.seed,
    target: opts.target,
    rules: EXT_RULES,
    before,
    added: sorted(added),
    after: sorted(after),
    short: sorted(short),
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
