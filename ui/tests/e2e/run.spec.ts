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
test('agent panel says each decision with its reason from a recorded run (audit view)', async ({ page }) => {
  await page.goto('#/take/sample-take/talking-head/run');
  const agent = page.getByRole('complementary', { name: 'Agent' });
  const decision = (text: string) => agent.getByTestId('agent-decision').filter({ hasText: text });
  await expect(agent).toContainText('I kept the second take because you finished the sentence and spoke more steadily.');
  const retake = decision('I kept the second take');
  await retake.getByRole('button', { name: /^Actions for/ }).click();
  await retake.getByRole('button', { name: /^Details:/ }).click(); // what it turned down, how sure, the raw record: behind Details
  await expect(retake).toContainText('Instead of: First attempt (false start)');
  // serve's own shapes (events.py): decided with message / chosen / reason / decision_id, and a notice
  await expect(agent).toContainText('I zoomed in at 0:12 to hide the cut.');
  const timed = decision('I zoomed in at 0:12');
  await timed.getByRole('button', { name: /^Actions for/ }).click();
  await timed.getByRole('button', { name: 'Details' }).click();
  await expect(timed).not.toContainText('kind punch-in');
  await expect(timed).toContainText('How sure: fairly sure, 87%');
  // a note is a message of its own, and a question stays open at the bottom with its choices
  await expect(agent.getByTestId('agent-notes')).toContainText(/I lost track of your face/i);
  const question = agent.getByTestId('agent-question').filter({ hasText: 'Which lines should have captions?' });
  await expect(question.getByRole('button', { name: 'Key lines only' })).toBeVisible();
  await expect(question.getByRole('button', { name: /Current:.*Every sentence/ })).toBeVisible();
  await expect(agent.getByRole('textbox')).toHaveCount(1);
});

// These two read the recorded run as well, so they too come before any test here starts a run.
test.describe('the recorded run at 1920', () => {
  test.use({ viewport: { width: 1920, height: 1080 } });

  test('a finished run is one line with the way on: Review is the primary action', async ({ page }) => {
    await page.goto('#/take/sample-take/talking-head/run');
    const strip = page.locator('.status-strip');
    await expect(strip.locator('h1')).toHaveText(/^Finished in \d+:\d\d · \d+ s video · (\d+) of \1 checks passed$/);
    await expect(page.locator('.preview video')).toBeVisible();
    await expect(page.getByRole('list', { name: 'Phases' })).toHaveCount(0);
    await expect(strip.getByRole('button', { name: 'Review' })).toHaveClass(/primary/);
    await expect(strip.getByRole('button')).toHaveCount(1);
    expect(await page.locator('.btn.primary:visible').count()).toBe(1);
    await strip.getByRole('button', { name: 'Review' }).click();
    await expect(page).toHaveURL(/\/review$/);
  });

  test('a finished run has one player: the video with its own controls, no second timeline', async ({ page }) => {
    await page.goto('#/take/sample-take/talking-head/run');
    const frame = page.getByLabel('Video preview');
    const video = frame.getByLabel('The finished video');
    await expect(video).toBeVisible();
    await expect(video).toHaveJSProperty('controls', true);
    await expect(page.getByRole('slider', { name: /^Scrub rendered/ })).toHaveCount(0);
    await page.locator('.status-strip h1').click();
    await page.keyboard.press('Space');
    await expect.poll(() => video.evaluate((v: HTMLVideoElement) => v.paused)).toBe(false);
    await page.keyboard.press('Space');
    await expect.poll(() => video.evaluate((v: HTMLVideoElement) => v.paused)).toBe(true);
    // on a link as well: a browser follows one with Enter only
    await page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Settings' }).focus();
    await page.keyboard.press('Space');
    await expect.poll(() => video.evaluate((v: HTMLVideoElement) => v.paused)).toBe(false);
    await page.keyboard.press('Space');
    // the preview fills its row with no frame around it
    const box = (await frame.boundingBox())!;
    expect(box.height).toBeGreaterThan(300);
    const place = (await page.locator('.preview').boundingBox())!;
    expect(Math.min(place.width - box.width, place.height - box.height)).toBeLessThan(1);
    expect(await frame.evaluate((el) => getComputedStyle(el).borderTopWidth)).toBe('0px');
  });
});

