// From Apply to the new video (#1148, behaviour 2): the button, the rows, the line and the picture all say how far it is.
import { expect, test, type Page } from '@playwright/test';
import { resetFeedback, runLine, waitIdle } from './util';

const REVIEW = '#/take/sample-take/talking-head/review';
const apply = (page: Page) => page.locator('[data-command="review.apply"]');
const row = (page: Page, n: number) => page.locator('li.dec').nth(n);
const reject = (page: Page, n: number) => row(page, n).getByRole('button', { name: /^Reject/ }).click();
const video = (page: Page) => page.locator('.stage video').first();

test.beforeEach(async ({ page }) => {
  await waitIdle(page); // the run of the test before
  await resetFeedback(page);
  await page.goto(REVIEW);
  await expect(row(page, 0)).toBeVisible();
});

test('the change goes into the next video, the video opens at the same second, and nothing is asked twice', async ({ page }) => {
  const runs: string[] = [];
  page.on('request', (r) => { if (r.method() === 'POST' && /\/run$/.test(new URL(r.url()).pathname)) runs.push(r.url()); });
  await reject(page, 4);
  await expect(apply(page)).toHaveText('Apply 1 change');
  await expect(apply(page)).toHaveClass(/primary/);
  // stand somewhere else in the video before it is replaced
  await page.getByRole('slider', { name: 'Playhead' }).focus();
  for (let i = 0; i < 6; i++) await page.keyboard.press('Shift+ArrowRight');
  const second = await video(page).evaluate((v: HTMLVideoElement) => v.currentTime);
  expect(second).toBeGreaterThan(3);
  const address = await video(page).getAttribute('src');
  let go = () => {};
  const held = new Promise<void>((done) => { go = done; });
  await page.route(/\/feedback\/apply/, async (r) => { await held; await r.continue(); });
  await apply(page).click();
  await expect(apply(page)).toHaveText('Applying 1 change');
  await expect(apply(page)).toHaveAttribute('aria-disabled', 'true');
  go();
  await expect(row(page, 4).getByTestId('place')).toHaveText('Out of the next video');
  await expect(apply(page)).toHaveText('Apply');
  await expect(runLine(page)).toHaveAttribute('data-line', 'new-video', { timeout: 40_000 });
  await expect(runLine(page)).toContainText('New video ready');
  await expect(runLine(page)).toContainText('1 change');
  await expect(row(page, 4).getByTestId('place')).toHaveText('Out of the video');
  await expect(apply(page)).toHaveText('Apply');
  await expect(apply(page)).not.toHaveClass(/primary/);
  await expect(video(page)).not.toHaveAttribute('src', address!);
  await expect.poll(() => video(page).evaluate((v: HTMLVideoElement) => v.currentTime)).toBeCloseTo(second, 1);
  // the same change is not offered again, also not after a reload; the line stays until it is closed
  await page.reload();
  await expect(runLine(page)).toContainText('New video ready');
  await expect(apply(page)).toHaveText('Apply');
  await page.waitForTimeout(1500);
  await expect(apply(page)).toHaveText('Apply');
  expect(runs).toHaveLength(1);
  await runLine(page).getByRole('button', { name: 'Close' }).click();
  await expect(runLine(page)).toHaveAttribute('data-line', 'ready');
});

test('a change made while a run works waits for it, without an error, and is made after it', async ({ page }) => {
  await reject(page, 1);
  await apply(page).click();
  await expect(runLine(page).getByRole('button', { name: 'Pause' })).toBeVisible();
  await reject(page, 2);
  await expect(apply(page)).toHaveText('Apply 1 more');
  await apply(page).click();
  await expect(apply(page)).toHaveText('1 after this run');
  await expect(page.locator('.notice.error')).toHaveCount(0);
  await expect(row(page, 2).getByTestId('place')).toHaveText('Out of the next video', { timeout: 40_000 });
  await expect(row(page, 2).getByTestId('place')).toHaveText('Out of the video', { timeout: 40_000 });
});

test('when the video could not be made the change is safe, and says so', async ({ page }) => {
  await reject(page, 1);
  await page.route(/\/api\/takes\/sample-take\/run$/, (r) => r.fulfill({ status: 500, json: { rushes_json: 1, command: 'run', ok: false, data: null, warnings: [], error: { kind: 'internal', message: 'x', fix: '' } } }));
  await apply(page).click();
  await expect(page.locator('.notice.error')).toContainText('Your change is saved. The video was not made');
  await expect(page.locator('li.dec').nth(1)).toHaveAttribute('data-state', 'rejected');
  // the way on stays on every page, also after a reload, and leads to the video
  await expect(runLine(page)).toContainText('Your change is saved. The video was not made.');
  await page.reload();
  await page.getByRole('tab', { name: 'Outputs' }).click();
  await page.unroute(/\/api\/takes\/sample-take\/run$/);
  await runLine(page).getByRole('button', { name: 'Try again' }).click();
  await expect(page.locator('.olist .live')).toHaveText('These are from before your changes. The new video is being made.');
  await expect(runLine(page)).toContainText('New video ready', { timeout: 40_000 });
  await expect(runLine(page)).toContainText('1 change');
  await runLine(page).getByRole('button', { name: 'Watch' }).click();
  await expect(page).toHaveURL(/outputs$/);
  await expect(runLine(page).getByRole('button', { name: 'Compare with before' })).toBeVisible(); // after watching comes comparing
  await runLine(page).getByRole('button', { name: 'Close' }).click();
  await expect(runLine(page)).toHaveAttribute('data-line', 'ready');
});

