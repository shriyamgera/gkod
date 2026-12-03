import { describe, expect, it } from 'vitest';
import { sizeNames } from '../src/plan.ts';
import { plan } from '../src/run.ts';
import { bodied, proveBody, proveFlat, sketched, takePlan } from '../src/steps.ts';
import { stepTurns } from '../src/stepwords.ts';

const generator = { name: 'gkod-datagen', version: '0.1.0', commit: '0'.repeat(40), dirty: false } as const;

type Row = NonNullable<ReturnType<typeof row>>;
let found: Row[] | undefined;

/** One part of each body the generator's training families have, as train rows. Planned once: it takes a second or more. */
function parts(): Row[] {
  if (found) return found;
  const out = new Map<string, Row>();
  for (let index = 0; index < 1500 && out.size < KINDS.size; index++) {
    const r = row(9109, index);
    if (r && KINDS.has(r.tree.body.kind) && !out.has(r.tree.body.kind)) out.set(r.tree.body.kind, r);
  }
  return (found = [...out.values()]);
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

  it('come before the main body in the three-step plan', () => {
    const { user, next } = stepTurns('body', 'A box');
    expect(user).toMatch(/Build it in three steps\.\nStep 1: /);
    expect(next.map((words) => words.slice(0, 7))).toEqual(['Step 2:', 'Step 3:']);
    expect(takePlan(['--in', 'a', '--plan', 'body', '--out', 'b'])).toEqual({ plan: 'body', rest: ['--in', 'a', '--out', 'b'] });
    expect(takePlan(['--in', 'a'])).toEqual({ plan: 'sketch', rest: ['--in', 'a'] });
    expect(() => takePlan(['--plan', 'nope'])).toThrow(/--plan takes/);
  });
});

describe('main bodies', () => {
  it('are the part without its features, with its own sizes and modules', async () => {
    for (const r of parts()) {
      const code = bodied(r);
      expect(sizeNames(r.code)).toEqual(expect.arrayContaining(sizeNames(code)));
      expect(sizeNames(code)).toEqual(expect.arrayContaining(sizeNames(sketched(r))));
      const { size } = await proveBody(r.id, code);
      expect(size[2]).toBeGreaterThanOrEqual(1);
    }
  }, 60_000);

  it('are the whole part when it has no features of its own, and less than it when it has some', () => {
    // a channel's lips and a knob's flat are drawn in the body's outline, so they come with the body
    const IN_BODY = new Set(['lips', 'flat']);
    let plain = 0;
    let featured = 0;
    for (let index = 0; index < 300; index++) {
      const r = row(9110, index);
      if (!r || !KINDS.has(r.tree.body.kind)) continue;
      const own = bodied(r).replace(': main body\n', '\n');
      if (r.tree.features.some((feature) => !IN_BODY.has(feature.kind))) {
        featured++;
        expect(own.length).toBeLessThan(r.code.length);
      } else {
        plain++;
        expect(own).toBe(r.code);
      }
    }
    expect(plain).toBeGreaterThan(0);
    expect(featured).toBeGreaterThan(0);
  });

  it('are refused when a size or a module is not the part\'s own, or a check fails', async () => {
    const r = parts().find((p) => p.tree.body.kind === 'plate')!;
    expect(() => bodied({ ...r, code: r.code.replace(/^thickness = ([\d.]+);/m, (_, n) => `thickness = ${Number(n) + 1};`) })).toThrow(/does not have/);
    expect(() => bodied({ ...r, code: r.code.replace('module outline() {\n', 'module outline() {\n  circle(d = 1);\n') })).toThrow(/a module the part does not have/);
    await expect(proveBody('x', 'translate([0, 0, 5]) sphere(d = 10);')).rejects.toThrow(/fails/);
  }, 30_000);
});
