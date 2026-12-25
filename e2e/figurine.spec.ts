import { execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import { extname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { crc32, deflateSync } from 'node:zlib';
import { type BrowserContext, expect, type Page, type Route, test } from '@playwright/test';

// The figurine screen in the built site, with the GKod bridge on this Mac played by the test (the answers of
// bridge/gkod_bridge/figurine.py: POST /figurine, GET /figurine/<id>, its /result and /cancel). The mesh it sends is a
// stand-in made by our own OpenSCAD code (fixtures/figurine-stand-in.scad), never a model's output; the viewer, the
// print checks and the slicer that run on it are the site's own.
const BRIDGE = 'http://127.0.0.1:8765';
const ORIGIN = 'http://127.0.0.1:4318';
const JOB = '9f1c0d6e2b8a4f37a1d5c3e7b9f20a64';
const CODE = 'ABCD-EFGH-JKMN';
const ROOT = fileURLToPath(new URL('..', import.meta.url));
const CORS = {
  'Access-Control-Allow-Origin': ORIGIN,
  'Access-Control-Allow-Methods': 'GET, POST',
  'Access-Control-Allow-Headers': 'Content-Type, X-GKod-Pairing',
  'Access-Control-Allow-Private-Network': 'true',
};
const STEPS = ['cutout', 'shape', 'surface', 'cleanup', 'check'] as const;
const LABELS = ['Cutting out the picture', 'Making the 3D shape', 'Adding the surface', 'Cleaning up the mesh', 'Checking it will print'];

// A small PNG of an orange disc on white, made here.
function picture(side = 160): Buffer {
  const rows: number[] = [];
  for (let y = 0; y < side; y++) {
    rows.push(0);
    for (let x = 0; x < side; x++) {
      const inside = (x - side / 2) ** 2 + (y - side / 2) ** 2 < (side / 3) ** 2;
      rows.push(...(inside ? [240, 74, 0] : [255, 255, 255]));
    }
  }
  const chunk = (type: string, data: Buffer) => {
    const body = Buffer.concat([Buffer.from(type), data]);
    const out = Buffer.alloc(12 + data.length);
    out.writeUInt32BE(data.length, 0);
    body.copy(out, 4);
    out.writeUInt32BE(crc32(body), 8 + data.length);
    return out;
  };
  const header = Buffer.alloc(13);
  header.writeUInt32BE(side, 0);
  header.writeUInt32BE(side, 4);
  header.set([8, 2, 0, 0, 0], 8);
  return Buffer.concat([
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    chunk('IHDR', header),
    chunk('IDAT', deflateSync(Buffer.from(rows))),
    chunk('IEND', Buffer.alloc(0)),
  ]);
}

// The stand-in figurine, compiled with the site's own OpenSCAD build by the gkod command.
function standIn(out: string, scad = 'figurine-stand-in.scad', view?: number): Buffer {
  const stl = join(out, `${scad.replace('.scad', '')}${view === undefined ? '' : `-${view}`}.stl`);
  const defines = view === undefined ? [] : ['-D', `view=${view}`];
  execFileSync(process.execPath, [join(ROOT, 'tools/bin/gkod.mjs'), 'compile', join(ROOT, 'e2e/fixtures', scad), '-o', stl, ...defines]);
  return readFileSync(stl);
}

// A parts job as the bridge passes it on: the plate, the figure put together and pulled apart, and the summary.
type Parts = { plate: Buffer; assembled: Buffer; exploded: Buffer; summary: Record<string, unknown> };

const PARTS_SUMMARY = {
  all_pass: true,
  plates: 1,
  pieces: [
    { name: 'part1-bottom', kind: 'slab', pose: 'upright on its base', size_mm: [28, 19.6, 26], passes: true, sag_area_mm2: 0, joints: ['peg 4 mm on cut 1'], plate: 1 },
    { name: 'part2-top', kind: 'slab', pose: 'upright on cut 1', size_mm: [28, 19.6, 14], passes: true, sag_area_mm2: 0, joints: ['socket on cut 1'], plate: 1 },
  ],
  joints: [{ cut: 1, kind: 'peg', pieces: ['part1-bottom', 'part2-top'], carrier: 'part1-bottom', peg_mm: 4, key: false }],
  still_sagging: [],
};

type Job = { polls: number; finishAfter: number; cancelled: boolean; parts?: Parts };

// What the bridge says at each poll: the step running and how far it is, one step on at a time.
const TIMELINE: [step: (typeof STEPS)[number], pct: number][] = [
  ['cutout', 50],
  ['shape', 30],
  ['shape', 60],
  ['shape', 90],
  ['surface', 50],
  ['cleanup', 50],
  ['check', 50],
];

function status(job: Job) {
  const done = !job.cancelled && job.polls >= job.finishAfter;
  const [step, pct] = TIMELINE[Math.min(job.polls, TIMELINE.length) - 1] ?? TIMELINE[0]!;
  const index = STEPS.indexOf(step);
  const steps = STEPS.map((name, i) => ({ name, label: LABELS[i], pct: done || i < index ? 100 : i === index ? pct : 0 }));
  return {
    job_id: JOB,
    state: done ? 'done' : job.cancelled ? 'cancelled' : 'running',
    step,
    pct: done ? 100 : index * 15 + pct / 10,
    steps,
    ms: job.polls * 61_000,
    result: done ? { format: 'stl', bytes: 0 } : null,
    error: job.cancelled ? { problem: 'cancelled', message: 'Stopped.' } : null,
    ...(done && job.parts ? { parts: job.parts.summary } : {}),
  };
}

async function playBridge(page: Page, stl: Buffer, job: Job, engines = [{ name: 'trellis', views: false }]) {
  const sent: Record<string, unknown>[] = [];
  const calls: string[] = [];
  await page.route(`${BRIDGE}/**`, async (route: Route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (request.method() === 'OPTIONS') return route.fulfill({ status: 204, headers: CORS });
    calls.push(`${request.method()} ${path}`);
    if (path === '/health') {
      return route.fulfill({
        headers: CORS,
        json: {
          ok: true,
          bridge: '0.1.0',
          busy: false,
          figurine_ready: true,
          figurine_views: false,
          figurine_busy: false,
          figurine_engines: engines,
        },
      });
    }
    if (request.headers()['x-gkod-pairing'] !== CODE) {
      return route.fulfill({ status: 401, headers: CORS, json: { error: 'pairing', message: 'Wrong pairing code.' } });
    }
    if (path === '/figurine' && request.method() === 'POST') {
      sent.push(request.postDataJSON());
      return route.fulfill({ status: 202, headers: CORS, json: { job_id: JOB, state: 'running' } });
    }
    if (path === `/figurine/${JOB}`) {
      job.polls += 1;
      return route.fulfill({ headers: CORS, json: status(job) });
    }
    if (path === `/figurine/${JOB}/result`) {
      return route.fulfill({ headers: { ...CORS, 'content-type': 'model/stl' }, body: job.parts?.plate ?? stl });
    }
    const view = /^\/figurine\/[0-9a-f]{32}\/result\/(assembled|exploded)$/.exec(path)?.[1] as 'assembled' | 'exploded' | undefined;
    if (view && job.parts) return route.fulfill({ headers: { ...CORS, 'content-type': 'model/stl' }, body: job.parts[view] });
    if (path === `/figurine/${JOB}/cancel`) {
      job.cancelled = true;
      return route.fulfill({ headers: CORS, json: { cancelled: true } });
    }
    return route.fulfill({ status: 404, headers: CORS, json: { error: 'no-job' } });
  });
  return { sent, calls };
}

async function toPictureScreen(page: Page, words: string) {
  await page.goto('#/make');
  await page.getByRole('radio', { name: /A figurine/ }).check();
  await expect(page.getByText(/The 3D step runs on the owner's Mac\. It is on now, with nobody waiting\./)).toBeVisible();
  await page.getByLabel('Describe the figurine you want to print').fill(words);
  await page.locator('.prompt-bar input[type=file]').setInputFiles({ name: 'disc.png', mimeType: 'image/png', buffer: picture() });
  await expect(page.getByRole('img', { name: 'Your picture' })).toBeVisible();
  await page.getByRole('button', { name: 'Make it' }).click();
  await expect(page.getByText('Step 1 of 2: picture and settings')).toBeVisible();
}

async function pair(page: Page) {
  await page.getByRole('button', { name: 'Make the figurine' }).click();
  await page.getByRole('textbox', { name: 'Pairing code' }).fill(CODE);
  await page.getByRole('button', { name: 'Use code' }).click();
}

test('makes a figurine on the bridge, shows its progress, then checks, scales and slices it', async ({ page }, info) => {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  const stl = standIn(info.outputPath());
  const job: Job = { polls: 0, finishAfter: 8, cancelled: false };
  const { sent } = await playBridge(page, stl, job);

  await toPictureScreen(page, 'a round clay bird riding a wooden sled');
  await expect(page.getByRole('heading', { name: 'Round clay bird riding a wooden sled' })).toBeVisible();
  // the public engine only: this bridge has no Hunyuan
  await expect(page.getByLabel(/GKod figurine \(TRELLIS\.2, free to use\)/)).toBeChecked();
  await expect(page.getByLabel(/Hunyuan/)).toHaveCount(0);
  await expect(page.getByText('The free engine reads the main picture only, for now.')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Add a back view' })).toHaveAttribute('aria-disabled', 'true');
  await expect(page.getByLabel(/Split into parts/)).not.toBeChecked();
  await expect(page.getByLabel(/Upright on an oval plinth/)).toBeChecked();
  await expect(page.getByText('About 15 minutes', { exact: true })).toBeVisible();
  await page.getByLabel(/Carve painted lines/).check();
  await expect(page.getByText('About 16 minutes', { exact: true })).toBeVisible();

  await pair(page);
  await expect(page).toHaveURL(new RegExp(`#/figurine/${JOB}$`));
  await expect(page.getByText('Step 2 of 2: making the figurine')).toBeVisible();
  const steps = page.getByRole('list', { name: 'Steps' });
  await expect(steps.getByRole('listitem')).toHaveCount(5);
  await expect(steps.getByRole('listitem').filter({ hasText: 'Making the 3D shape, running' })).toBeVisible();
  await expect(page.getByRole('progressbar', { name: 'Figurine progress' })).toBeVisible();
  await expect(page.getByText(/^Time so far \d+:\d\d$/)).toBeVisible();
  await expect(page.getByRole('button', { name: 'Stop' })).toBeVisible();
  await expect(page.getByText('You can close this tab and come back; it keeps going.')).toBeVisible();

  // then the result, checked here
  await expect(page.getByRole('heading', { name: 'Needs supports' })).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText('Figurine · Version 1')).toBeVisible();
  await expect(page.getByText(/^60 x 37\.2 x 51 mm, 2,598 triangles\. Steep overhang at/)).toBeVisible();
  await expect(page.getByText(/then TRELLIS\.2 on the owner's Mac in/)).toBeVisible();
  const print = page.getByRole('region', { name: 'Print', exact: true });
  await expect(print.getByLabel('Print with supports')).toBeChecked();
  await expect(print.getByRole('button', { name: 'Slice for my printer' })).not.toHaveAttribute('aria-disabled', 'true');

  // twice as tall: scaled here and checked again
  await page.getByRole('spinbutton', { name: 'Height in millimetres' }).fill('102');
  await page.getByRole('spinbutton', { name: 'Height in millimetres' }).press('Enter');
  await expect(page.getByText(/^120(\.\d)? x 74\.4 x 102 mm, 2,598 triangles\. Steep overhang at 63\.\d mm height$/)).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText(/Footprint 120 × 74 mm\./)).toBeVisible();

  const [file] = await Promise.all([page.waitForEvent('download'), page.getByRole('button', { name: 'Download STL' }).click()]);
  expect(file.suggestedFilename()).toBe('round_clay_bird_riding_a_wooden_sled_102mm.stl');
  const saved = await readFile(await file.path());
  expect(saved.length).toBe(stl.length);

  await print.getByRole('button', { name: 'Slice for my printer' }).click();
  await expect(print.getByRole('button', { name: 'Download G-code' })).toBeVisible({ timeout: 90_000 });

  // the checks are open, as in the mockup
  await expect(page.getByRole('button', { name: 'What we checked' })).toHaveAttribute('aria-expanded', 'true');
  await expect(page.getByText('Solid, no holes')).toBeVisible();

  expect(sent).toHaveLength(1);
  expect(sent[0]).toMatchObject({ format: 'stl', engine: 'trellis', mode: 'plinth', ink: 'engrave' });
  expect(sent[0]).not.toHaveProperty('views');
  expect(Buffer.from(String(sent[0]!.image), 'base64').subarray(1, 4).toString()).toBe('PNG');
  expect(errors).toEqual([]);
});

test('makes a figurine in pieces that print with no supports, and says how they go together', async ({ page }, info) => {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  const out = info.outputPath();
  const scad = 'figurine-parts-stand-in.scad';
  const parts: Parts = { plate: standIn(out, scad, 0), assembled: standIn(out, scad, 1), exploded: standIn(out, scad, 2), summary: PARTS_SUMMARY };
  const job: Job = { polls: 0, finishAfter: 8, cancelled: false, parts };
  const { sent, calls } = await playBridge(page, parts.plate, job);

  await toPictureScreen(page, 'a sleepy fox curled up in a teacup');
  // parts is a working choice for the public engine, with its own height and the extra time
  await page.getByLabel(/Split into parts/).check();
  await expect(page.getByText('About 24 minutes', { exact: true })).toBeVisible();
  const height = page.getByRole('spinbutton', { name: 'Height in millimetres' });
  await expect(height).toHaveValue('95');
  await height.fill('120');
  await height.press('Enter');
  await expect(page.getByText(/with TRELLIS\.2, in pieces 120 mm tall/)).toBeVisible();
  await pair(page);
  await expect(page.getByRole('list', { name: 'Steps' }).getByText(/Cuts it into pieces that each print with no supports/)).toBeVisible();

  await expect(page.getByRole('heading', { name: 'Prints with no supports' })).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText('Figurine in 2 pieces')).toBeVisible();
  const views = page.getByRole('group', { name: 'View' });
  await expect(views.getByRole('button', { name: 'Put together' })).toHaveAttribute('aria-pressed', 'true');
  // put together: the head on the body, 22 + 14 mm with its dome
  await expect(page.getByText(/^28 x 19\.6 x 36 mm, 1,818 triangles$/)).toBeVisible();
  await views.getByRole('button', { name: 'Pieces apart' }).click();
  await expect(page.getByText(/^28 x 19\.6 x 50 mm, 1,818 triangles$/)).toBeVisible();
  await views.getByRole('button', { name: 'Print plate' }).click();
  await expect(page.getByText(/^64 x 19\.6 x 26 mm, 1,818 triangles$/)).toBeVisible();

  // the assembly guide and the size, which is not changed here
  await expect(page.getByRole('listitem').filter({ hasText: 'Push the 4 mm peg on Part 1 (bottom) into its socket in Part 2 (top) at cut 1.' })).toBeVisible();
  await expect(page.getByText(/120 mm tall when put together, chosen before making/)).toBeVisible();
  await expect(page.getByRole('spinbutton', { name: 'Height in millimetres' })).toHaveCount(0);

  // the plate is what is downloaded and sliced, with no supports
  const [file] = await Promise.all([page.waitForEvent('download'), page.getByRole('button', { name: 'Download STL' }).click()]);
  expect(file.suggestedFilename()).toBe('sleepy_fox_curled_up_in_a_teacup_120mm_parts_plate.stl');
  expect((await readFile(await file.path())).equals(parts.plate)).toBe(true);
  const print = page.getByRole('region', { name: 'Print', exact: true });
  await expect(print.getByLabel('Print with supports')).not.toBeChecked();
  await print.getByRole('button', { name: 'Slice for my printer' }).click();
  await expect(print.getByRole('button', { name: 'Download G-code' })).toBeVisible({ timeout: 90_000 });

  expect(sent[0]).toMatchObject({ engine: 'trellis', mode: 'parts', height: 120, ink: 'off' });
  expect(calls).toContain(`GET /figurine/${JOB}/result/assembled`);
  expect(calls).toContain(`GET /figurine/${JOB}/result/exploded`);
  expect(errors).toEqual([]);
});

test('says plainly which piece still sags', async ({ page }, info) => {
  const out = info.outputPath();
  // the one-piece stand-in has a sagging beak: played as the top piece of a parts job
  const sagging = standIn(out);
  const summary = {
    ...PARTS_SUMMARY,
    all_pass: false,
    pieces: [PARTS_SUMMARY.pieces[0], { ...PARTS_SUMMARY.pieces[1], passes: false, sag_area_mm2: 21 }],
    still_sagging: [{ name: 'part2-top', sag_area_mm2: 21 }],
  };
  const job: Job = { polls: 0, finishAfter: 3, cancelled: false, parts: { plate: sagging, assembled: sagging, exploded: sagging, summary } };
  await playBridge(page, sagging, job);
  await toPictureScreen(page, 'an owl wearing reading glasses');
  await page.getByLabel(/Split into parts/).check();
  await pair(page);
  await expect(page.getByRole('heading', { name: 'Part 2 (top) still sags' })).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText(/would sag while printing/).first()).toBeVisible();
});

test('stops a figurine that is still being made', async ({ page }, info) => {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  const job: Job = { polls: 0, finishAfter: 1_000, cancelled: false };
  const { calls, sent } = await playBridge(page, standIn(info.outputPath()), job, [
    { name: 'trellis', views: false },
    { name: 'hunyuan', views: true },
  ]);

  await toPictureScreen(page, 'an owl wearing reading glasses');
  // on the owner's Mac, with Hunyuan set up in the bridge, it is picked first (the owner's demos), still marked
  // owner-only with its licence line, and it takes extra views
  await expect(page.getByLabel(/Hunyuan \(owner only\)/)).toBeChecked();
  await expect(page.getByText(/Only on the owner's Mac, for the owner's own prints: its licence allows no more\./)).toBeVisible();
  await expect(page.getByText('About 6 minutes', { exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Add a back view' })).not.toHaveAttribute('aria-disabled', 'true');
  // the public engine is still one click away, and the pick holds
  await page.getByLabel(/GKod figurine/).check();
  await expect(page.getByText('About 15 minutes', { exact: true })).toBeVisible();
  await pair(page);
  await expect(page.getByRole('button', { name: 'Stop' })).toBeVisible();
  await page.getByRole('button', { name: 'Stop' }).click();
  await expect(page.getByText('Stopped. Nothing is kept.')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Start again' })).toBeVisible();
  expect(calls).toContain(`POST /figurine/${JOB}/cancel`);
  expect(sent[0]).toMatchObject({ engine: 'trellis' });
  expect(errors).toEqual([]);
});

test('says figurines need the local engine when no bridge answers on this computer', async ({ page }) => {
  await page.route(`${BRIDGE}/**`, (route) => route.abort());
  await page.goto('#/make');
  await page.getByRole('radio', { name: /A figurine/ }).check();
  await expect(page.getByRole('heading', { name: 'Figurines need the local engine' })).toBeVisible();
  await expect(page.getByText(/No GKod bridge answered on this computer\./)).toBeVisible();
  await page.locator('.prompt-bar input[type=file]').setInputFiles({ name: 'disc.png', mimeType: 'image/png', buffer: picture() });
  await expect(page.getByRole('img', { name: 'Your picture' })).toBeVisible();
  await page.getByRole('button', { name: 'Make it' }).click();
  await expect(page.getByText('Figurines need the local engine on the owner’s Mac, so they cannot be made from this page.')).toBeVisible();
  // parts still work
  await page.getByRole('radio', { name: /A part/ }).check();
  await expect(page.getByLabel('Describe the part you want to print')).toBeVisible();
});

// The public site, served from the build under its real address: the page never calls this computer on its own.
const SITE = 'https://shriyamgera.github.io/gkod/';
const DIST = join(ROOT, 'app/dist');

async function servePublicSite(context: BrowserContext) {
  const bridgeCalls: string[] = [];
  await context.route(`${SITE}**`, (route) => {
    const path = new URL(route.request().url()).pathname.replace(/^\/gkod\//, '') || 'index.html';
    return route.fulfill({ path: join(DIST, extname(path) ? path : 'index.html') });
  });
  await context.route(`${BRIDGE}/**`, (route) => {
    bridgeCalls.push(route.request().url());
    return route.abort();
  });
  return bridgeCalls;
}

test('on the public site a visitor is not offered figurines, and the figurine page says what they need', async ({ browser }) => {
  const context = await browser.newContext();
  const bridgeCalls = await servePublicSite(context);
  const page = await context.newPage();
  await page.goto(`${SITE}#/make`);
  await expect(page.getByLabel('Describe the part you want to print')).toBeVisible();
  await expect(page.getByRole('radio', { name: /A figurine/ })).toHaveCount(0);
  await page.goto(`${SITE}#/figurine`);
  await expect(page.getByRole('heading', { name: 'Figurines need the local engine' })).toBeVisible();
  await expect(page.getByText(/so figurines cannot be made from this page\. Parts still work\./)).toBeVisible();
  // only the owner gets a button to look for the bridge
  await expect(page.getByRole('button', { name: /Look for the figurine engine/ })).toHaveCount(0);
  expect(bridgeCalls).toEqual([]);

  // the owner opens the site with ?bridge
  await page.goto(`${SITE}?bridge#/make`);
  await page.getByRole('radio', { name: /A figurine/ }).check();
  await expect(page.getByText('Your browser may ask to let this page reach apps on this device.')).toBeVisible();
  expect(bridgeCalls).toEqual([]);
  await page.getByRole('button', { name: 'Look for the figurine engine on this Mac' }).click();
  await expect(page.getByText(/No GKod bridge answered on this computer\./)).toBeVisible();
  expect(bridgeCalls).toEqual([`${BRIDGE}/health`]);
  await context.close();
});
