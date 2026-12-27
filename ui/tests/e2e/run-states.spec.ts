import { expect, test } from '@playwright/test';
import type { Page } from '@playwright/test';
import { phoneBarDistinct, resetFeedback } from './util';

async function startRun(page: Page) {
  await page.goto('#/take/sample-take/talking-head/run');
  await page.getByRole('button', { name: 'More: cancel run, output folder, shortcuts' }).click();
  await page.getByRole('menuitem', { name: /Run again|Run from the start/ }).click();
  const dialog = page.getByRole('alertdialog');
  await expect(dialog).toBeVisible();
  await dialog.getByRole('button', { name: 'Run again' }).click();
}

// First in this file: the recorded run is finished, and the tests below start another one.
test.describe('phone, finished run', () => {
  test.use({ viewport: { width: 393, height: 852 }, hasTouch: true });
  test.beforeEach(async ({ page }) => resetFeedback(page));
  test('a finished run offers the video, with one name per button', async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem('rushes.autonomy', 'hands-off'));
    await page.goto('#/take/sample-take/talking-head/run');
    const bar = page.getByRole('navigation', { name: 'Project controls' });
    await expect(page.locator('.preview video')).toBeVisible();
    const names = (await bar.getByRole('button').or(bar.getByRole('tab')).allInnerTexts()).map((x) => x.trim());
    expect(new Set(names).size).toBe(names.length);
    await expect(page.getByText('Last frame rendered')).toHaveCount(0);
    expect(await page.locator('.btn.primary:visible').count()).toBe(1);
    await bar.getByRole('tab', { name: 'Outputs' }).click();
    await expect(page.locator('video')).toBeVisible();
    await expect(bar.getByRole('button', { name: 'Watch' })).toHaveCount(0);
  });

  test('a completed run with optional questions offers Watch and never claims to wait for review', async ({ page }) => {
    await page.goto('#/take/sample-take/talking-head/run');
    const bar = page.getByRole('navigation', { name: 'Project controls' });
    await expect(page.getByRole('button', { name: 'Agent, 2 questions' })).toBeVisible();
    expect(await phoneBarDistinct(page)).toBe('');
    await expect(bar.getByRole('tab', { name: 'Review' })).not.toHaveClass(/attention/);
    await expect(page.getByText('Waiting for you')).toHaveCount(0);
  });

  test('Pause stays available while optional changes queue and questions go through', async ({ page }) => {
    await page.emulateMedia({ reducedMotion: 'reduce', colorScheme: 'light' });
    const active = { run_id: 'active-test', take: 'sample-take', profile: 'talking-head', state: 'running', argv: [] };
    await page.route('**/api/runs', route => route.fulfill({ json: {
      rushes_json: 1, command: 'serve runs', ok: true, warnings: [], data: [active],
    } }));
    await page.goto('#/take/sample-take/talking-head/run');
    await expect(page.locator('.status-pill')).toContainText('Running');
    const bar = page.getByRole('navigation', { name: 'Project controls' });
    await expect(page.locator('.status-strip').getByRole('button', { name: 'Pause' })).toBeVisible();
    // The sentence has the whole width, so a longer one does not push the picture down.
    const line = page.locator('.status-strip h1');
    const strip = (await page.locator('.status-strip').boundingBox())!;
    expect((await line.boundingBox())!.width).toBeGreaterThan(strip.width - 2);
    expect(await phoneBarDistinct(page)).toBe('');
    const answer = page.getByRole('button', { name: /^Agent, / });
    await answer.click();
    const prompt = page.getByTestId('agent-question');
    await expect(prompt).toBeFocused();
    await expect(prompt).toBeInViewport();
    await expect(prompt).toContainText("I'll keep working.");
    await expect(page.getByText('Changes wait until this run ends')).toBeVisible();
    await expect(page.getByRole('button', { name: 'Queue', exact: true })).toBeDisabled();
    await prompt.getByText('Key lines only').click();
    const box = page.getByLabel('Message to Rushes');
    const asked = page.waitForRequest(r => r.method() === 'POST' && r.url().includes('/thread'));
    await box.fill('Why this opening?');
    await box.press('Enter');
    expect((await asked).postDataJSON()).toMatchObject({ mode: 'ask' });
    const remove = prompt.getByRole('button', { name: 'Remove zoom' });
    await expect(remove).toBeInViewport();
    expect((await remove.boundingBox())!.height).toBeGreaterThanOrEqual(44);
    await remove.click();
    const queued = page.getByRole('log').locator('.you').filter({ hasText: 'Remove zoom' }).filter({ hasText: 'Queued' });
    await queued.getByRole('button', { name: 'Cancel' }).click();
    await expect(remove).toBeVisible();
    await page.keyboard.press('Escape');
    await answer.click();
    await expect(prompt).toBeFocused();
    await expect(remove).toBeInViewport();
  });

  test('signed and hands-off offers the video and the Review tab is plain', async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem('rushes.autonomy', 'hands-off'));
    await page.route(/\/api\/takes\/sample-take\/signoff\?/, async (route) => {
      const res = await route.fetch();
      const env = await res.json();
      const groups = env.data.groups.map((g: object) => ({ ...g, state: 'signed', can_sign: true }));
      await route.fulfill({ response: res, json: { ...env, data: { ...env.data, groups } } });
    });
    await page.goto('#/take/sample-take/talking-head/run');
    await expect(page.locator('.status-strip h1')).toContainText('Ready');
    expect(await phoneBarDistinct(page)).toBe('');
    await expect(page.getByRole('navigation', { name: 'Project controls' }).getByRole('tab', { name: 'Review', exact: true })).not.toHaveClass(/attention/);
  });

  test('idle: the slot starts the run', async ({ page }) => {
    await page.goto('#/take/obs-take/talking-head/run');
    await expect(page.getByText('This project has not run yet')).toBeVisible();
    expect(await phoneBarDistinct(page)).toBe('Make the video'); // the Run tab is beside it
  });
});

