import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { parseStl } from '../../app/src/viewer/stl.ts';
import { gridStep, renderMesh } from '../src/render/render.ts';
import { decodePng } from './png.test.ts';

const fixture = (name: string) => {
  const bytes = readFileSync(new URL(`../../checks/test/fixtures/${name}.stl`, import.meta.url));
  return parseStl(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength) as ArrayBuffer).positions;
};

// a cube standing on the bed, 10 mm unless asked, 12 triangles
function cube(edge = 10): Float32Array {
  const c = (i: number) => [i & 1 ? edge : 0, i & 2 ? edge : 0, i & 4 ? edge : 0];
  const faces = [
    [0, 2, 3, 1], [4, 5, 7, 6], [0, 1, 5, 4], [2, 6, 7, 3], [0, 4, 6, 2], [1, 3, 7, 5],
  ];
  return new Float32Array(faces.flatMap(([a, b, d, e]) => [...c(a!), ...c(b!), ...c(d!), ...c(a!), ...c(d!), ...c(e!)]));
}

// a sphere of radius 20 standing on the bed, in 48 x 48 pieces
function sphere(segments = 48): Float32Array {
  const point = (i: number, j: number) => {
    const across = (Math.PI * i) / segments, around = (2 * Math.PI * j) / segments;
    return [20 * Math.sin(across) * Math.cos(around), 20 * Math.sin(across) * Math.sin(around), 20 + 20 * Math.cos(across)];
  };
  const out: number[] = [];
  for (let i = 0; i < segments; i++) {
    for (let j = 0; j < segments; j++) {
      const a = point(i, j), b = point(i + 1, j), c = point(i + 1, j + 1), d = point(i, j + 1);
      out.push(...a, ...b, ...c, ...a, ...c, ...d);
    }
  }
  return new Float32Array(out);
}

// the box around the dark ink pixels above the size label
function inkBox(rgb: Uint8Array, width: number, height: number) {
  let [left, right, top, low] = [width, -1, height, -1];
  for (let y = 0; y < height * 0.85; y++) {
    for (let x = 0; x < width; x++) {
      const i = (y * width + x) * 3;
      if (Math.max(rgb[i]!, rgb[i + 1]!, rgb[i + 2]!) < 130) {
        left = Math.min(left, x);
        right = Math.max(right, x);
        top = Math.min(top, y);
        low = Math.max(low, y);
      }
    }
  }
  return { left, right, top, low };
}

