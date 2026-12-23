import { expect, type Page, type Route, test } from '@playwright/test';

// The home page in the built site: the headline numbers, the saved pairs, "Try it live" and the ways into the maker.
// Hugging Face is played by the test and no model is ever downloaded: any request the test does not answer itself
// cannot even find the host.
test.use({ launchOptions: { args: ['--host-resolver-rules=MAP huggingface.co ~NOTFOUND'] } });

const TRAINED = 'https://huggingface.co/shriyamgera/gkod-1.5b-browser-int8/resolve/main/';
const BASE = 'https://huggingface.co/shriyamgera/qwen2.5-coder-1.5b-instruct-browser-int8/resolve/main/';

async function quiet(page: Page) {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  // nothing on this computer answers during the test (no GKod API, no local bridge)
  await page.route('http://127.0.0.1:8000/**', (route) => route.abort());
  await page.route('http://127.0.0.1:8765/**', (route) => route.abort());
  return errors;
}

// Hugging Face, answering nothing: each request is held, so a model download starts and never gets anywhere.
async function holdModelFiles(page: Page) {
  const asked: string[] = [];
  const held: Route[] = [];
  await page.route('https://huggingface.co/**', (route) => {
    asked.push(route.request().url());
    held.push(route);
  });
  return { asked, release: () => Promise.all(held.map((route) => route.abort().catch(() => undefined))) };
}

test('the home page leads with the headline, the before and after numbers and the six saved pairs', async ({ page }) => {
  const errors = await quiet(page);
  const files = await holdModelFiles(page);
  await page.goto('');

  await expect(page.getByRole('heading', { level: 1 })).toHaveText('I trained a small model to design printable 3D parts');
  await expect(page).toHaveTitle(/^GKod/);
  const stats = page.getByRole('group', { name: 'Results on the locked test of 400 requests' });
  await expect(stats).toContainText('Ready to print');
  await expect(stats).toContainText('31.8%');
  await expect(stats).toContainText('86.8%');
  await expect(stats).toContainText('Exactly the right part');
  await expect(stats).toContainText('13.0%');
  await expect(stats).toContainText('27.3%');

  // the big pair opens on the dial knob: the untrained code's error beside our part
  const pair = page.getByRole('region', { name: 'Before vs after training · same request' });
  await expect(pair).toContainText('Design a dial knob for a 4 mm shaft');
  await expect(pair.getByRole('article', { name: 'Before training' })).toContainText('Didn’t compile');
  await expect(pair.getByRole('article', { name: 'Before training' })).toContainText('Line 9: variable "chamfer" not specified');
  await expect(pair.getByRole('article', { name: 'After training' })).toContainText('Ready to print');
  await expect(pair.getByRole('article', { name: 'After training' })).toContainText('32.8 × 32.8 × 19.5 mm · 17 s in Chrome');
  // a chip shows another saved request
  await pair.getByRole('button', { name: 'Wall shelf' }).click();
  await expect(pair.getByRole('button', { name: 'Wall shelf' })).toHaveAttribute('aria-pressed', 'true');
  await expect(pair).toContainText('A wall shelf, 110mm wide');
  await expect(pair.getByRole('article', { name: 'Before training' })).toContainText('Not ready to print');
  await expect(pair.getByRole('article', { name: 'Before training' }).getByRole('img')).toHaveAttribute('alt', /closed box/);

  // all six pairs, each with its before and after
  const results = page.getByRole('region', { name: 'Six requests, both models' });
  await expect(results.locator('.home-mini')).toHaveCount(6);
  await expect(results.locator('.home-side-after .home-st')).toHaveText(Array(6).fill(/Ready to print/));
  await expect(results.locator('[data-status="no-part"]')).toHaveCount(3);
  await expect(results).toContainText('not a random sample');
  // every picture loads
  const pictures = results.getByRole('img');
  await expect(pictures).toHaveCount(9);
  for (const img of await pictures.all()) {
    await img.scrollIntoViewIfNeeded();
    await expect.poll(() => img.evaluate((el: HTMLImageElement) => el.complete && el.naturalWidth > 0)).toBe(true);
  }
  await expect(results).toContainText('12 → 20 of 20');
  await expect(results).toContainText('3 → 20 of 20');
  await expect(results).toContainText('0 → 20 of 20');

  // nothing was downloaded to show any of it
  expect(files.asked).toEqual([]);
  expect(errors).toEqual([]);
});

