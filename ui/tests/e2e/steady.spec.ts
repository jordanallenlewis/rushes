// Nothing moves after a click, and the keyboard stays where the work is (#1148, behaviour 12 and 13).
import { expect, test, type Page } from '@playwright/test';
import { resetFeedback, runLine } from './util';

const T = '#/take/sample-take/talking-head/';
const at = (page: Page) => page.evaluate(() => {
  const y = (e: Element | null) => { const r = e?.getBoundingClientRect(); return r ? [r.x, r.y] : null; };
  return { tabs: [...document.querySelectorAll('.tabs [role="tab"]')].map(y), rows: [...document.querySelectorAll('li.dec')].slice(0, 6).map(y), picture: y(document.querySelector('.stage')), line: document.querySelector('.run-line')?.getBoundingClientRect().height };
});
const body = (page: Page) => page.evaluate(() => document.activeElement === document.body);

for (const [width, height] of [[1920, 1080], [1280, 800], [390, 844]] as const) {
  test(`rows, tabs and picture stay where they are after a reject at ${width}`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await resetFeedback(page);
    await page.goto(`${T}review`);
    await expect(page.locator('li.dec').first()).toBeVisible();
    await page.waitForLoadState('networkidle').catch(() => undefined);
    const before = await at(page);
    await page.locator('li.dec').nth(1).getByRole('button', { name: /^Reject/ }).click();
    for (let n = 0; n < 10; n++) { // sampled for two seconds
      expect(await at(page)).toEqual(before);
      await page.waitForTimeout(200);
    }
    await expect(runLine(page)).toContainText('1 change not in the video yet');
  });
}

test('the keyboard stays on the work after a note, Pause and Resume, and Apply', async ({ page }) => {
  await resetFeedback(page);
  await page.goto(`${T}review`);
  await expect(page.locator('li.dec').first()).toBeVisible();
  await page.keyboard.press('n');
  await page.getByLabel('Note at the playhead').fill('Tighter');
  await page.keyboard.press('Enter');
  await expect(page.getByRole('button', { name: 'Add note', exact: true })).toBeFocused();
  await page.locator('li.dec').nth(1).getByRole('button', { name: /^Reject/ }).click();
  const apply = page.locator('[data-command="review.apply"]');
  await apply.focus();
  await page.keyboard.press('Enter');
  await expect(runLine(page).getByRole('button', { name: 'Pause' })).toBeVisible();
  expect(await body(page)).toBe(false);
  await runLine(page).getByRole('button', { name: 'Pause' }).focus();
  await page.keyboard.press('Enter');
  const resume = runLine(page).getByRole('button', { name: 'Resume' });
  await expect(resume).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(runLine(page).getByRole('button', { name: 'Pause' })).toBeFocused();
  await expect(runLine(page)).toHaveAttribute('data-line', 'new-video', { timeout: 40_000 });
  expect(await body(page)).toBe(false);
});
