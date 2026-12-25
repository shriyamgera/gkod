// Records the short demo of the built site: a saved answer of our own model opens with no download, two sizes change by
// slider, the print checks pass, and the part is sliced for the default printer. Nothing is faked: every step is the
// real site doing its work, at its real speed, with pauses only so a viewer can follow.
//
//   npm run build && npm run demo:video     (writes docs/demo.mp4 and docs/demo.gif; needs ffmpeg and Google Chrome)
import { execFileSync, spawn } from 'node:child_process';
import { mkdtemp, readdir, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { chromium } from '@playwright/test';

const ROOT = resolve(import.meta.dirname, '../..');
const OUT = join(ROOT, 'docs');
const PORT = 4319;
const BASE = `http://127.0.0.1:${PORT}/gkod/`;
const SIZE = { width: 1280, height: 800 };
const EXAMPLE = 'Battery organizer';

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

async function moveSlider(page, name, presses, key) {
  const slider = page.getByRole('slider', { name, exact: true });
  await slider.scrollIntoViewIfNeeded();
  await slider.focus();
  for (let i = 0; i < presses; i += 1) {
    await slider.press(key);
    await pause(250);
  }
  await page.getByRole('heading', { name: 'Ready to print' }).waitFor({ timeout: 60_000 });
}

const server = spawn('npm', ['run', 'preview', '--workspace', 'app', '--', '--port', String(PORT), '--strictPort', '--host', '127.0.0.1'], {
  cwd: ROOT,
  stdio: 'ignore',
  detached: true,
});
const videoDir = await mkdtemp(join(tmpdir(), 'gkod-demo-'));
try {
  await waitForServer(BASE);
  const browser = await chromium.launch({ channel: 'chrome' });
  const context = await browser.newContext({ viewport: SIZE, recordVideo: { dir: videoDir, size: SIZE } });
  const page = await context.newPage();

  await page.goto(`${BASE}#/make`);
  const made = page.getByRole('button', { name: /parts the GKod model made/ });
  await made.click();
  await made.scrollIntoViewIfNeeded();
  await pause(2500);
  await page.getByRole('link', { name: new RegExp(`^${EXAMPLE}`) }).click();
  await page.getByRole('heading', { name: 'Ready to print' }).waitFor({ timeout: 60_000 });
  await pause(2500);

  await page.getByRole('button', { name: /^Show all/ }).click();
  await moveSlider(page, 'Column count', 2, 'ArrowLeft');
  await pause(1500);
  await moveSlider(page, 'Row count', 1, 'ArrowLeft');
  await pause(2000);

  const print = page.getByRole('region', { name: 'Print', exact: true });
  await print.scrollIntoViewIfNeeded();
  await pause(800);
  await print.getByRole('button', { name: 'Slice for my printer' }).click();
  await print.getByRole('button', { name: 'Download G-code' }).waitFor({ timeout: 90_000 });
  await pause(3000);

  await context.close();
  await browser.close();

  const [video] = (await readdir(videoDir)).filter((name) => name.endsWith('.webm'));
  const webm = join(videoDir, video);
  execFileSync('ffmpeg', ['-y', '-loglevel', 'error', '-i', webm, '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-crf', '28', '-movflags', '+faststart', join(OUT, 'demo.mp4')]);
  execFileSync('ffmpeg', [
    '-y', '-loglevel', 'error', '-i', webm,
    '-vf', 'fps=8,scale=800:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=96[p];[b][p]paletteuse=dither=bayer:bayer_scale=4',
    join(OUT, 'demo.gif'),
  ]);
  console.log(`wrote ${OUT}/demo.mp4 and demo.gif`);
} finally {
  process.kill(-server.pid);
  await rm(videoDir, { recursive: true, force: true });
}
