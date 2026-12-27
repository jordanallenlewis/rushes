import { expect, test } from './mock';
import { applyButton, direct, resetFeedback, seekOverview } from './util';

test.use({ mock: ['--speed', '30', '--signoff', '--cam-corner', '--board'] });
const review = '#/take/sample-take/talking-head/review';

test('Review keeps decisions, notes and both drafts in a new tab without shifting the list', async ({ page, context }) => {
  await resetFeedback(page);
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto(review);
  const row = page.locator('li.dec').first();
  await expect(row).toBeVisible();
  await expect(page.getByRole('button', { name: /^Save feedback/ })).toHaveCount(0);
  const tab = page.locator('[data-command="view.review"]:visible');
  const at = async () => [(await row.boundingBox())!.y, (await tab.boundingBox())!.x];
  const before = await at();
  await row.getByRole('button', { name: /^Reject/ }).click();
  await expect(page.locator('.save-state')).toHaveText('Saved');
  await expect(page.locator('.status-strip')).toContainText('Apply:');
  expect(await at()).toEqual(before);
  const note = page.getByRole('button', { name: 'Add note', exact: true });
  await note.click();
  await page.getByLabel('Note at the playhead').fill('Keep this pause');
  await page.keyboard.press('Enter');
  await expect(note).toBeFocused();
  await expect(page.locator('.save-state')).toHaveText('Saved');
  await seekOverview(page, 4);
  await note.click();
  await page.getByLabel('Note at the playhead').fill('Half a thought');
  await page.getByLabel('Note at the playhead').blur();
  await (await direct(page)).fill('Another thought');
  const url = page.url();
  await page.close();
  const reopened = await context.newPage();
  await reopened.goto(url);
  await expect(reopened.locator('li.dec').first()).toHaveAttribute('data-state', 'rejected');
  await expect(reopened.getByText('Keep this pause').first()).toBeAttached();
  await expect(reopened.getByLabel('Note at the playhead')).toHaveValue('Half a thought');
  await expect(await direct(reopened)).toHaveValue('Another thought');
});

test('Apply marks the exact vote and reloads the master at the same second', async ({ page }) => {
  await resetFeedback(page);
  await page.goto(review);
  const row = page.locator('li.dec').filter({ hasText: 'Caption' }).first();
  await row.getByRole('button', { name: /^Reject/ }).click();
  await seekOverview(page, 6);
  const video = page.locator('.stage video').first();
  const src = await video.getAttribute('src');
  await applyButton(page).click();
  await expect(row).toContainText('In the next video');
  await expect(page.locator('.status-strip')).toContainText('New video ready', { timeout: 30000 });
  await expect(row).toContainText('In the video');
  const apply = page.locator('[data-command="review.apply"]');
  await expect(apply).toHaveText('Apply');
  await expect(apply).toBeDisabled();
  await expect(video).not.toHaveAttribute('src', src!);
  await expect.poll(() => video.evaluate(el => (el as HTMLVideoElement).currentTime)).toBeCloseTo(6, 0);
  await page.reload();
  await expect(row).toContainText('In the video');
  await expect(page.locator('.status-strip h1')).toHaveText('Ready');
  await expect(apply).toBeDisabled();
});

test('a later edit stays pending when the applied change finishes', async ({ page }) => {
  await resetFeedback(page);
  await page.goto(review);
  const first = page.locator('li.dec').first();
  await first.getByRole('button', { name: /^Reject/ }).click();
  await applyButton(page).click();
  await expect(first).toContainText('In the next video');
  const second = page.locator('li.dec').nth(1);
  await second.getByRole('button', { name: /^Reject/ }).click();
  const apply = page.locator('[data-command="review.apply"]');
  await expect(apply).toHaveText('Apply 1 more after this run');
  await expect(apply).toBeDisabled();
  await expect(page.locator('.save-state')).toHaveText('Saved');
  await page.reload();
  await expect(first).toContainText('In the next video');
  await expect(first).toContainText('In the video', { timeout: 25000 });
  await expect(second).not.toContainText('In the video');
  await expect(apply).toHaveText('Apply 1 change');
  await expect(apply).toBeEnabled();
});

