import { expect, test } from '@playwright/test';

test('first run explains three steps and offers the example', async ({ page }) => {
  await page.goto('');
  await expect(page.getByRole('heading', { name: 'Turn raw footage into a finished video' })).toBeVisible();
  await expect(page.getByRole('list', { name: 'How it works' }).getByRole('listitem')).toHaveCount(3);
  await expect(page.locator('.btn.primary')).toHaveCount(1);
  await expect(page.locator('.btn.primary')).toHaveText('Set up Rushes');
  await page.getByRole('button', { name: 'Try the example' }).click();
  await expect(page).toHaveURL(/#\/new\/sample-take$/);
});
