import { describe, expect, it } from 'vitest';
import { planLines, sizeNames, withPlan } from '../src/plan.ts';
import { planned, proveSame } from '../src/plans.ts';
import { plan } from '../src/run.ts';

const generator = { name: 'gkod-datagen', version: '0.1.0', commit: '0'.repeat(40), dirty: false } as const;

/** Parts the generator makes, as train rows. */
function parts(count: number, seed = 9107) {
  const out = [];
  for (let index = 0; out.length < count && index < 500; index++) {
    const p = plan(seed, index, generator);
    if (p.row) out.push({ ...p.row, split: 'train' });
  }
  return out;
}

describe('plan-first answers', () => {
  it('name only modules the code defines, in the order add then cut, and the sizes the request leaves open', () => {
    for (const row of parts(40)) {
      const lines = planLines(row.tree, row.code, row.facts);
      expect(lines).toHaveLength(2);
      expect(lines[0]).toMatch(/^Plan: make [\w(), ]+(; add [\w(), and]+)?(; cut [\w(), and]+)?\.$/);
      for (const m of lines[0]!.matchAll(/(\w+)\(\)/g)) expect(row.code).toContain(`module ${m[1]}(`);
      const open = lines[1]!.replace(/^Sizes the request leaves open: /, '').replace(/\.$/, '');
      const stated = new Set(row.facts.map((f) => f.key));
      const names = sizeNames(row.code);
      if (open !== 'none') for (const name of open.split(', ')) expect(names.includes(name) && !stated.has(name)).toBe(true);
      else expect(names.every((n) => stated.has(n) || (n === 'divider_count' && stated.has('compartment_count')))).toBe(true);
    }
  });

  it('sit under the title line with a blank line before the first caption, and change nothing else', () => {
    const row = parts(1)[0]!;
    const code = withPlan(row.code, ['Plan: make plate().', 'Sizes the request leaves open: none.']);
    const lines = code.split('\n');
    expect(lines[0]).toBe(row.code.split('\n')[0]);
    expect(lines.slice(1, 3)).toEqual(['// Plan: make plate().', '// Sizes the request leaves open: none.']);
    expect(lines[3]).toBe('');
    expect(lines.filter((_, i) => i < 1 || i > 2).join('\n')).toBe(row.code);
    expect(() => withPlan('cube(1);', ['x'])).toThrow(/title line/);
  });

  it('read the named sizes and stop at the hidden values', () => {
    expect(sizeNames('// T\n\n// W (mm)\nwidth = 80; // [50:1:160]\nn = 3; // [1:1:5]\n/* [Hidden] */\n$fn = 48;\nk = 2; // [1:1:3]\n')).toEqual(['width', 'n']);
  });

  it('compile to the same part, byte for byte, with the same named sizes', async () => {
    for (const row of parts(3)) {
      const p = planned(row);
      expect(await proveSame(row, p.code)).toBe(row.labels?.stl_sha256 ?? (await proveSame(row, p.code)));
    }
    const row = parts(1)[0]!;
    await expect(proveSame(row, row.code.replace(/= (\d+);/, (_, n) => `= ${Number(n) + 1};`))).rejects.toThrow(/changes the part|changes the named sizes/);
  }, 60_000);
});
