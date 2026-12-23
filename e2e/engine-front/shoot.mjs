// Screenshots of the start screen's engine picker, from the build in app/dist (npm run build first): as a visitor of
// the public site sees it (one engine, a single line) at desktop and phone width, and as the owner sees it with our
// model found on this Mac (a choice of two). The GKod API is played here; nothing is downloaded.
//
//   node e2e/engine-front/shoot.mjs
import { extname, join, resolve } from 'node:path';
import { chromium } from '@playwright/test';

const ROOT = resolve(import.meta.dirname, '../..');
const DIST = join(ROOT, 'app/dist');
const SHOTS = resolve(import.meta.dirname);
const SITE = 'https://shriyamgera.github.io/gkod/';
const API = 'http://127.0.0.1:8000';

const browser = await chromium.launch({ channel: 'chrome' });

async function shot(name, { width, height, owner = false }) {
  const context = await browser.newContext({ viewport: { width, height }, deviceScaleFactor: 1 });
  await context.route(`${SITE}**`, (route) => {
    const path = new URL(route.request().url()).pathname.replace(/^\/gkod\//, '') || 'index.html';
    return route.fulfill({ path: join(DIST, extname(path) ? path : 'index.html') });
  });
  await context.route('http://127.0.0.1:8765/**', (route) => route.abort());
  await context.route(`${API}/**`, (route) => {
    if (!owner) return route.abort();
    const cors = { 'Access-Control-Allow-Origin': 'https://shriyamgera.github.io', 'Access-Control-Allow-Private-Network': 'true' };
    if (route.request().method() === 'OPTIONS') return route.fulfill({ status: 204, headers: cors });
    return route.fulfill({ status: 200, headers: cors, json: { model: 'run1-insurance-s0000699', on: true, ready: true, busy: false } });
  });
  const page = await context.newPage();
  // the owner has found our model on this Mac before, so the page looks for it on its own
  if (owner) await page.addInitScript(() => localStorage.setItem('gkod.modelSeen', '1'));
  await page.goto(`${SITE}#/make`);
  await page.locator('.engine-pick').waitFor();
  if (owner) await page.getByText(/GKod model found|Words only/).first().waitFor();
  await page.waitForTimeout(300);
  await page.screenshot({ path: join(SHOTS, `${name}.png`), clip: { x: 0, y: 0, width, height } });
  await context.close();
}

try {
  await shot('start-desktop', { width: 1280, height: 900 });
  await shot('start-phone', { width: 390, height: 844 });
  await shot('start-desktop-owner', { width: 1280, height: 900, owner: true });
  await shot('start-phone-owner', { width: 390, height: 844, owner: true });
  console.log('shots in', SHOTS);
} finally {
  await browser.close();
}
