import { expect, test, type Page } from '@playwright/test';
import { endingRuns, type End } from './util';

// A card never lies on what a page is used with, at three sizes, on every page: not an offer (which never floats), not
// an edit that finished, not an error, and not three at once.
const set = (page: Page, what: string, data: unknown) => page.request.post(`/mock/${what}`, { data, headers: { authorization: 'Bearer e2e' } });
const WORDS = { task: 'align/words', parts: [{ id: 'wav2vec2-base-960h-onnx', name: 'Word timing', licence: 'Apache-2.0', size: 378e6, download: true }] };
const SIZES = [[1920, 1080], [1280, 800], [390, 844]] as const;
const TAKE = '#/take/sample-take/talking-head';
const PAGES = { projects: '#/', 'new project': '#/new', storyboard: `${TAKE}/storyboard`, run: `${TAKE}/run`, review: `${TAKE}/review`, outputs: `${TAKE}/outputs`, profiles: '#/profiles', hardware: '#/hardware', settings: '#/settings/general', 'AI services': '#/settings/ai' };
const bell = (page: Page) => page.getByRole('button', { name: /^Notices/ });
const list = (page: Page) => page.getByRole('dialog', { name: 'Notices' });

/** What a card covers now: every button, field, tab and player that can be seen, and the lines that say what is going on.
 *  A row of a long list may lie under a card; its buttons may not. */
const covered = (page: Page) => page.evaluate(() => {
  const out: string[] = [];
  const cards = [...document.querySelectorAll('.notice:not(.leaving)')].filter((c) => c.checkVisibility({ visibilityProperty: true })).map((c) => c.getBoundingClientRect());
  for (const e of document.querySelectorAll<HTMLElement>('button, a[href], input, select, textarea, summary, [role="tab"], [role="slider"], [role="switch"], video, canvas, .run-line, .status-strip, .phone-bar, .tl, .ctrl, .stage')) {
    if (e.closest('.notices, .skip') || e.matches('.dec .body, .orow, .prow .pick') || !e.checkVisibility({ visibilityProperty: true })) continue;
    let { left, top, right, bottom } = e.getBoundingClientRect();
    for (let p = e.parentElement; p && p !== document.body; p = p.parentElement) {
      if (getComputedStyle(p).overflowY === 'visible') continue;
      const c = p.getBoundingClientRect();
      left = Math.max(left, c.left); right = Math.min(right, c.right); top = Math.max(top, c.top); bottom = Math.min(bottom, c.bottom);
    }
    if (right - left < 1 || bottom - top < 1) continue;
    if (cards.some((c) => c.left < right && c.right > left && c.top < bottom && c.bottom > top)) out.push(e.getAttribute('aria-label') ?? (e.innerText.trim().slice(0, 30) || e.className));
  }
  return out;
});

const open = async (browser: import('@playwright/test').Browser, w: number, h: number) => {
  const ctx = await browser.newContext({ baseURL: test.info().project.use.baseURL, viewport: { width: w, height: h }, ...(w < 600 ? { hasTouch: true, isMobile: true } : {}) });
  const page = await ctx.newPage();
  await set(page, 'readiness', { missing: [WORDS] });
  return page;
};
const go = async (page: Page, hash: string) => { await page.evaluate((h) => { location.hash = h; }, hash); await page.waitForTimeout(700); };

/** The line that says what is happening, under the toolbar of a project: where a build does not draw it yet, one stands in. */
const runLine = (page: Page, h = page.viewportSize()!.width < 600 ? 56 : 32) => page.evaluate((h) => {
  if (location.hash.includes('/take/') && !document.querySelector('.run-line')) document.querySelector('.toolbar')?.insertAdjacentHTML('afterend', `<div class="run-line" style="flex:none;height:${h}px">Finished</div>`);
}, h);

