import { expect, test } from '@playwright/test';

// The desktop app shows this page too, so this is also its light and dark mode (docs/desktop.md).
test('light and dark follow the system until one is picked, and the pick survives a reload', async ({ page }) => {
  const shown = () => page.locator('html').getAttribute('data-theme');
  await page.emulateMedia({ colorScheme: 'light' });
  await page.goto('#/settings');
  await expect(page.getByRole('radio', { name: 'Same as the system' })).toBeChecked();
  expect(await shown()).toBe('light');
  await page.emulateMedia({ colorScheme: 'dark' });
  await expect.poll(shown).toBe('studio');

  await page.getByRole('radio', { name: 'Light' }).check();
  expect(await shown()).toBe('light');
  await page.evaluate(() => localStorage.clear()); // what another port sees
  await page.reload();
  await expect(page.getByRole('radio', { name: 'Light' })).toBeChecked();
  expect(await shown()).toBe('light');
});