test('after the run the agent waits for the review', async ({ page }) => {
  await page.goto('#/take/sample-take/talking-head/review');
  await expect(page.getByTestId('agent-now')).toHaveCount(0); // the Review button already says it
});

test('run view follows a live run: stages, frame, device, pause and cancel', async ({ page }) => {
  await page.goto('#/take/sample-take/talking-head/run');
  await page.locator('.phases button').first().click();
  await expect(page.locator('.run-view section .step').first()).toBeVisible();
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
  await expect(page.getByAltText('Latest preview')).toBeVisible({ timeout: 30_000 });
  await expect(page.getByLabel('Video preview').locator('img').first()).toBeVisible();
  await cancelLiveRun(page);
  await expect(page.getByRole('status').filter({ hasText: 'Stopped' })).toBeVisible({ timeout: 10_000 });
});

test('agent panel: deciding between, and pick this instead', async ({ page }) => {
  await page.goto('#/take/sample-take/talking-head/run');
  await waitIdle(page);
  await startExistingRun(page);
  const deciding = page.getByRole('region', { name: 'Deciding between' });
  await expect(deciding).toBeVisible({ timeout: 20_000 });
  await expect(deciding.getByRole('meter')).toHaveCount(0);
  await expect(deciding.getByText('Recommended')).toBeVisible();
  await expect(deciding.getByRole('button', { name: /Play Take 1/ })).toBeVisible();
  await deciding.locator('summary').first().click();
  await expect(deciding.getByText(/score: 0.41/)).toBeVisible();
  await deciding.getByRole('button', { name: 'Use take 1' }).click();
  await expect(page.getByRole('log').getByText('Queued')).toBeVisible();
  await page.getByRole('log').getByRole('button', { name: 'Cancel' }).click();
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
test('live scrub: scrub back through rendered frames, then go live with the phase open', async ({ page }) => {
  await page.goto('#/take/sample-take/talking-head/run');
  await waitIdle(page);
  await startExistingRun(page);
  await page.locator('.phases button').first().click();
  await expect(page.locator('.phases [aria-expanded=true]')).toBeVisible();
  const slider = page.getByRole('slider', { name: /^Scrub rendered video frames$/ });
  await expect(slider).toBeVisible({ timeout: 30_000 });
  await expect.poll(() => slider.locator('i.tick').count(), { timeout: 20_000 }).toBeGreaterThan(1);
  await page.getByRole('button', { name: 'Pause', exact: true }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Paused' })).toBeVisible();
  // Touch first: a 44 px strip. While it follows the newest frame there is nothing to jump to.
  const edge = page.getByRole('button', { name: /^Jump to live/ });
  await expect(edge).toHaveCount(0);
  const box = (await slider.boundingBox())!;
  expect(box.height).toBeGreaterThanOrEqual(44);
  const head = await slider.locator('.head').evaluate((el) => { const s = getComputedStyle(el); return { width: s.width, colour: s.backgroundColor }; });
  const ink = await page.evaluate(() => { const i = document.createElement('i'); i.style.color = 'var(--c-playhead)'; document.body.append(i); const c = getComputedStyle(i).color; i.remove(); return c; });
  expect(head).toEqual({ width: '1px', colour: ink });

  // Drag to the start: the frame pins to the earliest rendered frame.
  await page.mouse.move(box.x + box.width * 0.5, box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.move(box.x + 2, box.y + box.height / 2, { steps: 4 });
  await page.mouse.up();
  const frame = page.getByLabel('Video preview');
  await expect(frame.getByAltText('Selected frame')).toBeVisible();
  await expect(edge).toBeVisible();
  expect((await slider.boundingBox())!.width).toBe(box.width); // the chip sits on the strip, which does not move
  const t0 = await slider.getAttribute('aria-valuenow');
  await slider.press('ArrowRight');
  await expect(slider).not.toHaveAttribute('aria-valuenow', t0 ?? '');
  await edge.click();
  await expect(edge).toHaveCount(0);
  await expect(frame.getByAltText('Selected frame')).toHaveCount(0);

  // cancelled while it is paused: a resumed mock run can finish before the menu opens
  await expect(page.getByRole('button', { name: 'Resume' })).toBeVisible();
  await cancelLiveRun(page);
  await expect(page.getByRole('status').filter({ hasText: 'Stopped' })).toBeVisible({ timeout: 10_000 });
});
