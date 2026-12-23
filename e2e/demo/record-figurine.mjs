// Records the short figurine demo of the built site: a picture and the settings, then a figurine that was really made
// on the owner's Mac, opened on the Figurine screen, checked, made taller and sliced in the browser.
//
// The bridge's answers are replayed by this script, as in e2e/figurine.spec.ts, from a job that already ran: the mesh
// is that job's real output and the time shown is the time it really took. So the minutes of the 3D step are skipped,
// and everything after it (the viewer, the print checks, the new height and the slicer) is the real site at its real
// speed. The MP4 is the whole run; the GIF cuts the wait while it slices. The mesh and the picture are the owner's
// files, given on the command line; neither file is in the repository, only the recording of them.
//
//   npm run build && node e2e/demo/record-figurine.mjs --mesh <figurine.stl> --picture <picture.jpg> --seconds <job s>
//   (writes docs/figurine.mp4 and docs/figurine.gif; needs ffmpeg and Google Chrome)
import { execFileSync, spawn } from 'node:child_process';
import { readFile, mkdtemp, readdir, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { basename, join, resolve } from 'node:path';
import { parseArgs } from 'node:util';
import { chromium } from '@playwright/test';

const { values } = parseArgs({
  options: {
    mesh: { type: 'string' },
    picture: { type: 'string' },
    seconds: { type: 'string' },
    words: { type: 'string', default: 'a round clay bird riding a wooden sled' },
  },
});
if (!values.mesh || !values.picture || !values.seconds) {
  console.error('usage: node e2e/demo/record-figurine.mjs --mesh <figurine.stl> --picture <picture> --seconds <job seconds>');
  process.exit(2);
}

const ROOT = resolve(import.meta.dirname, '../..');
const OUT = join(ROOT, 'docs');
const PORT = 4319;
const ORIGIN = `http://127.0.0.1:${PORT}`;
const BASE = `${ORIGIN}/gkod/`;
const BRIDGE = 'http://127.0.0.1:8765';
const SIZE = { width: 1280, height: 800 };
const JOB = '5d2b7c4e9a1f4e0b8c3d6a7f1e2b9c40';
const CODE = 'ABCD-EFGH-JKMN';
const CORS = {
  'Access-Control-Allow-Origin': ORIGIN,
  'Access-Control-Allow-Methods': 'GET, POST',
  'Access-Control-Allow-Headers': 'Content-Type, X-GKod-Pairing',
  'Access-Control-Allow-Private-Network': 'true',
};
const STEPS = ['cutout', 'shape', 'surface', 'cleanup', 'check'];
const LABELS = ['Cutting out the picture', 'Making the 3D shape', 'Adding the surface', 'Cleaning up the mesh', 'Checking it will print'];

const stl = await readFile(values.mesh);
const picture = await readFile(values.picture);
const jobMs = Math.round(Number(values.seconds) * 1000);
const pause = (ms) => new Promise((done) => setTimeout(done, ms));

async function waitForServer(url, ms = 60_000) {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    try {
      if ((await fetch(url)).ok) return;
    } catch {}
    await pause(300);
  }
  throw new Error(`The preview server did not answer at ${url}`);
}

// The finished job, as bridge/gkod_bridge/figurine.py answers it.
const done = {
  job_id: JOB,
  state: 'done',
  step: 'check',
  pct: 100,
  steps: STEPS.map((name, i) => ({ name, label: LABELS[i], pct: 100 })),
  ms: jobMs,
  result: { format: 'stl', bytes: stl.length },
  error: null,
};

async function replayBridge(page) {
  await page.route(`${BRIDGE}/**`, async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (request.method() === 'OPTIONS') return route.fulfill({ status: 204, headers: CORS });
    if (path === '/health') {
      return route.fulfill({
        headers: CORS,
        json: { ok: true, bridge: '0.1.0', busy: false, figurine_ready: true, figurine_views: false, figurine_busy: false, figurine_engines: [{ name: 'trellis', views: false }] },
      });
    }
    if (request.headers()['x-gkod-pairing'] !== CODE) return route.fulfill({ status: 401, headers: CORS, json: { error: 'pairing', message: 'Wrong pairing code.' } });
    if (path === '/figurine' && request.method() === 'POST') return route.fulfill({ status: 202, headers: CORS, json: { job_id: JOB, state: 'running' } });
    if (path === `/figurine/${JOB}`) return route.fulfill({ headers: CORS, json: done });
    if (path === `/figurine/${JOB}/result`) return route.fulfill({ headers: { ...CORS, 'content-type': 'model/stl' }, body: stl });
    return route.fulfill({ status: 404, headers: CORS, json: { error: 'no-job' } });
  });
}

