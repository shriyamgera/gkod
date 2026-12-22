// The before and after training screen, end to end in the built site, in Google Chrome on WebGPU. First a build with
// no model addresses: the screen shows the saved answers, compiled and checked in the page. Then a build with both
// addresses set (two local servers playing the Hugging Face repos, with CORS): one real comparison on a suggested
// request, the download included, then a second after a reload, with both models started from the browser's cache.
// Screenshots go to e2e/compare/. Not in CI (it needs a GPU and the two model folders).
//
//   node e2e/compare/run.mjs --base ml/models/qwen-base-onnx-int8 --trained ml/models/gkod-run1-s699-onnx-int8
import { createReadStream, existsSync, mkdtempSync, rmSync, statSync } from 'node:fs';
import { createServer } from 'node:http';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { parseArgs } from 'node:util';
import { chromium } from '@playwright/test';
import { build, preview } from 'vite';

const ROOT = resolve(import.meta.dirname, '../..');
const SHOTS = resolve(import.meta.dirname);
const BASE_PORT = 4325;
const TRAINED_PORT = 4326;
const SITE_PORT = 4327;
const { values: args } = parseArgs({
  options: { base: { type: 'string' }, trained: { type: 'string' }, headed: { type: 'boolean' }, 'saved-only': { type: 'boolean' } },
});
if (!args['saved-only'] && (!args.base || !args.trained)) throw new Error('Give --base and --trained (or --saved-only).');

const fetched = { base: 0, trained: 0 };
function serveFolder(dir, port, name) {
  const server = createServer((req, res) => {
    const file = decodeURIComponent(new URL(req.url, 'http://x').pathname).replace(/^\/+/, '');
    const path = join(dir, file);
    if (file.includes('..') || !existsSync(path) || !statSync(path).isFile()) {
      res.writeHead(404, { 'Access-Control-Allow-Origin': '*' }).end();
      return;
    }
    if (file === 'model.onnx.data') fetched[name] += 1;
    res.writeHead(200, { 'Access-Control-Allow-Origin': '*', 'Content-Length': statSync(path).size });
    createReadStream(path).pipe(res);
  });
  return new Promise((done) => server.listen(port, '127.0.0.1', () => done(server)));
}

const config = { root: join(ROOT, 'app'), configFile: join(ROOT, 'app/vite.config.ts'), logLevel: 'error' };

async function site(env) {
  const out = mkdtempSync(join(tmpdir(), 'gkod-compare-site-'));
  for (const [key, value] of Object.entries(env)) {
    if (value) process.env[key] = value;
    else delete process.env[key];
  }
  await build({ ...config, build: { outDir: out, emptyOutDir: true } });
  const server = await preview({ ...config, build: { outDir: out }, preview: { port: SITE_PORT, strictPort: true, host: '127.0.0.1' } });
  return {
    async close() {
      await server.close();
      rmSync(out, { recursive: true, force: true });
    },
  };
}

// a goto to the same address with a hash is only a jump within the page, so leave the page first to load it anew
async function open(page) {
  await page.goto('about:blank');
  await page.goto(`http://127.0.0.1:${SITE_PORT}/gkod/#/compare`);
}

const panel = (page, side) => page.locator(`.compare-${side}`);
const seconds = (ms) => (ms == null ? 'n/a' : `${(Number(ms) / 1000).toFixed(1)} s`);

async function waitForBoth(page, ms) {
  await page.waitForFunction(
    () => ['base', 'trained'].every((side) => {
      const el = document.querySelector(`.compare-${side}`);
      const step = el?.getAttribute('data-step');
      return step === 'failed' || step === 'stopped' || (step === 'done' && el?.getAttribute('data-verdict'));
    }),
    null,
    { timeout: ms, polling: 500 },
  );
  const out = {};
  for (const side of ['base', 'trained']) {
    const el = panel(page, side);
    out[side] = {
      step: await el.getAttribute('data-step'),
      verdict: await el.getAttribute('data-verdict'),
      title: (await el.locator('.compare-verdict-title').textContent().catch(() => null))?.trim() ?? null,
      load: await el.getAttribute('data-load-ms'),
      write: await el.getAttribute('data-write-ms'),
      tokens: await el.getAttribute('data-tokens'),
    };
  }
  return out;
}

function report(label, result) {
  for (const side of ['base', 'trained']) {
    const r = result[side];
    console.log(`${label} ${side}: ${r.step}, ${r.title ?? r.verdict}; ready after ${seconds(r.load)}, wrote ${r.tokens} tokens in ${seconds(r.write)}`);
  }
}