describe('renderMesh', () => {
  for (const name of ['phone_stand', 'wall_hook', 'cable_clip']) {
    it(`draws the whole ${name} inside the picture in every view`, () => {
      for (const view of ['iso', 'front', 'side', 'top'] as const) {
        const picture = renderMesh(fixture(name), { size: 300, view });
        const { width, height, rgb } = decodePng(picture.png);
        expect([width, height]).toEqual([picture.width, picture.height]);
        expect(width).toBe(300);
        const box = inkBox(rgb, width, height);
        expect(box.right).toBeGreaterThan(box.left);
        expect(box.left).toBeGreaterThanOrEqual(5);
        expect(box.top).toBeGreaterThanOrEqual(5);
        expect(box.right).toBeLessThan(width - 5);
      }
    });
  }

  it('gives a part its size and triangle count', () => {
    const picture = renderMesh(cube(), { size: 200 });
    expect(picture.triangles).toBe(12);
    expect(picture.size).toEqual([10, 10, 10]);
  });

  it('draws marked faces in the accent colour', () => {
    const plain = decodePng(renderMesh(cube(), { size: 200 }).png).rgb;
    const marked = decodePng(renderMesh(cube(), { size: 200, marked: [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11] }).png).rgb;
    const orange = (rgb: Uint8Array) => {
      let n = 0;
      for (let i = 0; i < rgb.length; i += 3) if (rgb[i]! > 150 && rgb[i]! - rgb[i + 2]! > 80) n++;
      return n;
    };
    expect(orange(plain)).toBe(0);
    expect(orange(marked)).toBeGreaterThan(1000);
  });

  it('keeps the grid 10 mm apart unless the lines would crowd together', () => {
    expect(gridStep(100, 3)).toBe(10);
    expect(gridStep(5000, 3)).toBe(100);
    expect(gridStep(300, 0.2)).toBe(100);
    expect(gridStep(1e7, 1e-4)).toBe(1e5);
    expect(renderMesh(cube(), { size: 300 }).grid).toBe(10);
  });

  // with a line every 10 mm, a 1e6 mm cube took 11 s and a 1e8 mm one ran past a minute
  it('draws a huge part as quickly as a small one', () => {
    for (const edge of [1e6, 1e8, 1e20]) {
      const picture = renderMesh(cube(edge), { size: 900 });
      expect(picture.size[0] / edge).toBeCloseTo(1, 5);
      expect(Math.log10(picture.grid!) % 1).toBe(0);
      expect(edge / picture.grid!).toBeLessThan(200);
    }
  });

  it('keeps the shading on a curved part rather than washing it out to white', () => {
    const { width, height, rgb } = decodePng(renderMesh(sphere(), { size: 300, view: 'front' }).png);
    const box = inkBox(rgb, width, height);
    const r = (box.right - box.left) / 2;
    const [cx, cy] = [box.left + r, box.top + r];
    let inside = 0, white = 0;
    for (let y = 0; y < height; y++) {
      for (let x = 0; x < width; x++) {
        if ((x - cx) ** 2 + (y - cy) ** 2 > (r - 3) ** 2) continue;
        const i = (y * width + x) * 3;
        inside++;
        if (Math.min(rgb[i]!, rgb[i + 1]!, rgb[i + 2]!) >= 250) white++;
      }
    }
    expect(inside).toBeGreaterThan(10000);
    expect(white / inside).toBeLessThan(0.05);
  });

  it('draws a plain picture with no bed, grid or size label', () => {
    const count = (rgb: Uint8Array, hit: (r: number, g: number, b: number, i: number) => boolean) => {
      let n = 0;
      for (let i = 0; i < rgb.length; i += 3) if (hit(rgb[i]!, rgb[i + 1]!, rgb[i + 2]!, i / 3)) n++;
      return n;
    };
    // the bed's own colour, #f7f6f2, fills most of the bed patch
    const bed = (r: number, g: number, b: number) => r === 0xf7 && g === 0xf6 && b === 0xf2;
    const normal = renderMesh(cube(), { size: 300 });
    const plain = renderMesh(cube(), { size: 300, plain: true });
    expect(normal.grid).toBe(10);
    expect(plain.grid).toBeNull();
    expect(plain.size).toEqual([10, 10, 10]);
    expect(count(decodePng(normal.png).rgb, bed)).toBeGreaterThan(1000);
    expect(count(decodePng(plain.png).rgb, bed)).toBe(0);

    // a thin plate seen from the side is a sliver across the middle; the label sits under it at the bottom left
    const plate = cube(100).map((v, i) => (i % 3 === 2 ? v / 50 : v));
    const rowsOff = (picture: { png: Buffer }) => {
      const { width, height, rgb } = decodePng(picture.png);
      const dark = (row: number) => count(rgb.subarray(row * width * 3, (row + 1) * width * 3), (r, g, b) => Math.max(r, g, b) < 130);
      const rows = [...Array(height).keys()].filter((row) => dark(row) > 0);
      return { rows, height };
    };
    const side = rowsOff(renderMesh(plate, { size: 300, view: 'side', plain: true }));
    // one band of ink rows: the plate's outline, and nothing below it
    expect(side.rows.length).toBeGreaterThan(0);
    expect(side.rows.at(-1)! - side.rows[0]!).toBeLessThan(15);
    const labelled = rowsOff(renderMesh(plate, { size: 300, view: 'side' }));
    expect(labelled.rows.at(-1)!).toBeGreaterThan(side.rows.at(-1)! + 20);
  });

  it('refuses a part with no triangles', () => {
    expect(() => renderMesh(new Float32Array(0))).toThrow(/no triangles/);
  });
});
