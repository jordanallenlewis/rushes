import { expect, test } from '@playwright/test';

test('older server keeps projects usable and explains why creation is absent', async ({ page }) => {
  await page.goto('');
  await expect(page.locator('article[data-take]').first()).toBeVisible();
  await expect(page.getByRole('button', { name: 'New project' })).toHaveCount(0);
  await expect(page.getByText('Creating projects is not available on this server.')).toBeVisible();
  await page.goto('#/new');
  await expect(page.getByRole('heading', { name: 'New projects are not available' })).toBeVisible();
});
