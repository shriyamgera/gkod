import { describe, expect, it } from 'vitest';
import { plan, type Row } from '../src/run.ts';
import { FAMILY_SPLIT, forbiddenPairs, pairsIn } from '../src/splits/design.ts';
import { EDITS_QUOTAS, EDITS_SEEDS, type EditSource, pickEdits, practiceSources, SEVERAL } from '../src/splits/editset.ts';
import { Ledger } from '../src/splits/rules.ts';

const generator = { name: 'gkod-datagen', version: '0.1.0', commit: '0'.repeat(40), dirty: false } as const;

// parts made once for every test here: planning is slow on a busy machine
const made: Row[] = [];
for (let i = 0; made.filter((row) => row.tree.features.length >= SEVERAL).length < 12 && i < 3000; i++) {
  const row = plan(9107, i, generator).row as Row | undefined;
  if (row && FAMILY_SPLIT.train.includes(row.family) && !pairsIn(row.tree, forbiddenPairs('train')).length) made.push(row);
}
const several: EditSource[] = made.filter((row) => row.tree.features.length >= SEVERAL).map((row, i) => ({ row, fileSha256: i % 2 ? 'one' : 'two' }));
const quotas = { size: 3, count: 2, remove: 4 };
const pick = (ledger = new Ledger(), limit = 5000) => pickEdits({ seed: 9107, quotas, sources: several, ledger, generator, limit });

describe('sets edits', () => {
  it('gives each kind its count, from parts with several features, within the training rules', () => {
    const set = pick();
    expect(set.short).toEqual({});
    const kinds = set.pairs.map((p) => p.pair!.op.kind);
    for (const [kind, n] of Object.entries(quotas)) expect(kinds.filter((k) => k === kind)).toHaveLength(n);
    expect(kinds).toHaveLength(9);
    for (const { pair } of set.pairs) {
      expect(pair!.a.tree.features.length).toBeGreaterThanOrEqual(SEVERAL);
      expect(pairsIn(pair!.b.tree, forbiddenPairs('train'))).toEqual([]);
    }
  });

  it('says which file each edited part came from', () => {
    const files = new Map(several.map((s) => [s.row.id, s.fileSha256]));
    for (const { pair } of pick().pairs) expect(pair!.source.file_sha256).toBe(files.get(pair!.source.id));
  });

  it('picks the same edits every time', () => {
    const run = () => pick().pairs.map((p) => `${p.pair!.id} ${p.pair!.b.tree_sha256}`);
    expect(run()).toEqual(run());
  });

  it('never gives a part that was made before, in any split, and no part twice', () => {
    const first = pick().pairs.map((p) => p.pair!);
    const ledger = new Ledger();
    for (const [i, pair] of first.entries()) ledger.add(i % 2 ? 'dev' : 'train', pair.b.tree, pair.b.tree_sha256);
    const held = new Set(first.map((pair) => pair.b.tree_sha256));
    const again = pick(ledger).pairs.map((p) => p.pair!.b.tree_sha256);
    expect(again.length).toBeGreaterThan(0);
    expect(again.some((hash) => held.has(hash))).toBe(false);
    expect(new Set(again).size).toBe(again.length);
  });

  it('says what is still short at the index limit', () => {
    const set = pick(new Ledger(), 2);
    expect(set.tried).toBe(2);
    expect(Object.values(set.short).reduce((a, b) => a + b, 0) + set.pairs.length).toBe(9);
  });

  it('practises on every part with several features and as many of the others', () => {
    const rows = practiceSources(made);
    const many = rows.filter((row) => row.tree.features.length >= SEVERAL).length;
    expect(many).toBe(several.length);
    expect(rows).toHaveLength(Math.min(2 * many, many + made.length - several.length));
  });

  it('has its own seeds, and a count for every kind of edit', () => {
    expect(new Set([101, 102, 105, 106, 107, 201, 202, 203, 204, 301, 302, 303, 304, EDITS_SEEDS.train, EDITS_SEEDS.practice]).size).toBe(15);
    const total = (counts: object) => Object.values(counts).reduce((a: number, b: number) => a + b, 0);
    expect([total(EDITS_QUOTAS.train), total(EDITS_QUOTAS.practice)]).toEqual([2400, 400]);
  });
});
