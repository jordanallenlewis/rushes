import { expect, test } from '@playwright/test';

async function expectNoHorizontalScroll(page: import('@playwright/test').Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
}

// The way to the first storyboard is in start.spec.ts. Here: a server without storyboards, and what else the page holds.
test('without storyboards the one button makes the video, in the chosen style', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('#/new');
  await expectNoHorizontalScroll(page);
  await page.getByLabel('Video files').setInputFiles({ name: 'camera.mp4', mimeType: 'video/mp4', buffer: Buffer.alloc(2048) });
  await expect(page.locator('.facts')).toContainText('2.0 KB');
  await expectNoHorizontalScroll(page);
  await expect(page.locator('.btn.primary')).toHaveCount(1);
  await expect(page.getByRole('link', { name: 'Finish later' })).toHaveClass(/ghost/);
  await expect(page.getByRole('radio', { name: /Talking head/ })).toBeChecked();
  await expect(page.getByText(/v0\.1|stub|on the roadmap/i)).toHaveCount(0);
  await page.getByRole('radio', { name: /Screen tutorial/ }).check();
  await page.getByText('More', { exact: true }).click();
  await expect(page.getByLabel(/How often to ask: Guided/)).toBeVisible();
  await expect(page.locator('#folder-path')).toContainText('camera');
  await page.getByRole('button', { name: 'Make the video' }).click();
  await expect(page).toHaveURL(/#\/take\/camera\/screen-tutorial\/run$/);
});

test('home does not scroll sideways on a phone viewport', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('');
  await expect(page.getByRole('heading', { name: /^Projects/ })).toBeVisible();
  await expectNoHorizontalScroll(page);
});

test('a server that fetches no footage itself is asked nothing about it, and shows no other places', async ({ page }) => {
  const asked: string[] = [];
  page.on('request', (r) => asked.push(r.url()));
  await page.goto('#/new');
  await page.getByRole('button', { name: 'Start without a file' }).click();
  await expect(page.getByRole('button', { name: 'Drop a video here, or choose one' })).toBeVisible();
  await expect(page.getByText('No footage yet')).toBeVisible();
  await expect(page.getByText(/Google Drive|Dropbox|Or choose from/)).toHaveCount(0);
  expect(asked.filter((u) => u.includes('api/imports'))).toEqual([]);
  const own = new URL(page.url()).host;
  expect(asked.filter((u) => /^https?:/.test(u) && new URL(u).host !== own)).toEqual([]);
});
