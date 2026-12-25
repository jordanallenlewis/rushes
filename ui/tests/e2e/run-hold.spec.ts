import { expect, test } from '@playwright/test';
import { phoneBarDistinct } from './util';

test('a held render signs the requested group before continuing', async ({ page }) => {
  await page.goto('#/take/sample-take/talking-head/run');
  await page.getByRole('button', { name: 'More: cancel run, output folder, shortcuts' }).click();
  await page.getByRole('menuitem', { name: /Run again|Run from the start/ }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Run again' }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Waiting for you' })).toBeVisible({ timeout: 30_000 });
  await expect(page.locator('.status-strip h1')).toHaveText('Waiting for you to sign off the look', { timeout: 40_000 });
  await expect(page.locator('.status-strip .why')).toBeVisible();
  expect(await page.locator('.btn.primary:visible').count()).toBe(1);
  await expect(page.getByTestId('agent-now')).toHaveCount(0);
  await expect(page.getByTestId('agent-question')).toHaveCount(0);
  await expect(page.getByText(/the run stopped/)).toHaveCount(0);
  await expect(page.getByRole('button', { name: /^Questions for you/ })).toHaveCount(0);
  // #236: on a phone the bar's slot signs off, and no item repeats another's name
  await page.setViewportSize({ width: 393, height: 852 });
  expect(await phoneBarDistinct(page)).toBe('');
  await expect(page.locator('.status-strip button')).toHaveText('Sign off the look');
  await page.setViewportSize({ width: 1600, height: 1000 });
  const sign = page.waitForRequest((r) => r.method() === 'POST' && /\/signoff\/look/.test(r.url()));
  const run = page.waitForRequest((r) => r.method() === 'POST' && /\/api\/takes\/sample-take\/run/.test(r.url()));
  await page.getByRole('button', { name: 'Sign off the look' }).click();
  await sign;
  await run;
});

test('Review signs the question of the run and lets it go on', async ({ page }) => {
  await page.goto('#/take/sample-take/talking-head/run');
  await expect(page.locator('.status-strip h1')).toHaveText('Waiting for you to sign off the package', { timeout: 40_000 });
  await page.getByRole('tab', { name: /^Review/ }).first().click();
  const sign = page.waitForRequest((r) => r.method() === 'POST' && /\/signoff\/package/.test(r.url()));
  const run = page.waitForRequest((r) => r.method() === 'POST' && /\/api\/takes\/sample-take\/run/.test(r.url()));
  await page.getByRole('button', { name: 'Sign off the package' }).click();
  await sign;
  expect((await run).postDataJSON()).toMatchObject({ signoff: true });
});
