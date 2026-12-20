import { expect, test } from '@playwright/test';
import { openMode, waitIdle } from './util';

async function startExistingRun(page: import('@playwright/test').Page) {
  await page.getByRole('button', { name: 'More: cancel run, output folder, shortcuts' }).click();
  await page.getByRole('menuitem', { name: /Run again|Run from the start/ }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Run again' }).click();
}

async function cancelLiveRun(page: import('@playwright/test').Page) {
  await page.getByRole('button', { name: 'More: cancel run, output folder, shortcuts' }).click();
  await page.getByRole('menuitem', { name: 'Cancel run' }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Cancel run' }).click();
}

// First in the file: it reads the recorded run, before any test here starts a new one.
test('agent panel shows decisions with reasons from a recorded run (audit view)', async ({ page }) => {
  await page.goto('#/take/sample-take/talking-head/run');
  const agent = page.getByRole('complementary', { name: 'Agent' });
  await expect(agent).toContainText('Keep the second attempt');
  await expect(agent).toContainText('Instead of: First attempt (false start)');
  // serve's own shapes (events.py): decided with message / chosen / reason / decision_id, and a notice
  await agent.getByRole('button', { name: /Camera moves/ }).click(); // two camera moves group; the single decisions show inline
  await expect(agent).toContainText('Push in to 112% at 0:12');
  await expect(agent).toContainText('covers the jump cut at 0:12');
  await agent.getByText('Details', { exact: true }).first().click(); // the raw record lives behind the card's details
  await expect(agent).toContainText('punch-in at 12.40 s: kind punch-in');
  await expect(page.getByRole('button', { name: /note.*no face track on part 4 of the video/i })).toBeVisible();
  await agent.getByRole('button', { name: /^Questions for you/ }).click(); // a finished run folds its questions away
  await expect(agent.getByRole('button', { name: 'Let the agent decide' })).toBeVisible();
});

test('after the run the agent waits for the review', async ({ page }) => {
  await page.goto('#/take/sample-take/talking-head/review');
  await expect(page.getByTestId('agent-now')).toHaveCount(0); // the Review button already says it
});

test('run view follows a live run: stages, frame, device, pause and cancel', async ({ page }) => {
  await page.goto('#/take/sample-take/talking-head/run');
  await page.getByRole('button', { name: 'Details' }).click();
  await expect(page.getByLabel('Pipeline stages')).toBeVisible();
  await waitIdle(page);
  // This mock serves capabilities.signoff: hands-on sends `signoff: true` and the server takes it.
  await openMode(page);
  await page.getByRole('radio', { name: 'Hands-on' }).click();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('menu')).toHaveCount(0);
  const req = page.waitForRequest((r) => r.method() === 'POST' && /\/api\/takes\/[^/]+\/run/.test(r.url()));
  await startExistingRun(page);
  expect((await req).postDataJSON()).toEqual({ profile: 'talking-head', signoff: true });
  await expect(page.getByRole('status').filter({ hasText: 'Running' })).toBeVisible();
  // Pause and resume first: the replay is fast, so the run must still be going when the button is pressed.
  await page.getByRole('button', { name: 'Pause', exact: true }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Paused' })).toBeVisible();
  await page.getByRole('button', { name: 'Resume' }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Running' })).toBeVisible();
  await page.keyboard.press('P');
  await expect(page.getByRole('alertdialog')).toContainText('Pause this run?');
  await page.getByRole('alertdialog').getByRole('button', { name: 'Keep running' }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Running' })).toBeVisible();
  // The mock replays the recorded run: a picture stage starts and reports its device and frames.
  await expect(page.getByLabel(/^(matte|skin|bokeh|render): running$/)).toBeVisible({ timeout: 30_000 });
  await expect(page.getByLabel('Live frame').locator('img').first()).toBeVisible();
  await cancelLiveRun(page);
  await expect(page.getByRole('status').filter({ hasText: 'Stopped' })).toBeVisible({ timeout: 10_000 });
});

test('agent panel: deciding between, and pick this instead', async ({ page }) => {
  await page.goto('#/take/sample-take/talking-head/run');
  await waitIdle(page);
  await startExistingRun(page);
  const deciding = page.getByRole('region', { name: 'Deciding between' });
  await expect(deciding).toBeVisible({ timeout: 20_000 });
  await deciding.getByRole('button', { name: 'Pick this instead' }).first().click();
  await expect(page.getByRole('status').filter({ hasText: 'Asked the agent to use' })).toBeVisible();
  await cancelLiveRun(page);
});

// Here, not in review.spec: every test that starts a run lives in this file, so they never race for the folder.
test('look sliders render a draft (polled, no events) and switch the player to it', async ({ page }) => {
  await page.goto('#/take/sample-take/talking-head/review');
  await waitIdle(page);
  await page.getByRole('button', { name: 'Look', exact: true }).click();
  await page.getByRole('button', { name: /Preview draft/ }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Draft ready' })).toBeVisible({ timeout: 15_000 });
  await expect(page.getByRole('tab', { name: /Draft/ })).toHaveAttribute('aria-selected', 'true');
});

// GUI2: #22 live scrub and the SCHED lane view (the mock adds lane / waits_on and keeps every live frame: MOCK-ONLY).
test('live scrub: scrub back through rendered frames, then go live; lanes show what runs where and what waits', async ({ page }) => {
  await page.goto('#/take/sample-take/talking-head/run');
  await waitIdle(page);
  await startExistingRun(page);
  await page.getByRole('button', { name: 'Details' }).click();
  const lanes = page.getByRole('region', { name: 'Machine lanes' });
  await expect(lanes).toBeVisible({ timeout: 20_000 });
  await expect(lanes.getByLabel('Lane local CPU')).toBeVisible();
  await expect(lanes.getByLabel('Lane 5080 worker')).toBeVisible();
  await expect(lanes).toContainText('waits for');
  const slider = page.getByRole('slider', { name: /^Scrub rendered (matte|skin|bokeh|render) frames$/ });
  await expect(slider).toBeVisible({ timeout: 30_000 });
  await expect.poll(() => slider.locator('i.tick').count(), { timeout: 20_000 }).toBeGreaterThan(1);
  await page.getByRole('button', { name: 'Pause', exact: true }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Paused' })).toBeVisible();
  // Lanes hold while paused: a stage runs on one of them.
  await expect(lanes.locator('.run').first()).toBeVisible();
  // Close Details so the transport is back on screen for the drag below.
  await page.getByRole('button', { name: 'Details', exact: true }).click();

  // Touch first: 44 px targets.
  const edge = page.getByRole('switch', { name: 'Follow live' });
  await expect(edge).toHaveAttribute('aria-checked', 'true');
  expect((await edge.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  const box = (await slider.boundingBox())!;
  expect(box.height).toBeGreaterThanOrEqual(44);

  // Drag to the start: the frame pins to the earliest rendered frame.
  await page.mouse.move(box.x + box.width * 0.5, box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.move(box.x + 2, box.y + box.height / 2, { steps: 4 });
  await page.mouse.up();
  const frame = page.getByLabel('Live frame');
  await expect(frame).toContainText('rendered frame');
  await expect(edge).toHaveAttribute('aria-checked', 'false');
  const t0 = await slider.getAttribute('aria-valuenow');
  await slider.press('ArrowRight');
  await expect(slider).not.toHaveAttribute('aria-valuenow', t0 ?? '');
  await edge.click();
  await expect(edge).toHaveAttribute('aria-checked', 'true');
  await expect(frame).not.toContainText('rendered frame');

  await page.getByRole('button', { name: 'Resume' }).click();
  await cancelLiveRun(page);
  await expect(page.getByRole('status').filter({ hasText: 'Stopped' })).toBeVisible({ timeout: 10_000 });
});
