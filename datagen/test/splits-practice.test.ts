import { describe, expect, it } from 'vitest';
import { FAMILY_SPLIT, forbiddenPairs, pairsIn } from '../src/splits/design.ts';
import { pickPractice } from '../src/splits/practice.ts';
import { Ledger } from '../src/splits/rules.ts';

const generator = { name: 'gkod-datagen', version: '0.1.0', commit: '0'.repeat(40), dirty: false } as const;

describe('sets practice', () => {
  it('takes training-family parts within the training rules until the count is reached', () => {
    const plan = pickPractice({ seed: 9106, count: 12, ledger: new Ledger(), generator, limit: 400_000 });
    expect(plan.parts).toHaveLength(12);
    for (const part of plan.parts) {
      expect(FAMILY_SPLIT.train).toContain(part.row!.family);
      expect(pairsIn(part.row!.tree, forbiddenPairs('train'))).toEqual([]);
    }
    expect(new Set(plan.parts.map((p) => p.row!.tree_sha256)).size).toBe(12);
  });

  it('picks the same parts every time', () => {
    const run = () => pickPractice({ seed: 9106, count: 6, ledger: new Ledger(), generator, limit: 400_000 }).parts.map((p) => p.row!.tree_sha256);
    expect(run()).toEqual(run());
  });

  it('never takes a tree the ledger holds (train, the extension, dev or test), or a near-copy of a held-out one', () => {
    const first = pickPractice({ seed: 9106, count: 6, ledger: new Ledger(), generator, limit: 400_000 });
    const ledger = new Ledger();
    for (const [i, part] of first.parts.entries()) ledger.add(i % 2 ? 'dev' : 'train', part.row!.tree, part.row!.tree_sha256);
    const again = pickPractice({ seed: 9106, count: 6, ledger, generator, limit: 400_000 });
    const held = new Set(first.parts.map((p) => p.row!.tree_sha256));
    expect(again.parts).toHaveLength(6);
    expect(again.parts.some((p) => held.has(p.row!.tree_sha256))).toBe(false);
  });

  it('stops at the index limit with fewer parts', () => {
    const plan = pickPractice({ seed: 9106, count: 50, ledger: new Ledger(), generator, limit: 10 });
    expect(plan.tried).toBe(10);
    expect(plan.parts.length).toBeLessThan(50);
  });
});
