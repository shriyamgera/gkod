// Builds the home page's six before and after pairs from the saved answers (app/src/compare/saved-answers.json): each
// answer's code is read out the way the site reads it (extractCode), compiled with the site's OpenSCAD build and
// rules, put through the four print checks for the default printer (Anycubic Kobra 2 Neo) and drawn on the bed grid
// with the faces that would sag in orange. What came out (compiled or not and why, the checks, the size) goes to
// app/src/home/saved-pairs.json and the pictures to app/src/home/pictures/, so the page shows measured results.
// The words that describe each part (alt text, what is wrong with it) are kept by hand in saved-pairs-notes.json.
//
//   npm run fetch:openscad   (once)
//   node scripts/saved-pairs.mjs
import { mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { register } from 'node:module';
import { resolve } from 'node:path';

// the app's sources import each other without the .ts ending, as Vite allows; Node needs it
register(
  'data:text/javascript,' +
    encodeURIComponent(`
export async function resolve(specifier, context, next) {
  try { return await next(specifier, context); }
  catch (error) {
    if (specifier.startsWith('.') && !/\\.[cm]?[jt]s$/.test(specifier)) return next(specifier + '.ts', context);
    throw error;
  }
}`),
);

const ROOT = resolve(import.meta.dirname, '..');
const HOME = resolve(ROOT, 'app/src/home');
const PICTURES = resolve(HOME, 'pictures');

const { extractCode } = await import('../app/src/engine/extract.ts');
const { parseStl } = await import('../app/src/viewer/stl.ts');
const { checkStl } = await import('@gkod/checks');
const { compileScad } = await import('../tools/src/compile.ts');
const { PRINTERS, DEFAULT_PRINTER } = await import('../tools/src/printers.ts');
const { renderMesh } = await import('../tools/src/render/render.ts');

const saved = JSON.parse(readFileSync(resolve(ROOT, 'app/src/compare/saved-answers.json'), 'utf8')).saved;
const notes = JSON.parse(readFileSync(resolve(HOME, 'saved-pairs-notes.json'), 'utf8'));
const printer = PRINTERS[DEFAULT_PRINTER];
const mm = (value) => Math.round(value * 10) / 10;

async function measure(id, side, text) {
  const extracted = extractCode(text);
  const code = extracted.ok ? extracted.code : extracted.problem === 'blocked' ? (extracted.code ?? null) : null;
  if (code === null) return { status: 'no-code', error: extracted.message, line: null, checks: null, size: null, picture: null };
  const compiled = await compileScad(code);
  if (!compiled.ok) {
    const line = /^Line (\d+):/.exec(compiled.error ?? '');
    return { status: 'no-part', error: compiled.error, line: line ? Number(line[1]) : null, checks: null, size: null, picture: null };
  }
  const report = checkStl(compiled.stl, { bed: printer.bed });
  const mesh = parseStl(compiled.stl.buffer.slice(compiled.stl.byteOffset, compiled.stl.byteOffset + compiled.stl.byteLength));
  const marked = report.results.find((r) => r.id === 'overhang')?.triangles ?? [];
  const picture = renderMesh(mesh.positions, { size: 720, marked });
  const file = `${id}-${side}.png`;
  writeFileSync(resolve(PICTURES, file), picture.png);
  const passed = report.results.filter((r) => r.ok).length;
  return {
    status: report.ok ? 'ready' : 'fails-checks',
    error: null,
    line: null,
    checks: { passed, total: report.results.length, failed: report.results.filter((r) => !r.ok).map((r) => ({ id: r.id, detail: r.detail })) },
    size: report.stats.size.map(mm),
    picture: file,
  };
}

rmSync(PICTURES, { recursive: true, force: true });
mkdirSync(PICTURES, { recursive: true });
const pairs = [];
for (const row of saved.filter((r) => r.split === 'practice')) {
  const note = notes[row.id];
  if (!note) throw new Error(`${row.id} has no entry in saved-pairs-notes.json`);
  const base = await measure(row.id, 'base', row.base.text);
  const trained = await measure(row.id, 'trained', row.trained.text);
  pairs.push({ id: row.id, request: row.request, base, trained });
  const say = (s) => `${s.status}${s.size ? ` ${s.size.join(' x ')} mm` : ''}${s.checks ? ` ${s.checks.passed}/${s.checks.total}` : ''}${s.error ? ` (${s.error})` : ''}`;
  console.log(`${row.id}  before: ${say(base)}\n${' '.repeat(row.id.length)}  after:  ${say(trained)}`);
}
const out = { printer: printer.name, bed: printer.bed, pairs };
writeFileSync(resolve(HOME, 'saved-pairs.json'), `${JSON.stringify(out, null, 1)}\n`);
console.log(`wrote ${pairs.length} pairs to app/src/home/saved-pairs.json`);
process.exit(0);
