import { expect, test } from '@playwright/test';
import { applyButton, resetFeedback, waitIdle } from './util';

// "Make this part of your style?" (#392): Apply asks the learn rules, and the offer shows in Review with the takes behind it.
const row = (key: string, current: unknown, proposed: unknown, why: string) => ({
  key, current, proposed, why, rule: 'profile', confidence: 0.75, evidence: { takes: ['monday', 'tuesday', 'friday'], decisions: [], of: 4 },
});

test.beforeEach(async ({ page }) => {
  await waitIdle(page);
  await page.route('**/api/contract', async (route) => { // serve announces `style`; the mock has no style endpoints
    const r = await route.fetch();
    const doc = await r.json();
    doc.data.serve.capabilities.style = true;
    await route.fulfill({ response: r, json: doc });
  });
  await page.route('**/api/profiles/*/learn*', async (route) => {
    const post = route.request().method() === 'POST';
    const rows = [row('captions.position', 0.915, 0.82, 'you moved the captions up'), row('sound.music', 'auto', 'none', 'you removed the music')];
    await route.fulfill({ json: { ok: true, data: { rows: post ? [] : rows, blocked_by_lock: [], rejected: [], takes: ['monday'], own: true, written: [] } } });
  });
  await page.goto('#/take/sample-take/talking-head/review');
  await expect(page.getByRole('region', { name: 'Decisions', exact: true }).locator('li.dec').first()).toBeVisible();
});
test.afterEach(async ({ page }) => { await waitIdle(page); await resetFeedback(page); });

test('Apply offers the repeated corrections as the style, and Accept writes one row', async ({ page }, info) => {
  await expect(page.getByTestId('style-offer')).toHaveCount(0);
  await page.getByRole('region', { name: 'Decisions', exact: true }).locator('li.dec').filter({ hasText: 'Piece 2' }).getByRole('button', { name: /^Reject/ }).click();
  await applyButton(page).click();
  const offer = page.getByTestId('style-offer');
  await expect(offer).toBeVisible();
  await expect(offer).toContainText('seen in 3 of 4 takes: monday, tuesday, friday');
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-${info.project.name}.png` });
  const answered = page.waitForRequest((r) => r.method() === 'POST' && /\/learn$/.test(new URL(r.url()).pathname));
  await offer.locator('[data-learn="captions.position"]').getByRole('button', { name: 'Accept' }).click();
  expect((await answered).postDataJSON()).toEqual({ accept: ['captions.position'] });
  await expect(offer.locator('[data-learn]')).toHaveCount(1);
  await offer.getByRole('button', { name: 'Not now' }).click();
  await expect(offer).toHaveCount(0);
});