// #352: serve answers status and sign-off from the run folder when the run's profile is not installed here, and says so.
test('a finished run whose profile is not installed shows read-only, with one note', async ({ page }) => {
  const missing = { profile: 'talking-head', message: "profile 'talking-head' is not installed here: this run can be viewed but not re-run", fix: 'to re-run it, copy talking-head.toml into ~/.config/rushes/profiles (or the projects\' profiles folder), or pass --profile-path with the folder that holds it' };
  for (const what of ['status', 'signoff']) {
    await page.route(new RegExp(`/api/takes/sample-take/${what}\\?`), async (route) => {
      const res = await route.fetch();
      const env = await res.json();
      await route.fulfill({ response: res, json: { ...env, data: { ...env.data, profile_missing: missing } } });
    });
  }
  await page.goto('#/take/sample-take/talking-head/run');
  const note = page.getByRole('note', { name: 'Read-only run' });
  await expect(note).toContainText('talking-head');
  await expect(note).toContainText('talking-head.toml');
  await expect(page.locator('.status-strip h1')).toBeVisible();
  await expect(page.getByText(/No profile called/)).toHaveCount(0);
  await page.getByRole('button', { name: 'More: cancel run, output folder, shortcuts' }).click();
  await expect(page.getByRole('menuitem', { name: /Run again|Run from the start|Start the run/ })).toHaveCount(0);
  await page.keyboard.press('Escape');
  await page.getByRole('tab', { name: 'Review' }).first().click();
  await expect(page.getByRole('note', { name: 'Read-only run' })).toHaveCount(1);
  await expect(page.locator('.toast')).toHaveCount(0);
  await page.getByRole('tab', { name: 'Outputs' }).first().click();
  await expect(page.locator('video').first()).toBeVisible();
});

// #354: once the run has finished, the main picture is the master, not the low-resolution last live frame.
test('a finished run shows the master as its main picture', async ({ page }) => {
  await page.goto('#/take/sample-take/talking-head/run');
  await expect(page.locator('.status-strip h1')).toContainText('Ready');
  const picture = page.locator('.run-view .preview figure');
  const video = picture.locator('video');
  await expect(video).toBeVisible();
  expect(await video.getAttribute('src')).toMatch(/\/media\/sample-take\/talking-head\/master(\?|$)/);
  await expect(picture.locator('img')).toHaveCount(0);
  await expect(page.getByText('Last frame rendered')).toHaveCount(0);
  await expect.poll(() => video.evaluate((v: HTMLVideoElement) => v.readyState)).toBeGreaterThan(0); // the file plays
});