for (const [w, h] of SIZES) {
  test(`an offer never floats, ${w} x ${h}`, async ({ browser }) => {
    const page = await open(browser, w, h);
    await page.goto(`${TAKE}/run`);
    await expect(bell(page)).toHaveAccessibleName(/1 new/);
    for (const [name, hash] of Object.entries(PAGES)) { await go(page, hash); await expect.soft(page.locator('.notice'), name).toHaveCount(0); }
    await page.context().close();
  });

  for (const [what, ends] of Object.entries({ 'a finished edit': { film: 'done' }, 'an edit that stopped': { film: 'failed' }, 'three at once': { film: 'done', talk: 'failed', walk: 'waiting' } } as Record<string, Record<string, End>>)) {
    test(`${what} covers nothing, ${w} x ${h}`, async ({ browser }) => {
      test.slow();
      for (const [name, hash] of Object.entries(PAGES)) {
        const page = await open(browser, w, h);
        const r = await endingRuns(page, ends);
        await page.goto(hash);
        await expect(bell(page)).toBeVisible();
        await page.waitForLoadState('networkidle').catch(() => undefined); // the page is all there: a card finds its place on what is drawn
        await page.waitForTimeout(600);
        await runLine(page);
        await r.end();
        await expect.poll(() => page.locator('.notice, .bell .new.on').count(), { message: name }).toBeGreaterThan(0);
        for (const wait of [60, 600]) { await page.waitForTimeout(wait); expect.soft(await covered(page), name).toEqual([]); }
        // in the window, or in the bell with its mark; said aloud either way
        for (const c of await page.locator('.notice').all()) {
          const b = (await c.boundingBox())!;
          expect.soft(b.x >= 0 && b.y >= 0 && b.x + b.width <= w && b.y + b.height <= h, `${name}: ${JSON.stringify(b)}`).toBe(true);
        }
        await bell(page).click();
        for (const take of Object.keys(ends)) await expect.soft(list(page), name).toContainText(take);
        await page.context().close();
      }
    });
  }

  test(`an error that answers what was just done stays in sight and covers nothing, ${w} x ${h}`, async ({ browser }) => {
    test.slow();
    const page = await open(browser, w, h);
    await page.goto('#/');
    for (const [name, hash] of Object.entries(PAGES)) {
      await go(page, hash);
      await runLine(page);
      await page.route(/\/api\/takes(\?|$)/, (route) => route.fulfill({ status: 500, body: 'x' }));
      await page.keyboard.press('Control+p');
      await page.keyboard.press('Escape');
      const c = page.locator('.notice', { hasText: 'Could not list the projects' });
      await expect.soft(c, name).toBeVisible();
      await page.waitForTimeout(500);
      expect.soft(await covered(page), name).toEqual([]);
      await page.unroute(/\/api\/takes(\?|$)/);
      if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/error-${name.replace(' ', '-')}-${w}.png` });
      if (await c.count()) await c.getByRole('button', { name: 'Dismiss' }).click();
      await expect(page.locator('.notice')).toHaveCount(0);
    }
    await page.context().close();
  });
}

test('the offer is one: the line on the finished video and the bell say the same, and "Not now" takes both', async ({ page }) => {
  await set(page, 'readiness', { missing: [WORDS] });
  await page.goto(`${TAKE}/outputs`);
  const line = page.locator('.offer-line');
  await expect(line).toContainText('Cuts can be cleaner.');
  await expect(line.getByRole('button', { name: 'Get it, 378 MB' })).toBeVisible();
  await bell(page).click();
  await expect(list(page)).toContainText('378 MB, free, licence Apache-2.0');
  await list(page).getByRole('button', { name: 'Not now' }).click();
  await expect(line).toHaveCount(0);
  await expect(list(page)).toBeFocused();
  await page.reload();
  await expect(page.locator('.orow').first()).toBeVisible();
  await page.waitForTimeout(800);
  await expect(line).toHaveCount(0);
  await page.evaluate(() => localStorage.clear());
  await page.context().clearCookies({ name: 'rushes_suggest_hushed' });
  await page.reload();
  await line.getByRole('button', { name: 'Get it, 378 MB' }).click();
  await expect(line).toContainText(/Downloading, \d+ of 378 MB/);
  await expect(line).toBeFocused();
  await expect(page.locator('.notice')).toHaveCount(0); // its progress is there and in the bell
  await expect(page.locator('.notice', { hasText: 'Downloaded: cleaner cuts between words.' })).toBeVisible({ timeout: 10_000 });
  await expect(line).toHaveCount(0);
});

for (const [w, h] of SIZES) test(`the offer on the finished video moves nothing when it comes, ${w} x ${h}`, async ({ browser }) => {
  const page = await open(browser, w, h);
  let answer!: () => void;
  const held = new Promise<void>((r) => { answer = r; });
  await page.route('**/api/readiness*', async (route) => { await held; await route.continue(); });
  await page.goto(`${TAKE}/outputs`);
  await expect(page.locator('.orow').first()).toBeVisible();
  await page.waitForTimeout(800);
  const where = () => page.evaluate(() => [...document.querySelectorAll<HTMLElement>('.outputs button, .outputs summary, .outputs video, .ctrl')].filter((e) => !e.closest('.offer-line')).map((e) => { const r = e.getBoundingClientRect(); return [e.innerText.slice(0, 20), Math.round(r.top), Math.round(r.left)]; }));
  const before = await where();
  answer();
  await expect(page.locator('.offer-line')).toHaveCount(1);
  await page.waitForTimeout(300);
  expect(await where()).toEqual(before);
  await page.context().close();
});

test('the bar at the foot is there only with something to say, and nothing moves when a message comes', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  for (const hash of ['#/', '#/profiles', '#/hardware', '#/settings/general']) {
    await page.goto(hash);
    await expect(bell(page)).toBeVisible();
    await page.waitForTimeout(400);
    await expect(page.locator('.statusbar'), hash).toHaveCount(0);
  }
  const boxes = () => page.evaluate(() => [...document.querySelectorAll('.toolbar, main, .pane, .stage, .tl, .statusbar, .view, .set-row')].map((e) => { const r = e.getBoundingClientRect(); return [r.top, r.height]; }));
  for (const hash of ['#/settings/advanced', `${TAKE}/run`]) {
    await page.goto(hash);
    await page.waitForTimeout(700);
    const before = await boxes();
    await page.route(/\/api\/takes(\?|$)/, (route) => route.fulfill({ status: 500, body: 'x' }));
    await page.keyboard.press('Control+p');
    await page.keyboard.press('Escape');
    const c = page.locator('.notice', { hasText: 'Could not list the projects' });
    await expect(c).toBeVisible();
    expect(await boxes(), hash).toEqual(before);
    await c.getByRole('button', { name: 'Dismiss' }).click();
    await expect(c).toHaveCount(0);
    expect(await boxes(), hash).toEqual(before);
    if (hash.includes('take')) await expect(page.locator('.statusbar')).toContainText('Could not list the projects');
    else await expect(page.locator('.statusbar')).toHaveCount(0);
    await page.unroute(/\/api\/takes(\?|$)/);
  }
});
