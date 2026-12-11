import { expect, test } from '@playwright/test';

test('a held render signs the requested group before continuing', async ({ page }) => {
  await page.goto('#/take/sample-take/talking-head/run');
  await page.getByRole('button', { name: 'More: cancel run, output folder, shortcuts' }).click();
  await page.getByRole('menuitem', { name: /Run again|Run from the start/ }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Run again' }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Needs you' })).toBeVisible({ timeout: 30_000 });
  await expect(page.locator('.status-strip h1')).toHaveText('Your turn: sign off the look', { timeout: 40_000 });
  await expect(page.getByRole('list', { name: 'Sign-off steps' })).toContainText('Cut ✓ signed');
  expect(await page.locator('.btn.primary:visible').count()).toBe(1);
  // The banner already says it: no second "waiting" card in the rail, and the questions stay open to answer.
  await expect(page.getByTestId('agent-now')).toHaveCount(0);
  await expect(page.getByText(/the run stopped/)).toHaveCount(0);
  await expect(page.getByRole('button', { name: /^Questions for you/ })).toHaveCount(0);
  const sign = page.waitForRequest((r) => r.method() === 'POST' && /\/signoff\/look/.test(r.url()));
  const run = page.waitForRequest((r) => r.method() === 'POST' && /\/api\/takes\/sample-take\/run/.test(r.url()));
  await page.getByRole('button', { name: 'Sign off the look' }).click();
  await sign;
  await run;
});