const server = spawn('npm', ['run', 'preview', '--workspace', 'app', '--', '--port', String(PORT), '--strictPort', '--host', '127.0.0.1'], {
  cwd: ROOT,
  stdio: 'ignore',
  detached: true,
});
const videoDir = await mkdtemp(join(tmpdir(), 'gkod-figurine-demo-'));
try {
  await waitForServer(BASE);
  const browser = await chromium.launch({ channel: 'chrome' });
  const context = await browser.newContext({ viewport: SIZE, recordVideo: { dir: videoDir, size: SIZE } });
  const page = await context.newPage();
  const start = Date.now();
  await replayBridge(page);

  // the picture and the words
  await page.goto(`${BASE}#/make`);
  await page.getByRole('radio', { name: /A figurine/ }).check();
  await page.getByText(/The 3D step runs on the owner's Mac\./).waitFor();
  await pause(1200);
  await page.getByLabel('Describe the figurine you want to print').pressSequentially(values.words, { delay: 25 });
  await page.locator('.prompt-bar input[type=file]').setInputFiles({ name: basename(values.picture), mimeType: /\.png$/i.test(values.picture) ? 'image/png' : 'image/jpeg', buffer: picture });
  await page.getByRole('img', { name: 'Your picture' }).waitFor();
  await pause(1200);
  await page.getByRole('button', { name: 'Make it' }).click();

  // the settings: the public engine, the stand, the carving and the parts choice
  await page.getByText('Step 1 of 2: picture and settings').waitFor();
  await pause(3500);
  await page.getByRole('button', { name: 'Make the figurine' }).click();
  await page.getByRole('textbox', { name: 'Pairing code' }).fill(CODE);
  await page.getByRole('button', { name: 'Use code' }).click();

  // the result, checked in the browser
  await page.getByRole('heading', { name: /Needs supports|Ready to print/ }).waitFor({ timeout: 120_000 }).catch(async (e) => {
    if (process.env.DEMO_SHOT) await page.screenshot({ path: process.env.DEMO_SHOT, fullPage: true });
    throw e;
  });
  await pause(2500);
  const canvas = page.locator('canvas').first();
  const box = await canvas.boundingBox();
  if (box) {
    const y = box.y + box.height / 2;
    await page.mouse.move(box.x + box.width / 2, y);
    await page.mouse.down();
    for (let i = 1; i <= 30; i += 1) {
      await page.mouse.move(box.x + box.width / 2 + i * 9, y, { steps: 2 });
      await pause(40);
    }
    await page.mouse.up();
  }
  await pause(1500);

  // taller: scaled and checked again
  const height = page.getByRole('spinbutton', { name: 'Height in millimetres' });
  await height.scrollIntoViewIfNeeded();
  await height.fill('120');
  await height.press('Enter');
  await page.getByText(/ x 120 mm, /).waitFor({ timeout: 60_000 });
  await pause(2000);

  // sliced for the owner's printer, with supports
  const print = page.getByRole('region', { name: 'Print', exact: true });
  await print.scrollIntoViewIfNeeded();
  await pause(800);
  await print.getByRole('button', { name: 'Slice for my printer' }).click();
  const sliceFrom = (Date.now() - start) / 1000 + 3;
  await print.getByRole('button', { name: 'Download G-code' }).waitFor({ timeout: 150_000 });
  const sliceTo = (Date.now() - start) / 1000 - 1;
  console.log(`sliced in ${(sliceTo - sliceFrom + 4).toFixed(0)} s`);
  await pause(3000);

  await context.close();
  await browser.close();

  const [video] = (await readdir(videoDir)).filter((name) => name.endsWith('.webm'));
  const webm = join(videoDir, video);
  execFileSync('ffmpeg', ['-y', '-loglevel', 'error', '-i', webm, '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-crf', '28', '-movflags', '+faststart', join(OUT, 'figurine.mp4')]);
  execFileSync('ffmpeg', [
    '-y', '-loglevel', 'error', '-i', webm,
    '-vf', `fps=6,select='not(between(t,${sliceFrom.toFixed(2)},${sliceTo.toFixed(2)}))',setpts=N/6/TB,scale=720:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=64[p];[b][p]paletteuse=dither=bayer:bayer_scale=5`,
    join(OUT, 'figurine.gif'),
  ]);
  console.log(`wrote ${OUT}/figurine.mp4 and figurine.gif`);
} finally {
  process.kill(-server.pid);
  await rm(videoDir, { recursive: true, force: true });
}
