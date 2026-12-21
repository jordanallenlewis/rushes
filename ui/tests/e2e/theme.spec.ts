import { expect, test, type Page } from '@playwright/test';
import { THEMES } from '../../src/lib/tokens';

// The desktop app shows this page too, so this is also its light and dark mode (docs/desktop.md).
const rgb = (hex: string) => `rgb(${[1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)).join(', ')})`;
const pageBg = (page: Page) => page.evaluate(() => getComputedStyle(document.documentElement).backgroundColor);

test('light and dark follow the system until one is picked, and the pick survives a restart on another port', async ({ page }) => {
  const group = page.getByRole('radiogroup', { name: 'Theme' });
  await page.emulateMedia({ colorScheme: 'light' });
  await page.goto('#/settings/appearance');
  await expect(group.getByRole('radio', { name: 'System' })).toBeChecked();
  expect(await pageBg(page)).toBe(rgb(THEMES.light.bg));
  await page.emulateMedia({ colorScheme: 'dark' });
  await expect.poll(() => pageBg(page)).toBe(rgb(THEMES.dark.bg));

  await group.getByRole('radio', { name: 'Light' }).click();
  expect(await pageBg(page)).toBe(rgb(THEMES.light.bg));
  await page.evaluate(() => localStorage.clear()); // what another port sees
  await page.reload();
  await expect(group.getByRole('radio', { name: 'Light' })).toBeChecked();
  expect(await page.locator('html').getAttribute('data-theme')).toBe('light');
  expect(await pageBg(page)).toBe(rgb(THEMES.light.bg));

  // back to System, then a port whose localStorage still says Light: the cookie's System wins
  await group.getByRole('radio', { name: 'System' }).click();
  await page.evaluate(() => localStorage.setItem('rushes.theme', 'light'));
  await page.reload();
  await expect(group.getByRole('radio', { name: 'System' })).toBeChecked();
  expect(await pageBg(page)).toBe(rgb(THEMES.dark.bg));
});
