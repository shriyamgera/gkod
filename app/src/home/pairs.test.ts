import { describe, expect, it } from 'vitest';
import saved from '../compare/saved-answers.json';
import { pairs, statusOf } from './pairs';

// The six pairs come from scripts/saved-pairs.mjs, which compiled and checked each saved answer with the site's own
// compiler and checks. These tests hold the page's words to those measurements.
describe('home page pairs', () => {
  it('has the six saved practice requests, the wall shelf first, each with its request word for word', () => {
    expect(pairs).toHaveLength(6);
    expect(pairs[0]!.chip).toBe('Wall shelf');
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
    expect(byChip).toEqual({
      'Wall shelf': { ok: false, title: 'Not ready to print', detail: 'A floating box and loose pegs, not a shelf' },
      'Dial knob': { ok: false, title: 'Didn’t compile', detail: 'The code has an error' },
      'Cable tray': { ok: false, title: 'Not ready to print', detail: 'Twice the length asked for' },
      'Pen cup': { ok: false, title: 'Wrong part', detail: 'A solid oval, no cup' },
      Hook: { ok: false, title: 'Didn’t compile', detail: 'The code has an error' },
      Spacer: { ok: false, title: 'No part', detail: 'The code makes no solid shape' },
    });
  });
});
