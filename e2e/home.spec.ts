import { expect, type Page, type Route, test } from '@playwright/test';

// The home page in the built site: the headline numbers, the saved pairs, "Try it yourself" and the ways into the maker.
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

test('the home page leads with one request before and after training, and the two test numbers', async ({ page }) => {
  const errors = await quiet(page);
  const files = await holdModelFiles(page);
  await page.goto('');

  await expect(page.getByRole('heading', { level: 1 })).toHaveText('I trained a small model to design printable 3D parts');
  await expect(page).toHaveTitle(/^GKod/);

  // it opens on the wall shelf, both answers with their picture
  const pair = page.getByRole('region', { name: 'Before and after training' });
  const before = pair.getByRole('article', { name: 'Before training' });
  const after = pair.getByRole('article', { name: 'After training' });
  await expect(pair).toContainText('A wall shelf, 110mm wide');
  await expect(before).toContainText('Not ready to print');
  await expect(before.getByRole('img')).toHaveAttribute('alt', /closed box/);
  await expect(after).toContainText('Ready to print');
  await expect(after).toContainText('110 × 61 × 50 mm');

  // each chip shows its request, with every picture loaded; three untrained answers gave no part
  await expect(pair.getByText('Picked examples')).toBeVisible();
  const chips = pair.getByRole('button');
  await expect(chips).toHaveCount(6);
  let noPart = 0;
  for (const chip of await chips.all()) {
    await chip.click();
    await expect(chip).toHaveAttribute('aria-pressed', 'true');
    await expect(after).toContainText('Ready to print');
    if (await before.getByText('No part', { exact: true }).first().isVisible()) noPart += 1;
    for (const img of await pair.getByRole('img').all()) {
      await expect.poll(() => img.evaluate((el: HTMLImageElement) => el.complete && el.naturalWidth > 0)).toBe(true);
    }
  }
  expect(noPart).toBe(3);
  await pair.getByRole('button', { name: 'Dial knob' }).click();
  await expect(before).toContainText('Didn’t compile');

  const stats = page.getByRole('group', { name: 'Before and after training, on 400 locked test prompts' });
  await expect(stats).toContainText(/Ready to print.*31\.8%.*86\.8%/);
  await expect(stats).toContainText(/Exactly the right part.*13%.*27\.3%/);

  // the rest is closed until asked for
  const how = page.getByRole('region', { name: 'How it works' });
  await expect(how.getByText('8-bit copies of both models')).toBeHidden();
  await how.getByRole('heading', { name: 'How it works' }).click();
  await expect(how).toContainText('compiled 12 → 20, passed the print checks 3 → 20, had the sizes asked for 0 → 20, exactly the right part 0 → 2');
  await expect(how.getByRole('link', { name: 'Full results and method' })).toBeVisible();

  // nothing was downloaded to show any of it
  expect(files.asked).toEqual([]);
  expect(errors).toEqual([]);
});

test('"Try it yourself" compares when asked: it downloads the untrained model first, then runs both on the visitor’s request', async ({ page }) => {
  const errors = await quiet(page);
  const files = await holdModelFiles(page);
  await page.goto('#/try');
  await expect(page.getByRole('heading', { name: 'Try it yourself' })).toBeFocused();

  const tryIt = page.getByRole('region', { name: 'Try it yourself' });
  // our model is the default; comparing downloads the untrained one too
  await expect(tryIt.getByLabel(/^GKod model.*1\.9 GB download, once/)).toBeChecked();
  await tryIt.getByLabel(/^Compare with the untrained model.*3\.8 GB download, once/).check();
  // an empty box asks for words first
  await tryIt.getByRole('button', { name: 'Compare', exact: true }).click();
  await expect(tryIt.getByRole('alert')).toHaveText('Type a part to print, or pick one below.');
  expect(files.asked).toEqual([]);

  await tryIt.getByRole('button', { name: 'Cable clip' }).click();
  await expect(tryIt.getByLabel('Your part')).toHaveValue('Cable clip');
  await tryIt.getByRole('button', { name: 'Compare', exact: true }).click();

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
  await expect(tryIt.getByRole('button', { name: 'Compare', exact: true })).toBeVisible();
  await files.release();
  expect(errors).toEqual([]);
});

test('the GKod model alone opens the maker with the request, which asks before it downloads', async ({ page }) => {
  const errors = await quiet(page);
  const files = await holdModelFiles(page);
  await page.goto('#/try');
  const tryIt = page.getByRole('region', { name: 'Try it yourself' });
  await tryIt.getByLabel('Your part').fill('a block 30 x 20 x 10 mm');
  await tryIt.getByRole('button', { name: 'Make it' }).click();

  await expect(page).toHaveURL(/#\/make$/);
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('What do you want to print?');
  await expect(page.getByLabel('Describe the part you want to print')).toHaveValue('a block 30 x 20 x 10 mm');
  await expect(page.getByText('The GKod model runs in this browser.')).toBeVisible();
  const panel = page.getByRole('region', { name: 'Our model' });
  await expect(panel.getByRole('button', { name: /^Download our model/ })).toBeVisible();
  expect(files.asked).toEqual([]);
  expect(errors).toEqual([]);
});

test('the header, the examples link and old links all still lead where they should', async ({ page }) => {
  const errors = await quiet(page);
  const files = await holdModelFiles(page);
  await page.goto('');
  const nav = page.getByRole('navigation', { name: 'Main' });

  // the header's link opens the closed section
  await nav.getByRole('link', { name: 'How it works' }).click();
  await expect(page).toHaveURL(/#\/built$/);
  await expect(page.getByRole('heading', { name: 'How it works' })).toBeFocused();
  await expect(page.getByText('8-bit copies of both models')).toBeVisible();
  // the same link again, with no change of address, still goes there and opens it again
  await page.getByRole('heading', { name: 'How it works' }).click();
  await expect(page.getByText('8-bit copies of both models')).toBeHidden();
  await page.evaluate(() => window.scrollTo(0, 0));
  await nav.getByRole('link', { name: 'How it works' }).click();
  await expect(page.getByText('8-bit copies of both models')).toBeVisible();
  await expect(page.getByRole('heading', { name: 'How it works' })).toBeInViewport();
  // an old link to the results lands on the comparison
  await page.goto('#/results');
  await expect(page.getByRole('heading', { name: 'Before and after training' })).toBeFocused();

  // "open an example" opens the maker at its examples, and an example's way back does too
  await page.getByRole('link', { name: 'open an example' }).click();
  await expect(page).toHaveURL(/#\/make$/);
  await expect(page.getByRole('heading', { name: 'Or open an example' })).toBeFocused();
  await page.getByRole('link', { name: 'Test cube' }).click();
  await expect(page).toHaveURL(/#\/part\/test_cube$/);
  await expect(page.getByRole('heading', { level: 1, name: 'Test cube' })).toBeVisible();
  await page.getByRole('link', { name: '← All examples' }).click();
  await expect(page).toHaveURL(/#\/make$/);
  await expect(page.getByRole('heading', { name: 'Or open an example' })).toBeFocused();
  // the model's saved answers are one press away
  await page.getByRole('button', { name: '13 parts the GKod model made' }).click();
  await expect(page.getByRole('link', { name: /^Battery organizer/ })).toBeVisible();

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
