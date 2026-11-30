import { describe, expect, it } from 'vitest';
import { countSizes, examples, findExample, modelExamples } from './index';

describe('examples', () => {
  it('has unique ids', () => {
    const ids = examples.map((example) => example.id);
    expect(new Set(ids).size).toBe(ids.length);
  });

  it('finds an example by id', () => {
    expect(findExample('wall_hook')?.name).toBe('Wall hook');
    expect(findExample('nope')).toBeUndefined();
  });

  const parts = examples.filter((example) => example.id !== 'test_cube');

  it.each(parts)('$id has 4 to 7 named sizes and avoids slow or unsupported calls', ({ source }) => {
    const sizes = countSizes(source);
    expect(sizes).toBeGreaterThanOrEqual(4);
    expect(sizes).toBeLessThanOrEqual(7);
    expect(source).not.toMatch(/\b(minkowski|text)\s*\(/);
  });

  it('has a 20 mm test cube with one named size and no text', () => {
    const cube = findExample('test_cube');
    expect(cube?.name).toBe('Test cube');
    expect(countSizes(cube!.source)).toBe(1);
    expect(cube!.source).toMatch(/^size = 20; \/\/ \[/m);
    expect(cube!.source).not.toMatch(/\b(minkowski|text)\s*\(/);
  });

  it('has the model examples: unique ids apart from the built-in ones, each with its request and a named size', () => {
    const ids = [...examples, ...modelExamples].map((example) => example.id);
    expect(new Set(ids).size).toBe(ids.length);
    expect(modelExamples.length).toBeGreaterThanOrEqual(10);
    for (const example of modelExamples) {
      expect(example.id).toMatch(/^gkod-/);
      expect(example.byModel?.request.length).toBeGreaterThan(10);
      expect(countSizes(example.source)).toBeGreaterThanOrEqual(1);
      expect(example.source).not.toMatch(/\b(minkowski|text)\s*\(/);
      expect(findExample(example.id)).toBe(example);
    }
    // most are exactly right; the rest are from families the model never trained on, and say so
    expect(modelExamples.filter((e) => e.byModel!.rightPart).length).toBeGreaterThan(modelExamples.length / 2);
    for (const example of modelExamples.filter((e) => !e.byModel!.rightPart)) expect(example.byModel!.newFamily).toBe(true);
  });
});