test('a saved edit can be retried if the render could not start', async ({ page }) => {
  await resetFeedback(page);
  await page.route('**/sample-take/run', route => route.fulfill({ status: 400,
    json: { ok: false, error: { kind: 'usage', message: 'This edit needs audio.', fix: '' } },
  }));
  await page.goto(review);
  await page.locator('li.dec').first().getByRole('button', { name: /^Reject/ }).click();
  await applyButton(page).click();
  const line = page.locator('.status-strip');
  await expect(line).toContainText('Your change is saved. The video was not made.');
  await expect(line).toContainText('This edit needs audio.');
  await expect(line.getByRole('button', { name: 'Try again' })).toBeEnabled();
});

test('a slow answer keeps the frame and shows no invented empty state', async ({ page }) => {
  let resume!: () => void;
  const wait = new Promise<void>(r => { resume = r; });
  await page.route('**/api/**', async route => { await wait; await route.continue(); });
  await page.goto(review, { waitUntil: 'domcontentloaded' });
  await expect(page.locator('.sidebar').first()).toBeVisible({ timeout: 500 });
  await expect(page.locator('.loading .rows')).toBeVisible();
  let pack!: () => void;
  const pending = new Promise<void>(r => { pack = r; });
  await page.route('**/review-pack?*', async route => { await pending; await route.continue(); });
  resume();
  await expect(page.locator('[data-command="view.review"]:visible')).toBeVisible();
  await expect(page.locator('.loading .rows')).toBeVisible();
  await expect(page.locator('body')).not.toContainText(/0 kept|No decisions yet|waveform appears|No output is selected/);
  pack();
  await expect(page.locator('li.dec').first()).toBeVisible();
});

test('all four views share a named warning and link to the checks', async ({ page }) => {
  await page.route('**/qa?*', async route => {
    const res = await route.fetch();
    const env = await res.json();
    env.data.gates.shot_rhythm = false;
    await route.fulfill({ response: res, json: env });
  });
  await page.goto(review);
  for (const view of ['run', 'outputs', 'storyboard', 'review']) {
    await page.locator('[data-command="view.' + view + '"]:visible').click();
    await expect(page.locator('.status-strip')).toContainText('Ready. 1 thing to check: shot rhythm');
  }
  await page.getByRole('link', { name: /1 thing to check/ }).click();
  await expect(page.locator('details.checks[open]')).toContainText('shot_rhythm');
});

test('the keyboard skips to decisions and returns from the shortcut sheet', async ({ page }) => {
  await page.goto(review);
  const first = page.locator('.dl .dec button').first();
  await expect(first).toBeVisible();
  await page.keyboard.press('Tab');
  await expect(page.getByRole('button', { name: 'Skip to content' })).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(first).toBeFocused();
  await page.keyboard.press('?');
  await expect(page.getByRole('dialog')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(first).toBeFocused();
});

test('one connection message disables the controls and recovery reloads the project', async ({ page }) => {
  await page.goto(review);
  await expect(page.locator('li.dec').first()).toBeVisible();
  await page.route('**/api/**', route => route.abort('connectionrefused'));
  // The project polls for active runs even when no button is pressed.
  await expect(page.getByText(/Connection to Rushes lost/)).toHaveCount(1);
  await expect(page.locator('.app')).toHaveAttribute('inert', '');
  await page.unroute('**/api/**');
  await expect(page.getByText('Connected again')).toBeVisible();
  await expect(page.locator('.app')).not.toHaveAttribute('inert');
  await expect(page.locator('.status-strip')).toBeVisible();
  await expect(page.locator('body')).not.toContainText(/not reachable|Trying again/);
});
