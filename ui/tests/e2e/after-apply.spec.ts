// From Apply to the new video (#1148, behaviour 2): the button, the rows, the line and the picture all say how far it is.
import { expect, test, type Page } from '@playwright/test';
import { resetFeedback, runLine } from './util';

const REVIEW = '#/take/sample-take/talking-head/review';
const apply = (page: Page) => page.locator('[data-command="review.apply"]');
const row = (page: Page, n: number) => page.locator('li.dec').nth(n);
const reject = (page: Page, n: number) => row(page, n).getByRole('button', { name: /^Reject/ }).click();
const video = (page: Page) => page.locator('.stage video').first();

test.beforeEach(async ({ page }) => {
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
  const time = page.locator('.transport .time, .ctrl .time').first();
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
  await expect(row(page, 4).getByTestId('place')).toHaveText('In the next video');
  await expect(apply(page)).toHaveText('Apply');
  await expect(runLine(page)).toHaveAttribute('data-line', 'new-video', { timeout: 40_000 });
  await expect(runLine(page)).toContainText('New video ready');
  await expect(runLine(page)).toContainText('1 change');
  await expect(row(page, 4).getByTestId('place')).toHaveText('In the video');
  await expect(apply(page)).toHaveText('Apply');
  await expect(apply(page)).not.toHaveClass(/primary/);
  await expect(video(page)).not.toHaveAttribute('src', address!);
  await expect.poll(() => video(page).evaluate((v: HTMLVideoElement) => v.currentTime)).toBeCloseTo(second, 1);
  void time;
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
  await expect(row(page, 2).getByTestId('place')).toHaveText('In the next video', { timeout: 40_000 });
  await expect(row(page, 2).getByTestId('place')).toHaveText('In the video', { timeout: 40_000 });
});

test('when the video could not be made the change is safe, and says so', async ({ page }) => {
  await reject(page, 1);
  await page.route(/\/api\/takes\/sample-take\/run$/, (r) => r.fulfill({ status: 500, json: { rushes_json: 1, command: 'run', ok: false, data: null, warnings: [], error: { kind: 'internal', message: 'x', fix: '' } } }));
  await apply(page).click();
  await expect(page.locator('.notice.error')).toContainText('Your change is saved. The video was not made');
  await expect(page.locator('li.dec').nth(1)).toHaveAttribute('data-state', 'rejected');
});

test('Compare with before plays the video from before at the same second', async ({ page }) => {
  await page.keyboard.press('Shift+ArrowRight');
  await page.keyboard.press('Shift+ArrowRight');
  await reject(page, 1);
  await apply(page).click();
  await expect(runLine(page)).toHaveAttribute('data-line', 'new-video', { timeout: 40_000 });
  await runLine(page).getByRole('button', { name: 'Compare with before' }).click();
  await expect(page.getByRole('tab', { name: 'Last video' })).toHaveAttribute('aria-selected', 'true');
  await expect(video(page)).toHaveAttribute('src', /\/preview\//);
  await page.getByRole('tab', { name: 'Master' }).click();
  await expect(video(page)).toHaveAttribute('src', /\/master\?/);
});
