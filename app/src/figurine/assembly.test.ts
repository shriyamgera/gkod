import { describe, expect, it } from 'vitest';
import type { PartsSummary } from './api';
import { assemblyGuide, listOf, pieceLabel, saggingPieces } from './assembly';

const piece = (name: string, kind: 'slab' | 'loose' | 'dowel', passes = true) => ({
  name,
  kind,
  pose: null,
  sizeMm: null,
  passes,
  sagMm2: passes ? 0 : 12,
  plate: 1,
});

// the bird on the sled's v2 plan, cut short: runners, a seat with the feet, the body and the head, a loose ring
const summary: PartsSummary = {
  allPass: false,
  plates: 1,
  pieces: [
    piece('part1-bottom', 'slab'),
    piece('part2-middle', 'slab'),
    piece('part3-top', 'slab', false),
    piece('loose1', 'loose'),
    piece('dowel1', 'dowel'),
    piece('dowel2', 'dowel'),
  ],
  joints: [
    { cut: 2, kind: 'peg', pieces: ['part2-middle', 'part3-top'], carrier: 'part2-middle', pegMm: 4, key: true },
    { cut: 1, kind: 'dowels', pieces: ['part1-bottom', 'part2-middle'], count: 2, dowelMm: 3 },
    { cut: 3, kind: 'peg', pieces: ['part3-top', 'part2-middle'], carrier: 'part3-top', pegMm: 2.5, key: false },
    { cut: 3, kind: 'peg', pieces: ['part2-middle', 'part3-top'], carrier: 'part3-top', pegMm: 2.5, key: false },
    { cut: 4, kind: 'glue', pieces: ['part3-top', 'part2-middle'] },
    { cut: 5, kind: 'glue', pieces: [] },
  ],
  stillSagging: [{ name: 'part3-top', sagMm2: 12 }],
};

describe('putting the pieces together', () => {
  it('names the pieces plainly', () => {
    expect(pieceLabel('part1-bottom')).toBe('Part 1 (bottom)');
    expect(pieceLabel('part3-top-b')).toBe('Part 3 (top, piece b)');
    expect(pieceLabel('loose2')).toBe('Loose piece 2');
    expect(pieceLabel('dowel10')).toBe('Dowel 10');
    expect(pieceLabel('body')).toBe('body');
    expect(listOf(['A'])).toBe('A');
    expect(listOf(['A', 'B', 'C'])).toBe('A, B and C');
  });

  it('gives one step per joint, bottom cut first, then the loose pieces', () => {
    expect(assemblyGuide(summary).map((step) => step.text)).toEqual([
      'Glue 2 3 mm dowels into the holes in Part 1 (bottom), then press Part 2 (middle) onto them at cut 1.',
      'Push the 4 mm peg on Part 2 (middle) into its socket in Part 3 (top) at cut 2, the small key beside it lined up with its slot.',
      'Push the 2 2.5 mm pegs on Part 3 (top) into their sockets in Part 2 (middle) at cut 3.',
      'Glue Part 3 (top) and Part 2 (middle) together at cut 4.',
      'Glue the pieces together at cut 5.',
      'Glue Loose piece 1 back where it met the figure.',
    ]);
  });

  it('names the pieces that still sag', () => {
    expect(saggingPieces(summary)).toEqual(['Part 3 (top)']);
    expect(saggingPieces({ ...summary, stillSagging: [], pieces: [piece('loose1', 'loose', false)] })).toEqual(['Loose piece 1']);
    expect(saggingPieces(null)).toEqual([]);
  });
});
