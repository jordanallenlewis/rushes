import { expect, test } from '@playwright/test';

test('a failed check explains the problem and sends the named repair', async ({ page }) => {
  await page.goto('#/take/sample-take/talking-head/run');
  await page.getByRole('button', { name: 'More: cancel run, output folder, shortcuts' }).click();
  await page.getByRole('menuitem', { name: /Run again|Run from the start/ }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Run again' }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Failed a check' })).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole('alert')).toContainText('The final check failed');
  await expect(page.locator('.status-strip')).toContainText('Nothing was published');
  await expect(page.getByRole('button', { name: 'Re-run with softer blur' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Turn blur off and re-run' })).toBeVisible();
  await page.getByText('Technical details').click();
  await expect(page.locator('.technical')).toContainText('bokeh_band_range');
  const final = page.getByRole('region', { name: 'Final check' });
  await expect(final.locator('li').first()).toContainText('failed');
  expect(await page.locator('.btn.primary:visible').count()).toBe(1);
  const request = page.waitForRequest((r) => r.method() === 'POST' && /\/api\/takes\/sample-take\/run/.test(r.url()));
  await page.getByRole('button', { name: 'Re-run with softer blur' }).click();
  expect((await request).postDataJSON()).toEqual({ profile: 'talking-head', from: 'bokeh', set: ['bokeh.strength=0.3'] });
});
