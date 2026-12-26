import { expect, test } from '@playwright/test';

// A mock of its own (playwright.config.ts): no project yet and nothing set up. The tests run in this order.
test('nothing opens by itself: the empty list is a place for a video, one action and the example', async ({ page }) => {
  await page.goto('');
  await expect(page.getByRole('heading', { level: 1, name: 'Drop a video here' })).toBeVisible();
  await expect(page.locator('.btn.primary')).toHaveCount(1);
  await expect(page.locator('.btn.primary')).toHaveText('Choose a video');
  await page.reload();
  await expect(page.getByRole('heading', { level: 1, name: 'Drop a video here' })).toBeVisible();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await page.getByRole('button', { name: 'Open the example' }).click();
  await expect(page).toHaveURL(/#\/new\/sample-take$/);
});

test('footage dropped on the project list starts a project with it', async ({ page }) => {
  await page.goto('');
  await expect(page.locator('article[data-take]').first()).toBeVisible();
  const data = await page.evaluateHandle(() => {
    const d = new DataTransfer();
    d.items.add(new File([new Uint8Array(2048)], 'clip.mp4', { type: 'video/mp4' }));
    return d;
  });
  await page.dispatchEvent('main.home', 'dragover', { dataTransfer: data });
  await expect(page.getByText('Drop to start a project with this footage')).toBeVisible();
  await page.dispatchEvent('main.home', 'drop', { dataTransfer: data });
  await expect(page).toHaveURL(/#\/new\/clip$/);
  await expect(page.getByText('clip.mp4').first()).toBeVisible();
});
