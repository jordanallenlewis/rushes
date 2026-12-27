import { expect, test } from '@playwright/test';
import { waitIdle } from './util';

const run = '#/take/sample-take/talking-head/run';

test('an unrecognised request can be kept as a review note across reloads', async ({ page }) => {
  await page.goto(run);
  await waitIdle(page); // during a run the message waits in the queue until the run ends
  const message = page.getByLabel('Message to Rushes');
  await expect(message).toBeVisible();
  await message.fill('Remember the opening shot');
  await message.press('Enter');
  await page.getByRole('button', { name: 'Keep as note' }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Kept as a note. The video has not changed.' })).toBeVisible();
  await page.getByRole('tab', { name: 'Review', exact: true }).click();
  await expect(page.locator('.save-state')).toHaveText('Saved');
  await page.reload();
  await expect(page.getByRole('region', { name: 'Shape the video' })).toContainText('Remember the opening shot');
});

test('setup opens the doctor checklist', async ({ page }) => {
  await page.goto('#/setup');
  const check = page.getByRole('button', { name: 'Check this computer' });
  await expect(page.getByRole('dialog', { name: 'Set up Rushes' }).getByRole('switch').first()).toBeVisible();
  await expect(check).toBeHidden(); // the tools wait behind their plain name
  await page.locator('summary', { hasText: 'Tools on this computer' }).press('Enter');
  await expect(check).toBeVisible();
  await check.press('Enter');
  await expect(page.getByTestId('doctor-row')).toHaveCount(3);
  for (const row of await page.getByTestId('doctor-row').all()) await expect(row).toBeVisible();
});

test('the completed run expands one phase at a time', async ({ page }) => {
  await waitIdle(page);
  await page.goto(run);
  await page.locator('.phases button').first().click();
  await expect(page.locator('.run-view section .step').first()).toBeVisible();
});

test('result card opens the main cut', async ({ page }) => {
  await waitIdle(page);
  await page.goto(run);
  await page.locator('.phases button').first().click();
  await page.getByText('Outputs and versions').click();
  await expect(page.getByTestId('turn-summary')).toContainText('Rendered');
  await page.getByRole('button', { name: 'Open Main cut in the preview' }).click();
  await expect(page).toHaveURL(/\/outputs$/);
});

test('versions show sizes and compare the selected cuts', async ({ page }) => {
  await waitIdle(page);
  await page.goto(run);
  await page.locator('.phases button').first().click();
  await page.getByText('Outputs and versions').click();
  await page.getByRole('button', { name: /^Versions/ }).click();
  await expect(page.getByRole('region', { name: 'Versions' })).toContainText(/\d+ (KB|MB)/);
  for (const n of [1, 2]) await page.getByLabel(`Pick version ${n} to compare`).check();
  await page.getByRole('button', { name: 'Compare the two picked' }).click();
  const compare = page.getByRole('region', { name: 'Version 1 beside version 2' });
  await expect(compare).toContainText('Edits that differ: cut');
  await expect(compare.locator('video')).toHaveCount(2);
});

test('keyboard upload recovers from a listing error and resumes a partial file', async ({ page }) => {
  await page.goto('#/new');
  let broken = true;
  await page.route('**/api/takes/*/files', async (route) => (broken ? route.fulfill({ status: 503, body: 'Unavailable' }) : route.continue()));
  await page.getByRole('button', { name: 'Start without a file' }).press('Enter');
  await expect(page.getByText('The recordings could not be listed.')).toBeVisible();
  const take = decodeURIComponent(page.url().split('#/new/')[1]);
  broken = false;
  await page.getByRole('button', { name: 'Try again' }).press('Enter');
  await expect(page.getByText('No footage yet')).toBeVisible();
  const size = 8 * 1024 * 1024 + 1;
  const url = `api/takes/${encodeURIComponent(take)}/upload/clip.mp4`;
  // the first try does not get through: it tells which file it is, and then ten bytes of that file are there
  await page.route('**/upload/clip.mp4**', (route) => (route.request().method() === 'PUT' ? route.abort() : route.continue()));
  const first = page.waitForRequest((r) => r.method() === 'PUT' && r.url().includes(url));
  const picker = page.waitForEvent('filechooser');
  await page.getByRole('button', { name: 'Drop a video here, or choose one' }).press('Space');
  await (await picker).setFiles({ name: 'clip.mp4', mimeType: 'video/mp4', buffer: Buffer.alloc(size) });
  const partial = await page.request.put((await first).url(), {
    headers: { Authorization: 'Bearer e2e', 'Content-Range': `bytes 0-9/${size}` }, data: Buffer.alloc(10),
  });
  expect(partial.status()).toBe(202);
  await page.unroute('**/upload/clip.mp4**');
  const chunk = page.waitForRequest((r) => r.method() === 'PUT' && r.url().includes(url));
  expect((await chunk).headers()['content-range']).toMatch(/^bytes 10-/);
  await expect(page.locator('.facts')).toContainText('clip.mp4');
});
