import { extname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, type Route, test } from '@playwright/test';

// Our model as the engine, end to end in the built site. The GKod API on this Mac is played by the test (the same
// answers as api/gkod_api: GET /make for the status, POST /make for the answer); the compile and the checks are real.
const API = 'http://127.0.0.1:8000';
const ORIGIN = 'http://127.0.0.1:4318';
const MODEL = 'run1-insurance-s0000699';
const CODE = [
  '// Block width (mm)',
  'width = 30; // [10:1:60]',
  '// Block depth (mm)',
  'depth = 20; // [10:1:60]',
  '// Block height (mm)',
  'height = 10; // [4:1:40]',
  'cube([width, depth, height]);',
].join('\n');
const CORS = {
  'Access-Control-Allow-Origin': ORIGIN,
  'Access-Control-Allow-Methods': 'GET, POST',
  'Access-Control-Allow-Headers': 'Content-Type',
  'Access-Control-Allow-Private-Network': 'true',
};

test('our model makes a part through the GKod API', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  const sent: { system: string; user: string }[] = [];
  await page.route(`${API}/make`, async (route: Route) => {
    const request = route.request();
    if (request.method() === 'OPTIONS') return route.fulfill({ status: 204, headers: CORS });
    if (request.method() === 'GET') {
      return route.fulfill({ status: 200, headers: CORS, json: { model: MODEL, on: true, ready: true, busy: false } });
    }
    sent.push(request.postDataJSON());
    return route.fulfill({ status: 200, headers: CORS, json: { text: '```openscad\n' + CODE + '\n```', model: MODEL, ms: 4100 } });
  });
  // no Claude Code bridge on this computer during the test
  await page.route('http://127.0.0.1:8765/**', (route) => route.abort());

  await page.goto('#/make');
  // the picker sits on the start screen, above the prompt; the header has no Engine button any more
  await expect(page.getByRole('banner').getByRole('button', { name: 'Engine' })).toHaveCount(0);
  const picker = page.getByRole('group', { name: 'Engine' });
  await expect(picker.getByLabel('GKod model (in this browser)')).toBeChecked();
  await picker.getByLabel('GKod model (on this Mac)').check();
  await expect(page.getByText(`GKod model found: ${MODEL}.`)).toBeVisible();

  await page.getByLabel('Describe the part you want to print').fill('a block 30 x 20 x 10 mm');
  await page.getByRole('button', { name: 'Make it' }).click();
  await expect(page.getByRole('heading', { name: 'Ready to print' })).toBeVisible({ timeout: 60_000 });

  expect(sent).toHaveLength(1);
  expect(sent[0]!.user).toBe('Make this part: a block 30 x 20 x 10 mm');
  expect(sent[0]!.system.startsWith('You write OpenSCAD code for parts')).toBe(true);
  expect(errors).toEqual([]);
});

test('the start screen picks our model in this browser by default, and asks for its download on Make', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  // no GKod API and no Claude Code bridge on this computer during the test
  await page.route(`${API}/**`, (route) => route.abort());
  await page.route('http://127.0.0.1:8765/**', (route) => route.abort());
  // the model is never downloaded here: a request for its files fails the test
  const modelFiles: string[] = [];
  await page.route('https://huggingface.co/**', (route) => {
    modelFiles.push(route.request().url());
    return route.abort();
  });

  await page.goto('#/make');
  // nothing else answers, so there is one engine: a line, not a one-option choice
  await expect(page.getByText('The GKod model runs in this browser.')).toBeVisible();
  await expect(page.getByRole('group', { name: 'Engine' })).toHaveCount(0);
  await expect(page.getByText(/Gemini/)).toHaveCount(0);
  await expect(page.getByText(/no key needed/)).toHaveCount(0);
  // the engine line comes after the part or figurine choice and before the prompt
  const order = await page.evaluate(() => {
    const at = (selector: string) => document.querySelector(selector)!.getBoundingClientRect().top;
    return [at('.mode'), at('.engine-pick'), at('.prompt-box')];
  });
  expect(order[0]).toBeLessThan(order[1]!);
  expect(order[1]).toBeLessThan(order[2]!);

  await page.getByLabel('Describe the part you want to print').fill('a block 30 x 20 x 10 mm');
  await page.getByRole('button', { name: 'Make it' }).click();
  const panel = page.getByRole('region', { name: 'Our model' });
  await expect(panel.getByRole('button', { name: /^Download our model/ })).toBeVisible();
  await panel.getByRole('button', { name: 'Cancel' }).click();
  await expect(panel).toHaveCount(0);

  // on this computer's own pages the owner can look for the engines on this Mac
  await expect(page.getByRole('button', { name: 'Look for the GKod model on this Mac' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Look for Claude Code on this Mac' })).toBeVisible();

  expect(modelFiles).toEqual([]);
  expect(errors).toEqual([]);
});

test('a tab that had chosen Gemini starts on our model in this browser, and an old saved key is taken out', async ({ page }) => {
  await page.route(`${API}/**`, (route) => route.abort());
  await page.route('http://127.0.0.1:8765/**', (route) => route.abort());
  await page.addInitScript(() => {
    if (sessionStorage.getItem('test.seeded')) return;
    sessionStorage.setItem('test.seeded', '1');
    sessionStorage.setItem('gkod.engine', 'gemini');
    localStorage.setItem('gkod.geminiKey', 'AQ.not-a-real-key-for-the-test');
  });
  await page.goto('#/make');
  await expect(page.getByText('The GKod model runs in this browser.')).toBeVisible();
  expect(await page.evaluate(() => localStorage.getItem('gkod.geminiKey'))).toBeNull();
});

// The public site, served from the build under its real address.
const SITE = 'https://shriyamgera.github.io/gkod/';
const DIST = join(fileURLToPath(new URL('..', import.meta.url)), 'app/dist');

test('on the public site a visitor sees only our model in this browser, and nothing on this computer is called', async ({ browser }) => {
  const context = await browser.newContext();
  await context.route(`${SITE}**`, (route) => {
    const path = new URL(route.request().url()).pathname.replace(/^\/gkod\//, '') || 'index.html';
    return route.fulfill({ path: join(DIST, extname(path) ? path : 'index.html') });
  });
  const local: string[] = [];
  await context.route('http://127.0.0.1:*/**', (route) => {
    local.push(route.request().url());
    return route.abort();
  });
  const page = await context.newPage();
  await page.goto(`${SITE}#/make`);
  await expect(page.getByText('The GKod model runs in this browser.')).toBeVisible();
  await expect(page.getByRole('button', { name: /^Look for/ })).toHaveCount(0);
  // pictures and figurines need the owner's Mac, so a visitor is not offered them
  await expect(page.getByRole('button', { name: /photo or sketch/ })).toHaveCount(0);
  await expect(page.getByRole('radio', { name: /A figurine/ })).toHaveCount(0);
  await expect(page.getByRole('banner').getByRole('button', { name: 'Engine' })).toHaveCount(0);
  expect(local).toEqual([]);
  await context.close();
});