test('"Try it live" downloads the untrained model first and compares both on the visitor’s request', async ({ page }) => {
  const errors = await quiet(page);
  const files = await holdModelFiles(page);
  await page.goto('#/try');
  await expect(page.getByRole('heading', { name: 'Ask both models yourself' })).toBeFocused();

  const tryIt = page.getByRole('region', { name: 'Ask both models yourself' });
  await expect(tryIt.getByText('Both models, a one-time download of about 3.8 GB.')).toBeVisible();
  await expect(tryIt.getByText('About 1.9 GB, once.')).toBeVisible();
  // an empty box asks for words first
  await tryIt.getByRole('button', { name: 'Compare live' }).click();
  await expect(tryIt.getByRole('alert')).toHaveText('Type a part to print, or pick one below.');
  expect(files.asked).toEqual([]);

  await tryIt.getByRole('button', { name: 'Cable clip' }).click();
  await expect(tryIt.getByLabel('Your request for both models')).toHaveValue('Cable clip');
  await tryIt.getByRole('button', { name: 'Compare live' }).click();

  await expect(tryIt.getByText('“Cable clip”')).toBeVisible();
  const before = tryIt.getByRole('region', { name: 'Before training' });
  const after = tryIt.getByRole('region', { name: 'After training (GKod)' });
  await expect(before).toHaveAttribute('data-step', 'downloading');
  await expect(before.getByRole('progressbar', { name: 'Downloading the untrained model' })).toBeVisible();
  await expect(after).toHaveAttribute('data-step', 'waiting');
  await expect(after).toContainText('Waiting its turn');
  await expect(tryIt.getByRole('button', { name: 'Comparing' })).toBeVisible();
  // the untrained model's files were asked for, and only those
  await expect.poll(() => files.asked.length).toBeGreaterThan(0);
  expect(files.asked.every((url) => url.startsWith(BASE))).toBe(true);
  expect(files.asked.some((url) => url.startsWith(TRAINED))).toBe(false);

  await tryIt.getByRole('button', { name: 'Stop' }).click();
  await expect(before).toHaveAttribute('data-step', 'stopped');
  await expect(after).toHaveAttribute('data-step', 'stopped');
  await expect(tryIt.getByRole('button', { name: 'Compare live' })).toBeVisible();
  await files.release();
  expect(errors).toEqual([]);
});

test('"Only my fine-tuned model" opens the maker with the request and our model, which asks before it downloads', async ({ page }) => {
  const errors = await quiet(page);
  const files = await holdModelFiles(page);
  await page.goto('#/try');
  const tryIt = page.getByRole('region', { name: 'Ask both models yourself' });
  await tryIt.getByLabel('Your request for both models').fill('a block 30 x 20 x 10 mm');
  await tryIt.getByLabel(/Only my fine-tuned model/).check();
  await tryIt.getByRole('button', { name: 'Open the maker' }).click();

  await expect(page).toHaveURL(/#\/make$/);
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('What do you want to print?');
  await expect(page.getByLabel('Describe the part you want to print')).toHaveValue('a block 30 x 20 x 10 mm');
  await expect(page.getByText('Engine: GKod model, fine-tuned, runs in this browser')).toBeVisible();
  const panel = page.getByRole('region', { name: 'Our model' });
  await expect(panel.getByRole('button', { name: /^Download our model/ })).toBeVisible();
  expect(files.asked).toEqual([]);
  expect(errors).toEqual([]);
});

test('the header, the maker band and old links all still lead where they should', async ({ page }) => {
  const errors = await quiet(page);
  const files = await holdModelFiles(page);
  await page.goto('');
  const nav = page.getByRole('navigation', { name: 'Main' });

  await nav.getByRole('link', { name: 'Results' }).click();
  await expect(page).toHaveURL(/#\/results$/);
  await expect(page.getByRole('heading', { name: 'Six requests, both models' })).toBeFocused();
  await nav.getByRole('link', { name: 'How it’s built' }).click();
  await expect(page.getByRole('heading', { name: 'From data to your browser' })).toBeFocused();
  // the same link again, with no change of address, still goes there
  await page.evaluate(() => window.scrollTo(0, 0));
  await nav.getByRole('link', { name: 'How it’s built' }).click();
  await expect(page.getByRole('heading', { name: 'From data to your browser' })).toBeInViewport();

  // the maker band opens an example, and "All examples" opens the maker at its list
  const band = page.getByRole('region', { name: 'Just want to print something?' });
  await band.getByRole('link', { name: '20 mm test cube' }).click();
  await expect(page).toHaveURL(/#\/part\/test_cube$/);
  await expect(page.getByRole('heading', { level: 1, name: 'Test cube' })).toBeVisible();
  await page.getByRole('link', { name: '← All examples' }).click();
  await expect(page).toHaveURL(/#\/make$/);
  await expect(page.getByRole('heading', { name: 'Or open an example' })).toBeFocused();

  // "Make a part" is the current page on the maker, and moves focus to the prompt there
  await expect(nav.getByRole('link', { name: 'Make a part' })).toHaveAttribute('aria-current', 'page');
  await nav.getByRole('link', { name: 'Make a part' }).click();
  await expect(page.getByLabel('Describe the part you want to print')).toBeFocused();

  // the wordmark goes home; notices stay in the footer; the old before and after address still works
  await page.getByRole('link', { name: 'GKod, home' }).click();
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('I trained a small model to design printable 3D parts');
  await page.getByRole('contentinfo').getByRole('link', { name: 'Third-party notices' }).click();
  await expect(page).toHaveURL(/#\/notices$/);
  await page.goto('#/compare');
  await expect(page.getByRole('heading', { level: 1, name: 'Before vs after training' })).toBeVisible();
  expect(files.asked).toEqual([]);
  expect(errors).toEqual([]);
});