const profile = mkdtempSync(join(tmpdir(), 'gkod-compare-profile-'));
const context = await chromium.launchPersistentContext(profile, {
  channel: 'chrome',
  headless: !args.headed,
  args: ['--enable-unsafe-webgpu'],
  viewport: { width: 1280, height: 900 },
});
const errors = [];
const servers = [];
try {
  const page = await context.newPage();
  page.on('pageerror', (e) => errors.push(e.message));
  // no Claude Code bridge or GKod API on this computer during the check
  await page.route('http://127.0.0.1:8765/**', (r) => r.abort());
  await page.route('http://127.0.0.1:8000/**', (r) => r.abort());

  // 1. no model addresses: saved answers, compiled and checked here
  let s = await site({ VITE_GKOD_BROWSER_MODEL: '', VITE_GKOD_BASE_MODEL: '' });
  await open(page);
  await page.getByText('Saved answers from our test run').waitFor();
  const saved = await waitForBoth(page, 60_000);
  report('saved', saved);
  await page.screenshot({ path: join(SHOTS, 'saved.png'), fullPage: true });
  // on a phone the two panels stack
  await page.setViewportSize({ width: 390, height: 844 });
  await page.waitForTimeout(500);
  await page.locator('.compare-panels').screenshot({ path: join(SHOTS, 'saved-narrow.png') });
  await page.setViewportSize({ width: 1280, height: 900 });
  await s.close();
  if (saved.base.step !== 'done' || saved.trained.verdict !== 'ready') throw new Error('The saved answers did not show both results.');

  if (!args['saved-only']) {
    servers.push(await serveFolder(resolve(ROOT, args.base), BASE_PORT, 'base'));
    servers.push(await serveFolder(resolve(ROOT, args.trained), TRAINED_PORT, 'trained'));
    s = await site({ VITE_GKOD_BASE_MODEL: `http://127.0.0.1:${BASE_PORT}/`, VITE_GKOD_BROWSER_MODEL: `http://127.0.0.1:${TRAINED_PORT}/` });

    // 2. a real comparison, the download included
    await open(page);
    await page.getByText(/The first comparison downloads both models/).waitFor({ timeout: 30_000 });
    await page.getByRole('group', { name: 'Or try' }).getByRole('button').first().click();
    const request = await page.getByLabel('Your request').inputValue();
    console.log(`request: ${request}`);
    const started = Date.now();
    await page.getByRole('button', { name: /^Download 3\.8 GB and compare$/ }).click();
    await page.locator('.compare-base[data-step="downloading"]').waitFor({ timeout: 60_000 });
    await page.locator('.compare-panels').screenshot({ path: join(SHOTS, 'live-downloading.png') });
    await page.locator('.compare-trained[data-step="writing"]').waitFor({ timeout: 900_000 });
    await page.locator('.compare-panels').screenshot({ path: join(SHOTS, 'live-writing.png') });
    const first = await waitForBoth(page, 900_000);
    console.log(`first comparison (with the download) took ${((Date.now() - started) / 1000).toFixed(1)} s`);
    report('first', first);
    await page.screenshot({ path: join(SHOTS, 'live-done.png'), fullPage: true });

    // 3. after a reload, both start from the browser's cache with no new download
    await open(page);
    await page.getByText('Both models are in this browser already, so they start in seconds.').waitFor({ timeout: 30_000 });
    await page.getByRole('group', { name: 'Or try' }).getByRole('button').nth(1).click();
    const again = Date.now();
    await page.getByRole('button', { name: 'Compare', exact: true }).click();
    const second = await waitForBoth(page, 600_000);
    console.log(`second comparison (from the cache) took ${((Date.now() - again) / 1000).toFixed(1)} s`);
    report('second', second);
    await page.screenshot({ path: join(SHOTS, 'live-cached.png'), fullPage: true });
    console.log(`weights fetched: base ${fetched.base}, trained ${fetched.trained}`);
    await s.close();
    if (fetched.base !== 1 || fetched.trained !== 1) throw new Error('Each model should be downloaded once.');
    for (const r of [first, second]) {
      if (r.base.step !== 'done' || r.trained.step !== 'done') throw new Error('A side did not finish.');
    }
  }
  if (errors.length) throw new Error(`Page errors: ${errors.join('; ')}`);
  console.log('COMPARE-OK');
} finally {
  await context.close();
  for (const server of servers) server.close();
  rmSync(profile, { recursive: true, force: true });
}
