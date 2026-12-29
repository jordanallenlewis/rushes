import { expect, test } from '@playwright/test';
import { applyButton, submitChange } from './util';

// Against a real `rushes serve` (RUSHES_E2E_URL = the tokenised URL it printed) whose --root holds at least one take.
// RUSHES_E2E_TAKE / RUSHES_E2E_PROFILE name a take with a finished run for the review checks.
const take = process.env.RUSHES_E2E_TAKE;
const profile = process.env.RUSHES_E2E_PROFILE ?? 'talking-head';

test('take list and contract load from the real server', async ({ page }) => {
  await page.goto('');
  await expect(page.getByRole('navigation', { name: 'Where you are' })).toHaveText('Projects');
  await expect(page.locator('article[data-take]').first()).toBeVisible();
});

test('devices: let others use this one, refuse its own address and stop sharing', async ({ page }) => {
  await page.goto('#/hardware');
  const share = page.getByTestId('sharing');
  const sw = share.getByRole('switch', { name: 'Others may use this device' });
  await expect(sw).toHaveAttribute('aria-checked', 'false');
  await sw.click();
  await expect(sw).toBeEnabled();
  const problem = share.locator('.note.bad');
  test.skip(await problem.isVisible(), 'this computer cannot share (no LAN address, or missing LAN extra)');
  const address = (await share.getByTestId('sharing-address').innerText()).trim();
  try {
    await share.getByRole('button', { name: 'Show a code' }).click(); // a code opens on the shared computer only
    const code = (await share.getByTestId('sharing-code').locator('b').innerText()).trim();
    await page.getByRole('button', { name: 'Add device' }).click();
    const dialog = page.getByRole('dialog', { name: 'Add device' });
    await dialog.getByLabel('Address').fill(address);
    await dialog.getByLabel('Code shown on that device').fill(code);
    await expect(dialog.locator('#aw-result')).toContainText('this device');
    await expect(dialog.getByRole('button', { name: 'Pair', exact: true })).toBeDisabled();
    await dialog.getByRole('button', { name: 'Cancel' }).click();
    await expect(share.getByTestId('sharing-code').locator('b')).toHaveText(code);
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
  await page.getByRole('button', { name: 'Duplicate taste' }).click();
  const style = page.getByRole('complementary', { name: 'Taste settings' });
  const camera = style.getByRole('slider', { name: 'Camera motion', exact: true });
  await expect(camera).toBeEnabled();
  // Vlog has a custom pause and post-roll. Check the untouched draft before editing the camera.
  await expect.poll(() => drafts[0]?.set).toMatchObject({ 'cut.max_pause': 1.1, 'cut.post_roll': 0.5, 'cut.max_cuts_per_min': 12 });
  await expect(page.locator('[data-macro="camera"]')).not.toContainText('takes this from the taste’s file');
  await camera.focus();
  await page.keyboard.press('Home');
  await expect.poll(() => drafts.some((d) => d.set?.['moves.style'] === 'off')).toBe(true);
  await expect(page.getByTestId('profile-status')).not.toContainText(/error|not valid/i);
});

test('run view connects to the event stream', async ({ page }) => {
  test.skip(!take, 'RUSHES_E2E_TAKE not set');
  await page.goto(`#/take/${take}/${profile}/run`);
  await expect(page.getByRole('status')).toContainText(/Not started|Running|Paused|Done|Stopped|Failed|Waiting for you/);
  await page.locator('.phases button').first().click();
  await expect(page.locator('.run-view section .step').first()).toBeVisible();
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
  await page.locator('[data-computer="local"] .disclosure').click();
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
  await page.getByRole('button', { name: 'Duplicate taste' }).click();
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

// A disposable, finished take with movable captions, initially at the bottom.
for (const width of [1600, 320]) {
  test(`a typed change plays in both views without reloading at ${width}px`, async ({ page }) => {
    test.skip(!take, 'RUSHES_E2E_TAKE not set');
    test.setTimeout(240_000);
    await page.addInitScript(() => localStorage.setItem('rushes.autonomy', 'hands-off'));
    await page.setViewportSize({ width, height: 900 });
    await page.goto(`#/take/${take}/${profile}/review`);
    const master = async () => {
      if (width === 320) await page.getByRole('button', { name: /^Picture tools/ }).click();
      await page.getByRole('tab', { name: 'Master', exact: true }).click();
    };
    await master();
    const review = page.locator('.review video[src*="/master"]').first();
    const play = async (video: typeof review) => {
      await expect.poll(() => video.evaluate((v: HTMLVideoElement) => v.duration)).toBeGreaterThan(0);
      await video.evaluate(async (v: HTMLVideoElement) => { v.muted = true; v.currentTime = 0; await v.play(); });
      await expect.poll(() => video.evaluate((v: HTMLVideoElement) => v.currentTime)).toBeGreaterThan(0.1);
      await video.evaluate((v: HTMLVideoElement) => v.pause());
    };
    await expect(review).toHaveAttribute('src', /rev=/);
    await play(review);
    const before = await review.getAttribute('src');
    const opened = await page.evaluate(() => performance.timeOrigin);
    if (width === 320) await page.locator('.agent-link').click();
    else await page.getByRole('tab', { name: 'Agent' }).click();
    await page.getByLabel('Message to Rushes').fill(`Move the captions to the ${width === 320 ? 'bottom' : 'top'}.`);
    const response = page.waitForResponse(r => r.request().method() === 'POST' && new URL(r.url()).pathname.endsWith('/thread'));
    await submitChange(page, () => page.getByRole('button', { name: 'Send', exact: true }).click());
    const { data } = await (await response).json();
    expect(data.reply.status).toBe('applied');
    expect(data.run.run_id).toBeTruthy();
    if (width === 320) await page.keyboard.press('Escape');
    await page.waitForResponse(async r => {
      if (!new URL(r.url()).pathname.endsWith('/api/runs') || !r.ok()) return false;
      const runs = (await r.json()).data;
      return runs.some((run: { run_id: string; state: string }) => run.run_id === data.run.run_id && run.state === 'done');
    }, { timeout: 180_000 });
    // Opening Outputs also fetches status. Review must have the new master without a tab change.
    await expect(review).not.toHaveAttribute('src', before!);
    await play(review);
    const after = await review.getAttribute('src');
    await expect(applyButton(page)).toHaveCount(0);
    await expect(page.getByText(/Proposed · Apply/)).toHaveCount(0);
    await page.getByRole('tab', { name: 'Outputs' }).click();
    const output = page.locator('video[aria-label="Master"]');
    await expect(output).toHaveAttribute('src', after!);
    await play(output);
    await page.getByRole('tab', { name: /^Review/ }).click();
    await master();
    await expect(review).toHaveAttribute('src', after!);
    await play(review);
    await expect(applyButton(page)).toHaveCount(0);
    await expect(page.getByText(/Proposed · Apply/)).toHaveCount(0);
    expect(await page.evaluate(() => performance.timeOrigin)).toBe(opened);
  });
}
