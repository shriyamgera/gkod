import { checkStl } from '@gkod/checks';
import { describe, expect, it } from 'vitest';
import { clampHeight, scaleStl, sizeText, stlBounds, tallestThatFits } from './mesh';

// A closed box from (x0, y0, z0) to (x1, y1, z1) as a binary STL: 12 triangles, wound outwards.
function box([x0, y0, z0]: number[], [x1, y1, z1]: number[]): ArrayBuffer {
  const c = (i: number) => [i & 1 ? x1! : x0!, i & 2 ? y1! : y0!, i & 4 ? z1! : z0!];
  const faces = [
    [0, 2, 1], [1, 2, 3], [4, 5, 6], [5, 7, 6], [0, 1, 4], [1, 5, 4],
    [2, 6, 3], [3, 6, 7], [0, 4, 2], [2, 4, 6], [1, 3, 5], [3, 7, 5],
  ];
  const buf = new ArrayBuffer(84 + 50 * faces.length);
  const view = new DataView(buf);
  view.setUint32(80, faces.length, true);
  faces.forEach((face, t) => {
    face.forEach((corner, k) => c(corner).forEach((v, a) => view.setFloat32(84 + t * 50 + 12 + k * 12 + a * 4, v, true)));
  });
  return buf;
}

describe('figurine height', () => {
  it('reads the bounds and scales evenly about the lowest corner, so it stays on the bed', () => {
    const stl = box([10, -5, 0], [30, 5, 50]);
    expect(stlBounds(stl)).toEqual({ min: [10, -5, 0], max: [30, 5, 50], size: [20, 10, 50], triangles: 12 });
    const bigger = scaleStl(stl, 2);
    expect(stlBounds(bigger)).toEqual({ min: [10, -5, 0], max: [50, 15, 100], size: [40, 20, 100], triangles: 12 });
    // the original is left as it was
    expect(stlBounds(stl).size).toEqual([20, 10, 50]);
    // still one closed solid, sitting flat
    const report = checkStl(bigger);
    expect(report.results.find((result) => result.id === 'closed')?.ok).toBe(true);
    expect(report.results.find((result) => result.id === 'flat-base')?.ok).toBe(true);
    expect(report.stats.size).toEqual([40, 20, 100]);
  });

  it('knows the tallest that fits the bed', () => {
    const bed = { x: 220, y: 220, z: 250 };
    // the bird on the sled from 10 Dec: 109.9 x 66.4 x 95 mm
    expect(tallestThatFits([109.9, 66.4, 95], bed)).toBe(190);
    expect(tallestThatFits([20, 20, 95], bed)).toBe(200);
    expect(tallestThatFits([20, 20, 0], bed)).toBe(200);
  });

  it('keeps a typed height a whole number from 40 to 200 mm', () => {
    expect(clampHeight(95.4)).toBe(95);
    expect(clampHeight(12)).toBe(40);
    expect(clampHeight(900)).toBe(200);
    expect(clampHeight(Number.NaN)).toBeNull();
  });

  it('writes the size the way the viewer does', () => {
    expect(sizeText([109.94, 66.4, 95])).toBe('109.9 × 66.4 × 95 mm');
  });
});
