// Our model in the browser, end to end in the built site, the way a visitor uses it: a build with the model's address
// set (here a local server playing the Hugging Face repo, with CORS), the engine chosen in the Engine dialog, the
// download, a part made and checked, then a reload that starts the model from the browser's cache with no download.
// Real model, real WebGPU, real compile and checks. Not in CI (it needs a GPU and the model files).
//
//   node e2e/onnx/site-engine.mjs --model ml/models/gkod-run1-s699-onnx-kqmixed
import { existsSync, mkdtempSync, rmSync, statSync, createReadStream } from 'node:fs';
import { createServer } from 'node:http';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { parseArgs } from 'node:util';
import { chromium } from '@playwright/test';
import { build, preview } from 'vite';

const ROOT = resolve(import.meta.dirname, '../..');
const FILES_PORT = 4323;
const SITE_PORT = 4324;
const { values: args } = parseArgs({ options: { model: { type: 'string' }, headed: { type: 'boolean' } } });
if (!args.model) throw new Error('Give --model.');
const modelDir = resolve(ROOT, args.model);

let downloads = 0;
const files = createServer((req, res) => {
  const name = decodeURIComponent(new URL(req.url, 'http://x').pathname).replace(/^\/+/, '');
  const path = join(modelDir, name);
  if (name.includes('..') || !existsSync(path) || !statSync(path).isFile()) {
    res.writeHead(404, { 'Access-Control-Allow-Origin': '*' }).end();
    return;
  }
  if (name === 'model.onnx.data') downloads += 1;
  res.writeHead(200, { 'Access-Control-Allow-Origin': '*', 'Content-Length': statSync(path).size });
  createReadStream(path).pipe(res);
});
await new Promise((done) => files.listen(FILES_PORT, '127.0.0.1', done));

const out = mkdtempSync(join(tmpdir(), 'gkod-site-'));
const profile = mkdtempSync(join(tmpdir(), 'gkod-profile-'));
process.env.VITE_GKOD_BROWSER_MODEL = `http://127.0.0.1:${FILES_PORT}/`;
const config = { root: join(ROOT, 'app'), configFile: join(ROOT, 'app/vite.config.ts'), logLevel: 'error' };
await build({ ...config, build: { outDir: out, emptyOutDir: true } });
const site = await preview({ ...config, build: { outDir: out }, preview: { port: SITE_PORT, strictPort: true, host: '127.0.0.1' } });
const context = await chromium.launchPersistentContext(profile, { channel: 'chrome', headless: !args.headed, args: ['--enable-unsafe-webgpu'] });

async function makePart(page, request) {
  await page.getByLabel('Describe the part you want to print').fill(request);
  await page.getByRole('button', { name: 'Make it' }).click();
  const started = Date.now();
  await page.getByRole('heading', { name: 'Ready to print' }).waitFor({ timeout: 180_000 });
  return Math.round((Date.now() - started) / 100) / 10;
}

try {
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (e) => errors.push(e.message));
  // no Claude Code bridge or GKod API on this computer during the check
  await page.route('http://127.0.0.1:8765/**', (r) => r.abort());
  await page.route('http://127.0.0.1:8000/**', (r) => r.abort());
  await page.goto(`http://127.0.0.1:${SITE_PORT}/gkod/`);

  await page.getByRole('button', { name: 'Engine' }).click();
  const dialog = page.getByRole('dialog', { name: 'Engine' });
  await dialog.getByLabel('GKod model (in this browser)').check();
  const downloadStarted = Date.now();
  await dialog.getByRole('button', { name: /^Download our model/ }).click();
  await dialog.getByText(/Our model is ready on this computer/).waitFor({ timeout: 300_000 });
  console.log(`downloaded and started in ${((Date.now() - downloadStarted) / 1000).toFixed(1)} s`);
  await dialog.getByRole('button', { name: 'Close' }).first().click();

  const first = await makePart(page, 'a spacer, 14 mm outer diameter and 20 mm high, with a 3 mm bore');
  console.log(`first part ready to print in ${first} s`);

  // a new visit: the model comes from the browser's cache, with no second download
  await page.goto(`http://127.0.0.1:${SITE_PORT}/gkod/`);
  const second = await makePart(page, 'a flat washer, 20 mm across with an 8 mm hole, 2 mm thick');
  console.log(`after a reload, a part ready to print in ${second} s (model weights fetched ${downloads} time)`);
  if (downloads !== 1) throw new Error(`The weights were fetched ${downloads} times; the cache should make it once.`);
  if (errors.length) throw new Error(`Page errors: ${errors.join('; ')}`);
  console.log('SITE-ENGINE-OK');
} finally {
  await context.close();
  await site.close();
  files.close();
  rmSync(out, { recursive: true, force: true });
  rmSync(profile, { recursive: true, force: true });
}
