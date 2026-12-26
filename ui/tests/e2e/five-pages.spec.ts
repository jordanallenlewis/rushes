import { expect, test, type Locator, type Page } from '@playwright/test';
import { asksForSignoff } from './util';

// The five pages that were still hard to use in a small window: what a person came for is on the screen first, every
// profile and file can be reached, and no step is shown by the server's own name.

const run = '#/take/sample-take/talking-head';
const box = async (el: Locator) => (await el.boundingBox())!;
const noSideways = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth);

const KNOWN = ['talking-head', 'screen-tutorial', 'podcast-2cam', 'news-explainer', 'gameplay', 'short-vertical', 'vlog', 'voiceover-essay',
  'action-and-sport', 'calm-and-slow', 'fast-upright-short', 'made-by-hand', 'product-demo', 'screen-lesson', 'talk-to-camera', 'travel-day'];
async function withProfiles(page: Page, names = KNOWN) {
  await page.route('**/api/profiles', async (r) => {
    const got = await (await r.fetch()).json();
    got.data = names.map((name) => ({ name, description: `What ${name} is for, in a sentence that is long enough to need more than one line of a phone` }));
    await r.fulfill({ json: got });
  });
}

test('Review at 1024 x 768: the whole picture and the decisions with their answers are visible together', async ({ page }) => {
  await page.setViewportSize({ width: 1024, height: 768 });
  await page.goto('#/');
  await page.goto(`${run}/review`);
  const decisions = page.getByRole('region', { name: 'Decisions', exact: true });
  await expect(decisions.locator('li.dec').first()).toBeVisible();
  await expect(page.locator('.stage')).toBeInViewport({ ratio: 1 });
  for (let i = 0; i < 5; i++) await expect(decisions.locator('li.dec').nth(i)).toBeInViewport({ ratio: 1 });
  const row = decisions.locator('li.dec').first();
  await row.hover();
  await row.getByRole('button', { name: /^Reject/ }).click({ trial: true });
  const [list, stage] = [await box(decisions), await box(page.locator('.stage'))];
  expect(list.x + list.width).toBeLessThanOrEqual(stage.x);
  expect(stage.width).toBeGreaterThan(500);
  // the last decision is reached inside the list; the timelines are still on the page
  await decisions.locator('li.dec').last().scrollIntoViewIfNeeded();
  await expect(decisions.locator('li.dec').last()).toBeInViewport();
  await page.getByTestId('overview').scrollIntoViewIfNeeded();
  await expect(page.getByTestId('overview')).toBeInViewport();
  expect(await noSideways(page)).toBe(true);
});

for (const [width, height] of [[1024, 768], [390, 844]] as const) {
  test(`Outputs at ${width} x ${height}: the video first, then every file`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await page.goto('#/');
    await page.goto(`${run}/outputs`);
    const video = page.locator('.outputs video');
    const files = page.getByRole('navigation', { name: 'Outputs' });
    await expect(video).toBeInViewport({ ratio: 1 });
    await expect(files.getByRole('button').first()).toBeInViewport({ ratio: 1 });
    expect((await box(video)).y).toBeLessThan((await box(files)).y);
    // no list inside the page: every file is there, one after the other
    expect(await files.locator('.scroll').evaluate((e) => e.scrollHeight <= e.clientHeight + 1)).toBe(true);
    const last = files.locator('.orow').last();
    await last.click();
    await expect(last).toHaveAttribute('aria-current', 'true');
    await expect(page.locator('.outputs .pane h2')).toBeInViewport(); // what was picked is back in view
    expect(await noSideways(page)).toBe(true);
  });
}

test('Profiles on a phone: one picker holds every profile', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await withProfiles(page);
  await page.goto('#/');
  await page.goto('#/profiles');
  const picker = page.getByRole('combobox', { name: 'Profile', exact: true });
  await expect(picker).toBeInViewport({ ratio: 1 });
  expect((await box(picker)).height).toBeGreaterThanOrEqual(44);
  await expect(page.getByRole('navigation', { name: 'Profiles' })).toBeHidden(); // one way, not two
  const [pick, head] = [await box(page.locator('.picker')), await box(page.locator('.pane .head'))];
  expect(pick.height).toBeLessThan(110);
  expect(head.y - pick.y - pick.height).toBeLessThan(8);
  await expect(picker.locator('option')).toHaveCount(KNOWN.length);
  await picker.selectOption('travel-day');
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Travel day');
  await expect(page.getByTestId('profile-cli')).toContainText('travel-day');
  expect(await noSideways(page)).toBe(true);
});