// #351: on a finished run, the Details panel (stage row, Sources and Gates cards) stays inside its column.
test('the Details panel of a finished run fits its column at 1920x1080', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await page.goto('#/take/sample-take/talking-head/run');
  await expect(page.locator('.status-strip h1')).toContainText('Ready');
  await page.locator('.phases button').first().click();
  const panel = page.locator('.run-view > .top');
  await expect(panel).toBeVisible();
  await expect(panel.locator('section .step').first()).toBeVisible();
  const fit = await page.evaluate(() => {
    const doc = document.documentElement;
    const panel = document.querySelector('.run-view > .top')!.getBoundingClientRect();
    const column = document.querySelector('.run-view')!.getBoundingClientRect();
    // what scrolls inside its own box (the stage graph) may be wider; nothing else may reach past the column
    const inScroller = (el: Element) => { for (let p = el.parentElement; p && !p.classList.contains('top'); p = p.parentElement) if (/auto|scroll/.test(getComputedStyle(p).overflowX)) return true; return false; };
    const wide = [...document.querySelectorAll('.run-view > .top *')].filter((el) => el.getBoundingClientRect().right > column.right + 1 && !inScroller(el));
    return { page: doc.scrollWidth <= doc.clientWidth, panel: panel.right <= column.right + 1, wide: wide.slice(0, 3).map((el) => el.className) };
  });
  expect(fit).toEqual({ page: true, panel: true, wide: [] });
});

test('running and paused states keep one clear action', async ({ page }) => {
  await startRun(page);
  const pill = page.getByRole('status').filter({ hasText: 'Running' });
  await expect(pill).toBeVisible();
  await expect(page.locator('.status-strip h1')).not.toHaveText('Starting the run', { timeout: 20_000 });
  // Evidence from the new run's own stream, not the earlier recorded one.
  await expect(page.locator('.phases [aria-current]')).toBeVisible({ timeout: 20_000 });
  const phases = page.locator('.phases button');
  await expect.poll(() => phases.count()).toBeGreaterThan(0);
  expect(await phases.count()).toBeLessThanOrEqual(5);
  await expect(page.getByRole('progressbar', { name: 'Edit progress' })).toBeVisible();
  await expect(page.locator('header').getByRole('button', { name: 'Cancel', exact: true })).toHaveCount(0);
  expect(await page.locator('.btn.primary:visible').count()).toBeLessThanOrEqual(1);
  // Live frames from the engine that say their captions are burned in never get the caption layer on top.
  await expect(page.getByAltText('Latest preview')).toBeVisible({ timeout: 20_000 });
  await expect(page.locator('figcaption.cap')).toHaveCount(0);
  // No raw lane ids in the compute line.
  const compute = page.locator('.status-strip .compute');
  if (await compute.count()) await expect(compute).not.toContainText(/worker[- ]gpu|gpu GPU/i);
  await expect(page.getByTestId('agent-now')).toHaveCount(0);

  await page.getByRole('button', { name: 'More: cancel run, output folder, shortcuts' }).click();
  await page.getByRole('menuitem', { name: 'Cancel run' }).click();
  const cancel = page.getByRole('alertdialog');
  await expect(cancel).toContainText('Cancel the run for sample-take?');
  await cancel.getByRole('button', { name: 'Keep running' }).click();
  await expect(cancel).toBeHidden();

  await page.locator('.phases button').first().click();
  await expect(page.locator('.run-view section .step').first()).toBeVisible();
  expect(await page.locator('.btn.primary:visible').count()).toBeLessThanOrEqual(1);
  await page.getByRole('button', { name: 'Pause' }).first().click();
  await expect(page.getByRole('status').filter({ hasText: 'Paused' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Resume' }).first()).toHaveClass(/primary/);
  await expect(page.locator('.status-strip').getByRole('button', { name: 'Resume' })).toBeFocused();
  expect(await page.locator('.btn.primary:visible').count()).toBe(1);
});

test.describe('phone', () => {
  test.use({ viewport: { width: 393, height: 852 }, hasTouch: true });
  test('uses the bottom view bar without horizontal overflow', async ({ page }) => {
    await page.goto('#/take/sample-take/talking-head/run');
    const bottom = page.getByRole('tablist', { name: 'Take views' });
    await expect(bottom).toBeVisible();
    await expect(page.locator('header .brand span')).toBeHidden();
    await expect(page.locator('header [role="tablist"]')).toBeHidden();
    for (const button of await bottom.locator('button').all()) expect((await button.boundingBox())!.height).toBeGreaterThanOrEqual(44);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  });

  // #236: the run the test above paused: paused, then running, each with one name per item
  test('paused and running keep one name per item in the bar', async ({ page }) => {
    await page.goto('#/take/sample-take/talking-head/run');
    await expect(page.getByRole('status').filter({ hasText: 'Paused' })).toBeVisible();
    expect(await phoneBarDistinct(page)).toBe('');
    await page.locator('.status-strip').getByRole('button', { name: 'Resume' }).click();
    await expect(page.locator('.status-strip').getByRole('button', { name: 'Pause' })).toBeVisible();
    expect(await phoneBarDistinct(page)).toBe('');
  });
});
