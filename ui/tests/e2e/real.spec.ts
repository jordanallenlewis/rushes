import { expect, test } from '@playwright/test';

// Against a real `rushes serve` (RUSHES_E2E_URL = the tokenised URL it printed) whose --root holds at least one take.
// RUSHES_E2E_TAKE / RUSHES_E2E_PROFILE name a take with a finished run for the review checks.
const take = process.env.RUSHES_E2E_TAKE;
const profile = process.env.RUSHES_E2E_PROFILE ?? 'talking-head';

test('take list and contract load from the real server', async ({ page }) => {
  await page.goto('');
  await expect(page.getByRole('heading', { name: 'Takes' })).toBeVisible();
  await expect(page.locator('article[data-take]').first()).toBeVisible();
});

test('the profile editor sets reviewed keys on a copy (capability profile_keys, #723)', async ({ page }) => {
  // Nothing is saved: a draft only, so the server's computer keeps no profile from this test.
  const drafts: { set?: Record<string, unknown> }[] = [];
  page.on('request', (r) => { if (r.url().includes('/api/profile/draft')) drafts.push(r.postDataJSON()); });
  await page.goto('#/profiles/vlog');
  await page.getByRole('button', { name: 'Duplicate to edit' }).click();
  const style = page.getByRole('complementary', { name: 'Style' });
  const camera = style.getByRole('slider', { name: 'Camera motion', exact: true });
  await expect(camera).toBeEnabled();
  // Vlog has a custom pause and post-roll. Check the untouched draft before editing the camera.
  await expect.poll(() => drafts[0]?.set).toMatchObject({ 'cut.max_pause': 1.1, 'cut.post_roll': 0.5, 'cut.max_cuts_per_min': 12 });
  await expect(page.locator('[data-macro="camera"]')).not.toContainText('takes this from the profile’s file');
  await camera.focus();
  await page.keyboard.press('Home');
  await expect.poll(() => drafts.some((d) => d.set?.['moves.style'] === 'off')).toBe(true);
  await expect(page.getByTestId('profile-status')).not.toContainText(/error|not valid/i);
});

test('run view connects to the event stream', async ({ page }) => {
  test.skip(!take, 'RUSHES_E2E_TAKE not set');
  await page.goto(`#/take/${take}/${profile}/run`);
  await expect(page.getByRole('status')).toContainText(/Idle|Running|Paused|Done|Stopped|Failed|Needs you/);
  await page.getByRole('button', { name: 'Details' }).click();
  await expect(page.getByLabel('Pipeline stages').getByRole('button').first()).toBeVisible();
});

test('review lists decisions and the master seeks with HTTP 206', async ({ page }) => {
  test.skip(!take, 'RUSHES_E2E_TAKE not set');
  const ranges: number[] = [];
  page.on('response', (r) => r.url().includes('/media/') && ranges.push(r.status()));
  await page.goto(`#/take/${take}/${profile}/review`);
  const list = page.getByRole('region', { name: 'Decisions' });
  await expect(list.locator('li.dec').first()).toBeVisible();
  await list.locator('li.dec').nth(3).locator('button.body').click();
  await expect.poll(() => ranges.includes(206), { timeout: 10_000 }).toBe(true);
});
