import { mkdirSync, mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';
import { sampleTree } from '../src/families/index.ts';
import { modelOf } from '../src/part.ts';
import { Rng } from '../src/rng.ts';
import { FAMILY_SPLIT } from '../src/splits/design.ts';
import { validate } from '../src/validate.ts';
import { REPO } from '../src/git.ts';
import { composeEveryday, typo } from '../src/voice.ts';
import { parseWordingOptions, refuseTest, UsageError } from '../src/wording.ts';

/** Valid training-family trees from a fixed seed. */
function trees(n: number) {
  const out = [];
  for (let i = 0; out.length < n; i++) {
    const tree = sampleTree(new Rng(4242).child(i));
    if (FAMILY_SPLIT.train.includes(tree.family) && !validate(tree).length) out.push(tree);
  }
  return out;
}

const HELD = ['help me make', 'would like', 'could i have', 'gimme', ' ty', ' cheers', 'approx', 'for my robot', 'for a bookcase', 'for the skirting board', 'for jewellery', 'for a drone frame', 'for a dog lead', 'for a synth', 'for figures', 'for the van', 'for my standing desk', 'for makeup brushes', 'for the camera bag'];

describe('everyday wording', () => {
  const sample = trees(1500);
  const said = sample.map((tree, i) => ({ tree, ...composeEveryday(tree, modelOf(tree), new Rng(107).child(i)) }));

  it('is the same every time for the same generator', () => {
    const tree = sample[0]!;
    expect(composeEveryday(tree, modelOf(tree), new Rng(9).child(3))).toEqual(composeEveryday(tree, modelOf(tree), new Rng(9).child(3)));
  });

  it('never ends with a full stop and never uses a held-back piece in training wording', () => {
    for (const s of said) {
      expect(s.request.endsWith('.')).toBe(false);
      for (const piece of HELD) expect(s.request.toLowerCase().includes(piece) && !s.request.toLowerCase().includes(`${piece}e`)).toBe(false);
    }
  });

  it('uses every kind of change somewhere', () => {
    const kinds = new Set(said.flatMap((s) => s.changes));
    for (const kind of ['cm', 'short', 'purpose', 'about', 'radius', 'screw', 'typo']) expect(kinds.has(kind)).toBe(true);
  });

  it('says a screw size only for a clearance hole the request states, and a radius as half the stated diameter', () => {
    const screws = { 3: 3.5, 4: 4.5, 5: 5.5, 6: 6.5, 8: 9 } as Record<number, number>;
    for (const s of said) {
      for (const m of s.request.matchAll(/\bM(\d+) screws?/g)) {
        expect(s.facts.some((f) => f.key.endsWith('_d') && f.value === screws[Number(m[1])])).toBe(true);
      }
      const r = /radius ([\d.]+) ?mm|([\d.]+) ?mm radius/.exec(s.request);
      if (r) expect(s.facts.some((f) => f.key === 'diameter' && f.value === 2 * Number(r[1] ?? r[2]))).toBe(true);
    }
  });

  it('states every number it gives as a fact, in mm, cm, as a radius or as a count', () => {
    for (const s of said) {
      const values = new Set(s.facts.flatMap((f) => [f.value, f.value / 10, f.value / 2]));
      // numbers that are not facts: screw sizes (M4), battery and bit names, and sizes a request says without a fact
      const text = s.request.replace(/\bM\d+\b/g, '').replace(/\b(AAA|AA|18650|6\.35)\b/g, '');
      for (const m of text.matchAll(/(?<![\w.])(\d+(?:\.\d+)?)(?= ?(mm|cm)\b)/g)) {
        const v = Number(m[1]);
        if (!values.has(v)) {
          // a few phrases give a size with no fact of its own (a slot's width in "8 x 4 mm slot"); allow only those
          expect(/slot|apart|spacing|pattern|across/.test(s.request)).toBe(true);
        }
      }
    }
  });

  it('makes a typo by swapping two letters inside a word, never in a number or unit', () => {
    const text = 'need a mounting plate, 80 mm wide and 4.5 mm thick, with four holes';
    for (let i = 0; i < 200; i++) {
      const t = typo(text, new Rng(i));
      expect(t.length).toBe(text.length);
      expect(t.match(/[\d.]+/g)).toEqual(text.match(/[\d.]+/g));
      expect(t.match(/\b(mm|cm)\b/g)).toEqual(text.match(/\b(mm|cm)\b/g));
      expect([...t].sort().join('')).toBe([...text].sort().join(''));
    }
  });
});

describe('wording command', () => {
  it('refuses a test split path before opening it', () => {
    const dir = mkdtempSync(join(tmpdir(), 'w-'));
    mkdirSync(join(dir, 'train'));
    mkdirSync(join(dir, 'test'));
    expect(() => refuseTest(join(dir, 'test', 'create.jsonl'))).toThrow(UsageError);
    expect(() => refuseTest(join(dir, 'train', 'create.jsonl'))).not.toThrow();
  });

  it('checks its options', () => {
    expect(() => parseWordingOptions(['--out', 'data/wording/x/rows.jsonl'], REPO)).toThrow('--in is needed');
    expect(() => parseWordingOptions(['--in', 'a.jsonl', '--out', 'data/wording/x/rows.jsonl', '--share', '2'], REPO)).toThrow('--share');
    expect(() => parseWordingOptions(['--in', 'a.jsonl', '--out', 'data/wording/x/rows.jsonl', '--pieces', 'all'], REPO)).toThrow('--pieces');
    expect(() => parseWordingOptions(['--in', 'a.jsonl', '--out', 'data/wording/x/rows.jsonl', '--bogus', '1'], REPO)).toThrow('Unknown option');
  });
});
