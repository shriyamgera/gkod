// GKod's own print checks (checks/src) on one mesh turned several ways, for ml/figurine.
//   node ml/figurine/gkod_overhang.mjs part.stl options.json
// options: { "rotations": [[9 numbers, row by row], ...], "band": 5 }. Prints a JSON list, one entry per rotation:
// the four checks, and the faces the overhang check says would sag, as area seen from below in mm² by height band.
import { readFileSync } from 'node:fs';
import { checkMesh } from '../../checks/src/index.ts';
import { readStl } from '../../checks/src/stl.ts';

const [stlPath, optionsPath] = process.argv.slice(2);
const options = JSON.parse(readFileSync(optionsPath, 'utf8'));
const base = readStl(readFileSync(stlPath));
const band = options.band ?? 5;
const out = [];
for (const r of options.rotations ?? [[1, 0, 0, 0, 1, 0, 0, 0, 1]]) {
  const pos = new Float32Array(base.length);
  for (let i = 0; i < base.length; i += 3) {
    const x = base[i], y = base[i + 1], z = base[i + 2];
    pos[i] = r[0] * x + r[1] * y + r[2] * z;
    pos[i + 1] = r[3] * x + r[4] * y + r[5] * z;
    pos[i + 2] = r[6] * x + r[7] * y + r[8] * z;
  }
  const report = checkMesh(pos);
  const by = Object.fromEntries(report.results.map((result) => [result.id, result]));
  const sagging = by.overhang.triangles ?? [];
  const bottom = report.stats.min[2];
  const bands = new Map();
  let area = 0;
  for (const t of sagging) {
    const o = t * 9;
    const ux = pos[o + 3] - pos[o], uy = pos[o + 4] - pos[o + 1];
    const vx = pos[o + 6] - pos[o], vy = pos[o + 7] - pos[o + 1];
    const seen = -(ux * vy - uy * vx) / 2;
    const k = Math.floor(((pos[o + 2] + pos[o + 5] + pos[o + 8]) / 3 - bottom) / band);
    area += seen;
    bands.set(k, (bands.get(k) ?? 0) + seen);
  }
  out.push({
    ok: report.ok,
    closed: by.closed.ok,
    fits: by['fits-bed'].ok,
    flat: by['flat-base'].ok,
    overhang_ok: by.overhang.ok,
    overhang_detail: by.overhang.detail,
    sag_area_mm2: Math.round(area * 10) / 10,
    sag_faces: sagging.length,
    ...(options.triangles ? { sag_triangles: sagging } : {}),
    bands: [...bands.entries()]
      .sort((a, b) => a[0] - b[0])
      .map(([k, a]) => ({ from_mm: k * band, to_mm: (k + 1) * band, area_mm2: Math.round(a * 10) / 10 })),
  });
}
process.stdout.write(JSON.stringify(out));
