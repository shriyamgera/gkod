import { describe, expect, it } from 'vitest';
import { sizeNames } from '../src/plan.ts';
import { plan } from '../src/run.ts';
import { proveFlat, sketched } from '../src/steps.ts';
import { stepTurns } from '../src/stepwords.ts';

const generator = { name: 'gkod-datagen', version: '0.1.0', commit: '0'.repeat(40), dirty: false } as const;

/** One part of each body the generator's training families have, as train rows. */
function parts(seed = 9109) {
  const out = new Map<string, ReturnType<typeof row>>();
  for (let index = 0; index < 1500; index++) {
    const r = row(seed, index);
    if (r && KINDS.has(r.tree.body.kind) && !out.has(r.tree.body.kind)) out.set(r.tree.body.kind, r);
  }
  return [...out.values()].map((r) => r!);
}

const KINDS = new Set(['plate', 'box', 'angle', 'channel', 'round', 'hook', 'knob', 'clip', 'sleeve', 'cup']);

function row(seed: number, index: number) {
  const p = plan(seed, index, generator);
  return p.row ? { ...p.row, split: 'train' } : null;
}

describe('flat sketches', () => {
  it('have only sizes of the part, with its own lines, for every body in the training families', () => {
    const all = parts();
    expect(all.length).toBe(KINDS.size);
    for (const r of all) {
      const code = sketched(r);
      const names = sizeNames(code);
      expect(names.length).toBeGreaterThan(0);
      expect(sizeNames(r.code)).toEqual(expect.arrayContaining(names));
      expect(code.split('\n')[0]).toBe(`${r.code.split('\n')[0]}: flat outline`);
      expect(code).toMatch(/\nlinear_extrude\(1\) (outline|profile)\(\);\n$/);
    }
  });

  it('compile to one flat shape 1 mm high', async () => {
    for (const r of parts()) {
      const { stl, size } = await proveFlat(r.id, sketched(r));
      expect(stl).toMatch(/^[0-9a-f]{64}$/);
      expect(size[2]).toBeCloseTo(1, 3);
    }
    await expect(proveFlat('x', 'cube([10, 10, 3]);')).rejects.toThrow(/3 mm high/);
    await expect(proveFlat('x', 'cube([10, 10, 1]')).rejects.toThrow(/did not compile/);
  }, 60_000);

  it('are refused when a size or the outline is not the part\'s own', () => {
    const r = parts().find((p) => p.tree.body.kind === 'plate')!;
    expect(() => sketched({ ...r, code: r.code.replace(/^width = (\d+);/m, (_, n) => `width = ${Number(n) + 1};`) })).toThrow(/does not have/);
    expect(() => sketched({ ...r, code: r.code.replace('module outline() {\n', 'module outline() {\n  circle(d = 1);\n') })).toThrow(/not the part's own/);
    expect(() => sketched({ ...r, code: 'cube(1);\n' })).toThrow(/title line/);
  });

  it('are asked for in the site\'s own words, with the second step in its own turn', () => {
    const { user, next } = stepTurns('sketch', ' A box ');
    expect(user.startsWith('Make this part: A box\n\nBuild it in two steps.\nStep 1: ')).toBe(true);
    expect(next).toHaveLength(1);
    expect(next[0]).toMatch(/^Step 2: write the whole part/);
  });
});