test('Compare with before plays the video from before at the same second', async ({ page }) => {
  await page.keyboard.press('Shift+ArrowRight');
  await page.keyboard.press('Shift+ArrowRight');
  await reject(page, 1);
  await apply(page).click();
  await expect(runLine(page)).toHaveAttribute('data-line', 'new-video', { timeout: 40_000 });
  await runLine(page).getByRole('button', { name: 'Compare with before' }).click();
  await expect(page.getByRole('tab', { name: 'Video before' })).toHaveAttribute('aria-selected', 'true');
  await expect(video(page)).toHaveAttribute('src', /\/preview\//);
  await expect(page.locator('.stage .srcchip')).toHaveText('The video before');
  await expect(page.locator('.stage .srcchip')).toHaveCSS('opacity', '1');
  await runLine(page).getByRole('button', { name: 'Show the new video' }).click();
  await expect(video(page)).toHaveAttribute('src', /\/master\?/);
});

test('a change promised to the end of a run is made then, also when Review is not open', async ({ page }) => {
  await reject(page, 1);
  await apply(page).click();
  await expect(runLine(page).getByRole('button', { name: 'Pause' })).toBeVisible();
  await reject(page, 2);
  await apply(page).click();
  await expect(apply(page)).toHaveText('1 after this run');
  await page.getByRole('tab', { name: 'Run', exact: true }).click();
  const second = page.waitForRequest((r) => r.method() === 'POST' && /\/sample-take\/run$/.test(r.url()), { timeout: 40_000 });
  await second;
  await expect(runLine(page)).toContainText('New video ready', { timeout: 40_000 });
  await page.getByRole('tab', { name: 'Review' }).click();
  await expect(row(page, 2).getByTestId('place')).toHaveText('Out of the video');
});

test('Apply has a key of its own', async ({ page }) => {
  await reject(page, 1);
  await page.keyboard.press('Control+Enter');
  await expect(runLine(page).getByRole('button', { name: 'Pause' })).toBeVisible();
});

test('what is in the video that is being made is not offered again, after a reload or from another page', async ({ page }) => {
  await reject(page, 1);
  await apply(page).click();
  await expect(runLine(page).getByRole('button', { name: 'Pause' })).toBeVisible();
  await expect(page.locator('.stage .srcchip')).toHaveText('From before your changes');
  await expect(page.locator('.stage .srcchip')).toHaveCSS('opacity', '1');
  await reject(page, 2);
  for (const again of [() => page.reload(), async () => { await page.goto('#/'); await page.goto('#/take/sample-take/talking-head/review'); }]) {
    await again();
    await expect(row(page, 2)).toHaveAttribute('data-state', 'rejected');
    await expect(apply(page)).toHaveText('Apply 1 more');
    await expect(runLine(page)).toContainText('1 more waits for Apply');
  }
  await expect(runLine(page)).toContainText('New video ready', { timeout: 40_000 });
  await expect(runLine(page)).toContainText('1 change · 1 more not in it yet');
  await expect(page.locator('.statusbar .state')).toContainText('Changed'); // not "Ready": something is not in it
});

for (const back of ['run', 'review']) test(`a promise to apply after the run is kept when the project was left meanwhile, back on ${back}`, async ({ page }) => {
  await reject(page, 1);
  await apply(page).click();
  await expect(runLine(page).getByRole('button', { name: 'Pause' })).toBeVisible();
  await reject(page, 2);
  await apply(page).click();
  await expect(apply(page)).toHaveText('1 after this run');
  await expect(runLine(page)).toContainText('1 more after this run');
  await page.goto('#/');
  await expect(page.locator('article[data-take="sample-take"]').getByTestId('project-status')).not.toContainText('Building', { timeout: 40_000 });
  const second = page.waitForRequest((r) => r.method() === 'POST' && /\/sample-take\/run$/.test(r.url()), { timeout: 20_000 });
  await page.goto(`#/take/sample-take/talking-head/${back}`);
  await second;
  await expect(runLine(page).getByRole('button', { name: 'Pause' })).toBeVisible();
});
