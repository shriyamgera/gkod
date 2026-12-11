import type { Bed } from '@gkod/checks';

// A figurine's mesh comes from the bridge as a binary STL, Z up, standing on z = min. A new height scales it here,
// evenly in all three directions about its lowest corner, so it stays on the bed; then the checks run again.

const HEADER = 84;
const TRIANGLE = 50;

export type Bounds = { min: [number, number, number]; max: [number, number, number]; size: [number, number, number]; triangles: number };

/** The mesh's bounds, read from the STL's corners. */
export function stlBounds(stl: ArrayBuffer): Bounds {
  const view = new DataView(stl);
  const triangles = stl.byteLength >= HEADER ? view.getUint32(80, true) : 0;
  const min: [number, number, number] = [Infinity, Infinity, Infinity];
  const max: [number, number, number] = [-Infinity, -Infinity, -Infinity];
  for (let t = 0; t < triangles; t++) {
    const at = HEADER + t * TRIANGLE + 12;
    for (let i = 0; i < 9; i++) {
      const value = view.getFloat32(at + i * 4, true);
      const axis = i % 3;
      if (value < min[axis]!) min[axis] = value;
      if (value > max[axis]!) max[axis] = value;
    }
  }
  if (triangles === 0) return { min: [0, 0, 0], max: [0, 0, 0], size: [0, 0, 0], triangles };
  return { min, max, size: [max[0] - min[0], max[1] - min[1], max[2] - min[2]], triangles };
}

/** A copy of the STL scaled by k about its lowest corner. The stored normals are scaled too, so they keep pointing out. */
export function scaleStl(stl: ArrayBuffer, k: number, bounds: Bounds = stlBounds(stl)): ArrayBuffer {
  const out = stl.slice(0);
  if (k === 1) return out;
  const view = new DataView(out);
  const [ox, oy, oz] = bounds.min;
  const origin = [ox, oy, oz];
  for (let t = 0; t < bounds.triangles; t++) {
    const at = HEADER + t * TRIANGLE + 12;
    for (let i = 0; i < 9; i++) {
      const o = origin[i % 3]!;
      const value = view.getFloat32(at + i * 4, true);
      view.setFloat32(at + i * 4, o + (value - o) * k, true);
    }
  }
  return out;
}

export const MIN_HEIGHT = 40;
export const MAX_HEIGHT = 200;

/** The tallest the figurine can be, in whole mm, and still fit the bed (no more than MAX_HEIGHT). */
export function tallestThatFits(size: [number, number, number], bed: Bed): number {
  const [x, y, z] = size;
  if (!(z > 0)) return MAX_HEIGHT;
  // measured as it stands, as the fits-bed check measures it
  const k = Math.min(x > 0 ? bed.x / x : Infinity, y > 0 ? bed.y / y : Infinity, bed.z / z);
  return Math.min(MAX_HEIGHT, Math.floor(z * k));
}

/** A height typed or dragged, as a whole number of mm in the allowed range, or null when it is not a number. */
export function clampHeight(value: number): number | null {
  if (!Number.isFinite(value)) return null;
  return Math.min(MAX_HEIGHT, Math.max(MIN_HEIGHT, Math.round(value)));
}

/** "109.9 × 66.4 × 95 mm" */
export function sizeText(size: [number, number, number]): string {
  const one = (v: number) => (Math.round(v * 10) / 10).toString();
  return `${size.map(one).join(' × ')} mm`;
}
