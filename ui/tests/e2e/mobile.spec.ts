import { expect, test } from '@playwright/test';
test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

test('phone home stacks cards and opens navigation sheet', async ({ page }) => {
  await page.goto('');
  await expect(page.locator('article[data-take]').first()).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  const cards = page.locator('article[data-take]');
  const first = await cards.nth(0).boundingBox(); const second = await cards.nth(1).boundingBox();
  expect(second!.y).toBeGreaterThan(first!.y + first!.height - 1);
  await page.getByRole('button', { name: 'Open navigation' }).tap();
  const sheet = page.getByRole('dialog', { name: 'Navigation' });
  await expect(sheet).toBeVisible();
  await sheet.getByRole('link', { name: 'New project' }).tap();
  await expect(page.getByRole('button', { name: 'Choose from this phone' })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
});
