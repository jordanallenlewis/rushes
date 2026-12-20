import { expect, test, type Page } from '@playwright/test';
import { THEMES } from '../../src/lib/tokens';

// The facelift's acceptance checks that need a browser: the theme (this file starts with it; each later step of the
// facelift adds its own checks here).

const rgb = (hex: string) => `rgb(${[1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)).join(', ')})`;
const BG = { dark: rgb(THEMES.dark.bg), light: rgb(THEMES.light.bg) };
const pageBg = (page: Page) => page.evaluate(() => getComputedStyle(document.documentElement).backgroundColor);

test.describe('theme', () => {
  for (const scheme of ['dark', 'light'] as const) {
    test(`with no setting the theme follows the system: ${scheme}`, async ({ page }) => {
      await page.emulateMedia({ colorScheme: scheme });
      await page.goto('');
      await expect(page.locator('article[data-take]').first()).toBeVisible();
      expect(await pageBg(page)).toBe(BG[scheme]);
      expect(await page.evaluate(() => document.documentElement.hasAttribute('data-theme'))).toBe(false);
      expect(await page.evaluate(() => getComputedStyle(document.body).color)).toBe(rgb(THEMES[scheme].text));
    });
  }

  test('System follows the OS switching while the page is open', async ({ page }) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await page.goto('');
    expect(await pageBg(page)).toBe(BG.dark);
    await page.emulateMedia({ colorScheme: 'light' });
    await expect.poll(() => pageBg(page)).toBe(BG.light);
  });

  test('the theme setting applies at once, with the keyboard too, and is kept', async ({ page }) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await page.goto('#/settings');
    const group = page.getByRole('radiogroup', { name: 'Theme' });
    await expect(group.getByRole('radio', { name: 'System' })).toBeChecked();
    // under 100 ms, no reload: the click handler has set the attribute before it returns
    const took = await page.evaluate(() => {
      const light = [...document.querySelectorAll<HTMLElement>('[role="radiogroup"][aria-labelledby="ap-theme"] [role="radio"]')].find((b) => b.textContent === 'Light')!;
      const t0 = performance.now();
      light.click();
      const bg = getComputedStyle(document.documentElement).backgroundColor;
      return { ms: performance.now() - t0, bg };
    });
    expect(took.bg).toBe(BG.light);
    expect(took.ms).toBeLessThan(100);
    await page.reload();
    await expect(group.getByRole('radio', { name: 'Light' })).toBeChecked();
    expect(await pageBg(page)).toBe(BG.light);
    // arrow keys move the choice: Light -> System -> Dark
    await group.getByRole('radio', { name: 'Light' }).focus();
    await page.keyboard.press('ArrowRight');
    await expect(group.getByRole('radio', { name: 'System' })).toBeFocused();
    await page.keyboard.press('ArrowRight');
    await expect(group.getByRole('radio', { name: 'Dark' })).toBeChecked();
    expect(await pageBg(page)).toBe(BG.dark);
    await page.emulateMedia({ colorScheme: 'light' });
    expect(await pageBg(page)).toBe(BG.dark); // an explicit choice wins over the OS
  });

  test('a chosen theme never flashes the other one while the page loads', async ({ page }) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await page.goto('');
    await page.evaluate(() => localStorage.setItem('rushes.theme', 'light'));
    // every frame from the first one: the colour the window is painted with
    await page.addInitScript(() => {
      const seen: string[] = [];
      (window as unknown as { __bg: string[] }).__bg = seen;
      const sample = () => {
        if (document.documentElement) seen.push(getComputedStyle(document.documentElement).backgroundColor);
        if (seen.length < 600) requestAnimationFrame(sample);
      };
      requestAnimationFrame(sample);
    });
    await page.reload();
    await expect(page.locator('article[data-take]').first()).toBeVisible();
    const seen = await page.evaluate(() => (window as unknown as { __bg: string[] }).__bg);
    expect(seen.length).toBeGreaterThan(0);
    expect(seen.filter((c) => c !== BG.light)).toEqual([]);
  });

  test('the page is themed before the app script runs: the stylesheet and theme.js alone', async ({ page }) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await page.goto('');
    await page.evaluate(() => localStorage.setItem('rushes.theme', 'light'));
    await page.route('**/assets/*.js', (route) => route.abort());
    await page.reload();
    expect(await page.evaluate(() => document.getElementById('app')!.childElementCount)).toBe(0); // the app did not start
    expect(await page.evaluate(() => document.documentElement.dataset.theme)).toBe('light');
    expect(await pageBg(page)).toBe(BG.light);
    await page.evaluate(() => localStorage.removeItem('rushes.theme'));
    await page.reload();
    expect(await pageBg(page)).toBe(BG.dark); // no setting: the system's, still with no app script
  });

  test('higher contrast and comfortable density are one switch each', async ({ page }) => {
    await page.goto('#/settings');
    const line = () => page.evaluate(() => getComputedStyle(document.documentElement).getPropertyValue('--c-line').trim());
    const before = await line();
    await page.getByRole('switch', { name: 'Higher contrast' }).click();
    expect(await line()).not.toBe(before);
    await page.getByRole('switch', { name: 'Higher contrast' }).click();
    expect(await line()).toBe(before);
    const size = () => page.evaluate(() => getComputedStyle(document.body).fontSize);
    expect(await size()).toBe('13px');
    await page.getByRole('radio', { name: 'Comfortable' }).click();
    expect(await size()).toBe('14px');
    await page.getByRole('radio', { name: 'Compact' }).click();
    expect(await size()).toBe('13px');
  });
});
