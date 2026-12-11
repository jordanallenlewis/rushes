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
  // The body adds only what is new; the headline is not said twice.
  const headline = (await page.getByRole('alert').innerText()).trim();
  expect(await page.locator('.status-strip .why').innerText()).not.toContain(headline.slice(0, 30));
  // One call to action: no stopped-run card, questions folded away, no Live badge, jargon only in details.
  await expect(page.getByTestId('agent-now')).toHaveCount(0);
  await expect(page.getByRole('button', { name: /^Questions for you/ })).toBeVisible();
  await expect(page.locator('figcaption.cap')).toHaveCount(0); // the rendered frame has its captions burned in
  await expect(page.getByRole('button', { name: 'Let the agent decide' })).toHaveCount(0);
  await expect(page.getByText(/^Live ·/)).toHaveCount(0);
  await page.getByRole('region', { name: 'Agent decisions' }).getByRole('button', { name: /Camera moves/ }).click();
  const cards = await page.getByRole('complementary', { name: 'Agent' }).evaluate((el) => { const c = el.cloneNode(true) as HTMLElement; c.querySelectorAll('.raw').forEach((n) => n.remove()); return c.textContent ?? ''; });
  expect(cards).not.toMatch(/scale0|move:|removed:|not: scale/);
  await expect(page.locator('summary', { hasText: 'Mode' })).toBeVisible();
  await expect(page.getByRole('radiogroup')).toHaveCount(0);
  await page.getByText('Technical details').click();
  await expect(page.locator('.technical')).toContainText('bokeh_band_range');
  const final = page.getByRole('region', { name: 'Final check' });
  await expect(final.locator('li').first()).toContainText('failed');
  expect(await page.locator('.btn.primary:visible').count()).toBe(1);
  const request = page.waitForRequest((r) => r.method() === 'POST' && /\/api\/takes\/sample-take\/run/.test(r.url()));
  await page.getByRole('button', { name: 'Re-run with softer blur' }).click();
  expect((await request).postDataJSON()).toEqual({ profile: 'talking-head', from: 'bokeh', set: ['bokeh.strength=0.3'] });
});
