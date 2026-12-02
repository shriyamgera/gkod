import { describe, expect, it } from 'vitest';
import { compileScad } from '../../tools/src/compile.ts';
import { sizeNames } from '../src/plan.ts';
import { plan } from '../src/run.ts';
import { snap, treeCode } from '../src/treecode.ts';

const generator = { name: 'gkod-datagen', version: '0.1.0', commit: '0'.repeat(40), dirty: false } as const;

function part(index = 0) {
  for (let i = index; i < index + 200; i++) {
    const p = plan(9108, i, generator);
    if (p.row) return p.row;
  }
  throw new Error('no part');
}

const valueOf = (code: string, name: string) => Number(new RegExp(`^${name} = (-?[\\d.]+);`, 'm').exec(code)![1]);

describe('tree-code', () => {
  it('snaps a value to its step inside its limits', () => {
    expect(snap(80.4, 1, 50, 160)).toBe(80);
    expect(snap(2.33, 0.2, 1.6, 3)).toBe(2.4);
    expect(snap(500, 1, 50, 160)).toBe(160);
    expect(snap(-3, 0.5, 1, 9)).toBe(1);
  });

  it('puts the values into the tree by name and writes generator code with the new values', async () => {
    const row = part();
    const names = sizeNames(row.code);
    const first = names[0]!;
    const want = valueOf(row.code, first) + 2;
    const out = treeCode({ id: 'a', tree: row.tree, values: { [first]: want, not_a_size: 3 }, title: 'Made by ML' });
    expect(out.ok).toBe(true);
    if (!out.ok) return;
    expect(out.used).toEqual([first]);
    expect(out.unused).toEqual(['not_a_size']);
    expect(out.code.split('\n')[0]).toBe('// Made by ML');
    expect(valueOf(out.code, first)).toBe(want);
    expect(sizeNames(out.code)).toEqual(names);
    const compiled = await compileScad(out.code);
    expect(compiled.ok).toBe(true);
  }, 30_000);

  it('gives the generator\'s reasons when the values break its rules', () => {
    const row = part();
    const values = Object.fromEntries(sizeNames(row.code).map((name) => [name, 0.0001]));
    const out = treeCode({ id: 'b', tree: row.tree, values, title: 'x' });
    // every size at its lowest limit is either still valid or refused with reasons, never a crash
    if (!out.ok) expect(out.reasons.length).toBeGreaterThan(0);
  });

  it('leaves the template tree it was given unchanged', () => {
    const row = part();
    const before = JSON.stringify(row.tree);
    treeCode({ id: 'c', tree: row.tree, values: { [sizeNames(row.code)[0]!]: 1 }, title: 'x' });
    expect(JSON.stringify(row.tree)).toBe(before);
  });
});
