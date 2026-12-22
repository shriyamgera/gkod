import { describe, expect, it } from 'vitest';
import file from './saved-answers.json';
import { chipLabel, findSaved, savedComparisons, suggestedRequests } from './saved';

describe('saved comparisons', () => {
  it('are a few practice requests, each with both browser answers', () => {
    expect(savedComparisons.length).toBeGreaterThanOrEqual(4);
    expect(savedComparisons.length).toBeLessThanOrEqual(6);
    expect(file.saved.every((row) => row.split === 'practice')).toBe(true);
    for (const row of savedComparisons) {
      expect(row.answers.base.text.length).toBeGreaterThan(0);
      expect(row.answers.trained.code).not.toBeNull();
      // the request words only: the page adds "Make this part: " as every engine does
      expect(row.request.startsWith('Make this part')).toBe(false);
    }
  });

  it('came from the 8-bit browser copies the screen downloads', () => {
    expect(file.base.model).toBe('ml/models/qwen-base-onnx-int8');
    expect(file.trained.model).toBe('ml/models/gkod-run1-s699-onnx-int8');
    expect(file.decoding).toMatch(/^greedy, up to 1024 new tokens/);
  });

  it('are offered as the suggested requests, and found by their words', () => {
    expect(suggestedRequests).toEqual(savedComparisons.map((row) => row.request));
    const first = savedComparisons[0]!;
    expect(findSaved(` ${first.request} `)?.id).toBe(first.id);
    expect(findSaved('a 20 mm cube')).toBeUndefined();
  });
});

describe('chipLabel', () => {
  it('names the part in a few words', () => {
    expect(chipLabel('A wall shelf, 110mm wide and 61mm deep')).toBe('A wall shelf');
    expect(chipLabel('Design a dial knob for a 4 mm shaft, with a notched grip')).toBe('Design a dial knob for a 4 mm shaft');
    expect(chipLabel('a very long request with no comma at all that goes on and on')).toBe('A very long request with no comma at all…');
  });
});
