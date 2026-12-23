import { expect, test } from '@playwright/test';

// Against a real `rushes serve` (RUSHES_E2E_URL = the tokenised URL it printed) whose --root holds at least one take.
// RUSHES_E2E_TAKE / RUSHES_E2E_PROFILE name a take with a finished run for the review checks.
const take = process.env.RUSHES_E2E_TAKE;
const profile = process.env.RUSHES_E2E_PROFILE ?? 'talking-head';

test('take list and contract load from the real server', async ({ page }) => {
  await page.goto('');
  await expect(page.getByRole('navigation', { name: 'Where you are' })).toHaveText('Projects');
  await expect(page.locator('article[data-take]').first()).toBeVisible();
});

test('workers: share this computer, pair with it by its code, test, switch and remove it, stop sharing', async ({ page }) => {
  // This studio pairs with itself: the shared computer and the one that adds it are the same here.
  await page.goto('#/hardware');
  const share = page.getByTestId('sharing');
  const sw = share.getByRole('switch', { name: 'Share this computer' });
  await expect(sw).toHaveAttribute('aria-checked', 'false');
  await sw.click();
  await expect(sw).toHaveAttribute('aria-checked', 'true');
  const problem = share.locator('.note.bad');
  test.skip(await problem.isVisible(), 'this computer cannot share (no LAN address, or no cryptography package)');
  const address = (await share.getByTestId('sharing-address').innerText()).trim();
  try {
    await share.getByRole('button', { name: 'Show a code' }).click(); // a code opens on the shared computer only
    const code = (await share.getByTestId('sharing-code').locator('b').innerText()).trim();
    await page.getByRole('button', { name: 'Add worker' }).click();
    const dialog = page.getByRole('dialog', { name: 'Add worker' });
    await dialog.getByLabel('Address').fill(address);
    await dialog.getByLabel('Code shown on that computer').fill('000 000' === code ? '111 111' : '000 000');
    await dialog.getByRole('button', { name: 'Pair', exact: true }).click();
    await expect(dialog.locator('#aw-result')).toContainText('wrong code');
    await dialog.getByLabel('Code shown on that computer').fill(code);
    await dialog.getByRole('button', { name: 'Pair', exact: true }).click();
    await expect(dialog).toBeHidden();
    await expect(page.getByText('was paired. It applies to the next run.')).toBeVisible();
    await expect(share.getByTestId('sharing-pairs').locator('li')).toHaveCount(1); // listed on the shared computer
    const details = page.getByRole('complementary', { name: 'Device' });
    await expect(details.getByTestId('worker-url')).toHaveText(address);
    await details.getByRole('button', { name: 'Test connection' }).click();
    await expect(details.getByRole('status')).toContainText(/Answered in \d+ ms|busy/);
    // a computer without a GPU lists no device to switch: its row then has none
    const device = page.locator('[data-device^="paired-"]').getByRole('switch');
    if (await device.count()) {
      const was = await device.getAttribute('aria-checked');
      await device.click();
      await expect(device).not.toHaveAttribute('aria-checked', was ?? '');
    }
    await details.getByTestId('worker-remove').click();
    await expect(page.getByText('It no longer takes footage from this computer.')).toBeVisible();
  } finally {
    await sw.click();
    await expect(sw).toHaveAttribute('aria-checked', 'false');
  }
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

test('hardware samples arrive only while Hardware is open', async ({ page }) => {
  let samples = 0;
  page.on('request', (r) => { if (r.url().includes('/api/hardware/live')) samples++; });
  await page.goto('#/hardware');
  await page.locator('[data-device="cpu"] .pick').click();
  await expect(page.getByRole('heading', { name: 'Last jobs' })).toBeVisible();
  await expect.poll(() => samples).toBeGreaterThan(1);
  await page.evaluate(() => { location.hash = '#/profiles/vlog'; });
  await expect(page.getByTestId('profile-sample')).toBeVisible();
  await expect(page.locator('[data-device="cpu"]')).toHaveCount(0);
  const count = samples;
  await page.waitForTimeout(1250);
  expect(samples).toBe(count);
});

test('the real sample wipe renders a saved profile and changes with a draft', async ({ page }) => {
  await page.goto('#/profiles/vlog');
  const sample = page.getByTestId('profile-sample');
  const ready = sample.locator('.stack.ready');
  await expect(ready).toBeVisible();
  await page.getByRole('button', { name: 'Duplicate to edit' }).click();
  const slider = page.getByRole('slider', { name: 'Camera motion', exact: true });
  async function frame(key: string) {
    const previous = await sample.getAttribute('data-preview');
    await slider.press(key);
    await expect(sample).not.toHaveAttribute('data-preview', previous!);
    await expect(page.getByRole('progressbar', { name: 'Rendering the sample' })).toHaveCount(0);
    await expect(ready).toBeVisible();
    return ready.screenshot({ animations: 'disabled' });
  }
  const still = await frame('Home');
  expect(await frame('End')).not.toEqual(still);
});