test.describe('New project, Choices', () => {
  for (const [width, height] of [[1440, 900], [1024, 768], [390, 844]] as const) {
    test(`16 profiles in named groups, without internal names, at ${width} x ${height}`, async ({ page }) => {
      await page.setViewportSize({ width, height });
      await withProfiles(page);
      await page.goto('#/');
      await page.goto('#/new/sample-take');
      const cards = page.getByRole('radio');
      await expect(cards).toHaveCount(KNOWN.length);
      await expect(cards.first()).toHaveAccessibleName(/^Talking head/);
      await expect(page.locator('.pgroup h3')).toHaveText(['Someone talking', 'A screen or a product', 'Upright, for phones', 'A voice over pictures', 'Out and about, at work or in a game']);
      await expect(page.locator('.profile-id')).toHaveCount(0);
      const all = await box(page.locator('.profiles'));
      expect(all.height).toBeLessThanOrEqual(height);
      if (width === 390) for (const c of await page.locator('.choice').all()) expect((await box(c)).height).toBeGreaterThanOrEqual(44);
      await expect(page.getByRole('button', { name: 'Continue' })).toBeInViewport({ ratio: 1 });
      // nothing of the page shows under the bar that stays: the panel ends with it
      const nav = await box(page.locator('.pick .nav'));
      const seen = await page.evaluate(([x, y]) => [4, 12, 24, 40].map((d) => document.elementFromPoint(x, y + d)).some((e) => !!e?.closest('.profile')), [nav.x + 40, nav.y + nav.height]);
      expect(seen).toBe(false);
      // the last card can be chosen although Continue stays on the screen
      await page.locator('.profile').last().click();
      await expect(cards.last()).toBeChecked();
      expect(await noSideways(page)).toBe(true);
      // the name for the command line is where the rest of the details are
      await page.locator('details.advanced > summary').click();
      await expect(page.locator('details.advanced')).toContainText('--profile gameplay');
    });
  }

  test('a profile of your own comes first, and two that read the same say which is which', async ({ page }) => {
    await withProfiles(page, ['talking-head', 'my-show', 'my_show']);
    await page.goto('#/new/sample-take');
    await expect(page.locator('.pgroup h3')).toHaveText(['Yours', 'Someone talking']);
    await expect(page.locator('.profile-id')).toHaveText(['my-show', 'my_show']);
  });
});

test('no page shows a step by the name the server uses', async ({ page }) => {
  // words that are only ever a step's internal name; "render" or "captions" are also plain words
  const internal = /\b(matte|bokeh|sfx|qa|broll|camoverlay|chapterstrip|transcribe|ingest|analyze)\b/;
  const shown = () => page.evaluate(() => {
    const out: string[] = [];
    for (const e of document.querySelectorAll<HTMLElement>('body *')) {
      if (!e.checkVisibility() || e.closest('pre, code, .mono')) continue;
      out.push(e.getAttribute('aria-label') ?? '', e.getAttribute('title') ?? '', ...[...e.childNodes].filter((n) => n.nodeType === 3).map((n) => n.textContent!));
    }
    // a command to copy keeps the names the command line takes
    return out.map((t) => t.replace(/\(rushes run [^)]*\)/g, '').trim()).filter(Boolean);
  });
  const clean = async (where: string) => expect((await shown()).filter((t) => internal.test(t)), where).toEqual([]);

  await page.goto('#/hardware');
  await expect(page.locator('.jobs .what').first()).toHaveText('Person cut-out');
  await clean('Hardware');
  await page.goto(`${run}/run`);
  await expect(page.getByRole('tab', { name: /Run/ })).toHaveAttribute('aria-selected', 'true');
  await clean('Run');
  await page.keyboard.press('g');
  await clean('Run with its details');
  await page.getByRole('button', { name: 'Where steps run' }).click();
  await expect(page.getByRole('dialog', { name: 'Where steps run' })).toContainText('Person cut-out');
  await clean('Where steps run');
  await page.keyboard.press('Escape');
  await asksForSignoff(page);
  await page.goto(`${run}/review`);
  await expect(page.locator('li.dec').first()).toBeVisible();
  await page.getByRole('tab', { name: 'Before / after' }).click();
  await expect(page.getByLabel('Stage to compare').locator('option')).toHaveText([/^Skin/, 'Blur', 'Render']);
  await page.getByRole('button', { name: /^Signed/ }).click();
  await clean('Review');
  await page.goto(`${run}/outputs`);
  await expect(page.locator('.outputs video')).toBeVisible();
  await clean('Outputs');
  await page.goto('#/new/sample-take');
  await page.locator('details.advanced > summary').click();
  await clean('New project');
});
