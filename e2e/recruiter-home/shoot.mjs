// Screenshots of the home page (full page, at desktop and phone width) and of the maker, from the build in app/dist
// (npm run build first), as a visitor of the public site sees them. Nothing on this computer is called and no model is
// downloaded: home-try-running is "Try it yourself" comparing, just after Compare, with the download held at its start.
//
//   node e2e/recruiter-home/shoot.mjs
import { extname, join, resolve } from 'node:path';
import { chromium } from '@playwright/test';

const ROOT = resolve(import.meta.dirname, '../..');
const DIST = join(ROOT, 'app/dist');
const SHOTS = resolve(import.meta.dirname);
const SITE = 'https://shriyamgera.github.io/gkod/';

const browser = await chromium.launch({ channel: 'chrome' });

async function shot(name, { width, height, hash = '', full = true, wait = 'h1', running = false }) {
  const context = await browser.newContext({ viewport: { width, height }, deviceScaleFactor: 1, reducedMotion: 'reduce' });
  await context.route(`${SITE}**`, (route) => {
    const path = new URL(route.request().url()).pathname.replace(/^\/gkod\//, '') || 'index.html';
    return route.fulfill({ path: join(DIST, extname(path) ? path : 'index.html') });
  });
  await context.route('http://127.0.0.1:*/**', (route) => route.abort());
  // Hugging Face answers nothing: a download that starts is held, and nothing is fetched
  const held = [];
  await context.route('https://huggingface.co/**', (route) => (running ? held.push(route) : route.abort()));
  const page = await context.newPage();
  await page.goto(`${SITE}${hash}`);
  await page.locator(wait).first().waitFor();
  // every picture loaded, lazy ones included
  await page.evaluate(async () => {
    for (const img of document.images) img.loading = 'eager';
    await Promise.all([...document.images].map((img) => (img.complete ? null : new Promise((done) => img.addEventListener('load', done, { once: true })))));
  });
  if (running) {
    await page.getByRole('button', { name: 'Cable clip' }).click();
    await page.getByLabel(/Compare with the untrained model/).check();
    await page.getByRole('button', { name: 'Compare', exact: true }).click();
    await page.locator('.compare-base[data-step="downloading"]').waitFor();
  }
  await page.waitForTimeout(400);
  if (running) await page.locator('#try-heading').evaluate((el) => el.closest('section').scrollIntoView());
  await page.screenshot({ path: join(SHOTS, `${name}.png`), fullPage: full });
  for (const route of held) await route.abort().catch(() => {});
  await context.close();
}

try {
  await shot('home-desktop', { width: 1280, height: 900 });
  await shot('home-phone', { width: 390, height: 844 });
  await shot('home-try-running', { width: 1280, height: 1500, hash: '#/try', full: false, running: true });
  await shot('make-desktop', { width: 1280, height: 900, hash: '#/make', wait: '.engine-pick' });
  await shot('make-phone', { width: 390, height: 844, hash: '#/make', wait: '.engine-pick' });
  console.log('shots in', SHOTS);
} finally {
  await browser.close();
}
