import { describe, expect, it } from 'vitest';
import saved from '../compare/saved-answers.json';
import { beforeCounts, codeExcerpt, pairs, statusOf } from './pairs';

// The six pairs come from scripts/saved-pairs.mjs, which compiled and checked each saved answer with the site's own
// compiler and checks. These tests hold the page's words to those measurements.
describe('home page pairs', () => {
  it('has the six saved practice requests, the dial knob first, each with its request word for word', () => {
    expect(pairs).toHaveLength(6);
    expect(pairs[0]!.chip).toBe('Dial knob');
    const practice = saved.saved.filter((row) => row.split === 'practice');
    expect(new Set(pairs.map((p) => p.id))).toEqual(new Set(practice.map((row) => row.id)));
    for (const pair of pairs) expect(pair.request).toBe(practice.find((row) => row.id === pair.id)!.request);
  });

  it('shows every fine-tuned answer ready to print, with its picture and alt text', () => {
    for (const pair of pairs) {
      expect(pair.trained.measured.status).toBe('ready');
      expect(pair.trained.measured.checks).toMatchObject({ passed: 4, total: 4 });
      expect(pair.trained.picture).toBeTruthy();
      expect(pair.trained.alt.length).toBeGreaterThan(10);
      expect(statusOf(pair.trained).title).toBe('Ready to print');
    }
  });

  it('gives a picture and alt text to every untrained answer that made a part, and none to the rest', () => {
    for (const pair of pairs) {
      const made = pair.base.measured.size !== null;
      expect(Boolean(pair.base.picture)).toBe(made);
      expect(pair.base.alt.length > 0).toBe(made);
    }
  });

  it('says what each untrained answer came to', () => {
    const byChip = Object.fromEntries(pairs.map((p) => [p.chip, statusOf(p.base)]));
    expect(byChip['Dial knob']).toEqual({ tone: 'no', title: 'Didn’t compile', detail: 'Line 9: variable "chamfer" not specified as parameter' });
    expect(byChip['Hook']!.title).toBe('Didn’t compile');
    expect(byChip['Spacer']!.title).toBe('No part');
    expect(byChip['Wall shelf']).toEqual({ tone: 'no', title: '2 of 4 checks', detail: '168 × 73 × 115 mm; doesn’t sit flat, would sag' });
    expect(byChip['Cable tray']).toEqual({ tone: 'no', title: '3 of 4 checks', detail: '21 × 212.4 × 15.4 mm; would sag' });
    expect(byChip['Pen cup']).toMatchObject({ tone: 'warn', title: 'Prints, wrong part' });
    expect(beforeCounts()).toEqual({ noPart: 3, wrong: 3, afterReady: 6, total: 6 });
  });

  it('shows the lines around a compile error, the bad one marked', () => {
    const code = Array.from({ length: 30 }, (_, i) => `line ${i + 1}`).join('\n');
    const rows = codeExcerpt(code, 9);
    expect(rows.map((r) => r.n)).toEqual([5, 6, 7, 8, 9, 10, 11, 12, 13, 14]);
    expect(rows.filter((r) => r.bad).map((r) => r.n)).toEqual([9]);
    expect(codeExcerpt(code, 29).at(-1)!.n).toBe(30);
    expect(codeExcerpt(code, null)[0]!.n).toBe(1);
  });
});
