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

  await page.goto('');
  await page.getByRole('button', { name: 'Engine' }).click();
  const dialog = page.getByRole('dialog', { name: 'Engine' });
  await dialog.getByLabel('GKod model (on this Mac)').check();
  await expect(dialog.getByText(`GKod model found: ${MODEL}.`)).toBeVisible();
  await dialog.getByRole('button', { name: 'Close' }).click();

  await page.getByLabel('Describe the part you want to print').fill('a block 30 x 20 x 10 mm');
  await page.getByRole('button', { name: 'Make it' }).click();
  await expect(page.getByRole('heading', { name: 'Ready to print' })).toBeVisible({ timeout: 60_000 });

  expect(sent).toHaveLength(1);
  expect(sent[0]!.user).toBe('Make this part: a block 30 x 20 x 10 mm');
  expect(sent[0]!.system.startsWith('You write OpenSCAD code for parts')).toBe(true);
  expect(errors).toEqual([]);
});
