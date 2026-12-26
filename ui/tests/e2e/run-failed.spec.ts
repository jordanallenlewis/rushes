import { expect, test } from '@playwright/test';
import { phoneBarDistinct, runLine } from './util';

test('both final checks and the video come before details on a phone', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('#/take/sample-take/talking-head/run');
  await page.getByRole('button', { name: 'More: cancel run, output folder, shortcuts' }).click();
  await page.getByRole('menuitem', { name: /Run again|Run from the start/ }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Run again' }).click();
  await expect(page.locator('.status-strip').getByRole('alert')).toHaveCount(0); // the run before this one failed too
  const strip = page.locator('.status-strip');
  await strip.getByRole('button', { name: 'Details' }).click({ timeout: 30_000 });
  await expect(strip.getByText(/blur around the person/)).toBeInViewport({ timeout: 30_000 });
  await expect(strip.getByText(/window.*0:23/)).toBeInViewport();
  await expect(strip.locator('.technical')).not.toHaveAttribute('open', '');
  await expect(strip.getByRole('button', { name: 'Try again' })).toHaveCount(0);
  const watch = strip.locator('.actions button').first();
  await expect(watch).toHaveText('Watch the video');
  expect(await strip.evaluate(el => el.scrollWidth <= el.clientWidth && document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  expect(await phoneBarDistinct(page)).toBe(''); // the strip keeps the fixes
  await watch.click();
  await expect(page).toHaveURL(/\/outputs$/);
  expect(await phoneBarDistinct(page)).toBe('');
  await expect(runLine(page)).toContainText('2 checks failed'); // the line above has the way back to them
  await expect(runLine(page).getByRole('button', { name: 'See why' })).toBeVisible();
});

test('a failed check explains the problem and sends the named repair', async ({ page }) => {
  await page.goto('#/take/sample-take/talking-head/run');
  await page.getByRole('button', { name: 'More: cancel run, output folder, shortcuts' }).click();
  await page.getByRole('menuitem', { name: /Run again|Run from the start/ }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Run again' }).click();
  await expect(page.locator('.status-strip').getByRole('alert')).toHaveCount(0); // the run before this one failed too
  // #684: two checks failed, and the card says so
  await expect(runLine(page).getByRole('status').filter({ hasText: /^2 checks failed|but 2 checks failed$/ })).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole('alert')).toContainText('2 checks failed');
  await page.locator('.status-strip').getByRole('button', { name: 'Details' }).click();
  const groups = page.getByRole('list', { name: 'Failed checks by fix' }).getByRole('listitem');
  await expect(groups).toHaveCount(2);
  await expect(groups.nth(1).getByRole('button', { name: 'Review' })).toBeVisible();
  await expect(page.locator('.status-strip')).not.toContainText('Nothing was published');
  await expect(page.locator('.status-strip').getByRole('button', { name: 'Re-run with softer blur' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Turn blur off and re-run' })).toBeVisible();
  // The body adds only what is new; the headline is not said twice.
  const headline = (await page.getByRole('alert').innerText()).trim();
  const reasons = await page.locator('.status-strip .why').allInnerTexts();
  expect(reasons.join(' ')).not.toContain(headline.slice(0, 30));
  // One call to action: no stopped-run card, a question is one message at the bottom (not a drawer), no Live badge,
  // jargon only in details.
  await expect(page.getByTestId('agent-now')).toHaveCount(0);
  await expect(page.getByRole('button', { name: /^Questions for you/ })).toHaveCount(0);
  await expect(page.getByTestId('agent-question').first()).toBeVisible();
  await expect(page.locator('figcaption.cap')).toHaveCount(0); // the rendered frame has its captions burned in
  await expect(page.getByText(/^Live ·/)).toHaveCount(0);
  const cards = await page.getByRole('complementary', { name: 'Agent' }).evaluate((el) => { const c = el.cloneNode(true) as HTMLElement; c.querySelectorAll('.raw, .facts').forEach((n) => n.remove()); return c.textContent ?? ''; });
  expect(cards).not.toMatch(/scale0|move:|removed:|not: scale/);
  await page.getByRole('button', { name: 'More: cancel run, output folder, shortcuts' }).click();
  await expect(page.locator('summary', { hasText: 'How often to ask' })).toBeVisible();
  await expect(page.getByRole('radiogroup')).toHaveCount(0);
  await page.keyboard.press('Escape');
  await page.getByText('Technical details').click();
  await expect(page.locator('.technical')).toContainText('bokeh_band_range');
  const final = page.getByRole('region', { name: 'Final check' });
  await expect(final.locator('li').first()).toContainText('failed');
  expect(await page.locator('.btn.primary:visible').count()).toBe(1);
  const request = page.waitForRequest((r) => r.method() === 'POST' && /\/api\/takes\/sample-take\/run/.test(r.url()));
  await page.locator('.status-strip').getByRole('button', { name: 'Re-run with softer blur' }).click();
  expect((await request).postDataJSON()).toEqual({ profile: 'talking-head', from: 'bokeh', set: ['bokeh.strength=0.3'] });
});

for (const width of [390, 1440]) {
  test(`a stopped cut gives a short explanation and one keyboard-accessible report at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    const message = "EDL rejected by the validator:\n  sentence 17 is only partly kept (word 'effectively.' at 181.32s)\n  boundary 181.78s falls inside kept word 'effectively.'";
    const fix = 'check edits.json keep/cut for that sentence, or raise cut.pre_roll';
    const title = 'Rushes could not finish the cut';
    const detail = "A cut at 3:01 would land inside the word 'effectively.'";
    // the test before this one can leave a run going on the shared server
    await page.route('**/api/runs', (r) => r.fulfill({ json: { rushes_json: 1, command: 'serve runs', ok: true, data: [], error: null, warnings: [] } }));
    await page.routeWebSocket(/\/api\/events\//, (socket) => {
      const events = [
        { type: 'run_start', stage: null, stages: ['ingest', 'cut', 'scan', 'render'], take: 'sample-take', profile: 'talking-head', outdir: '.' },
        { type: 'start', stage: 'ingest', index: 0, of: 4 },
        { type: 'done', stage: 'ingest', cache: 'hit', secs: 1 },
        { type: 'start', stage: 'cut', index: 1, of: 4 },
        { type: 'error', stage: 'cut', kind: 'stage_failed', title, detail, reportable: true, message, fix, secs: 1 },
        { type: 'run_end', stage: null, failed: 'cut', ok: false, secs: 2 },
      ];
      events.forEach((event, seq) => socket.send(JSON.stringify({ schema: 'rushes.event/1', run: 'cut-test', seq, t: 1000 + seq, ...event })));
    });
    await page.goto('#/take/sample-take/talking-head/run');
    const strip = page.locator('.status-strip');
    const headline = strip.getByRole('alert');
    await expect(headline).toHaveText(title);
    await page.evaluate(() => document.fonts.ready);
    expect((await headline.innerText()).length).toBeLessThanOrEqual(70);
    expect(await headline.evaluate(el => el.getBoundingClientRect().height / parseFloat(getComputedStyle(el).lineHeight))).toBeLessThanOrEqual(3.05);
    await expect(strip).toContainText(detail);
    await strip.getByRole('button', { name: 'Details' }).click();
    await expect(strip).toContainText('Your recording is untouched. Finished steps are kept.');
    expect(await page.locator('body').innerText()).not.toMatch(/EDL rejected|time unknown|Nothing was published|cut\.pre_roll/);
    const retry = strip.getByRole('button', { name: 'Try again' });
    await expect(retry).toBeEnabled();
    await strip.getByRole('button', { name: 'Details' }).focus();
    await page.keyboard.press('Tab');
    await expect(retry).toBeFocused();
    await page.keyboard.press('Tab');
    await expect(strip.getByRole('button', { name: 'Copy report' })).toBeFocused();
    await page.keyboard.press('Tab');
    await expect(strip.getByRole('link', { name: 'Open an issue' })).toBeFocused();
    await page.keyboard.press('Tab');
    await expect(strip.locator('summary')).toBeFocused();
    await page.keyboard.press('Enter');
    const report = strip.locator('.technical pre');
    await expect(report).toBeVisible();
    for (const text of [message, fix, 'Stage: cut']) {
      expect(await report.textContent()).toContain(text);
      expect((await page.locator('body').textContent())!.split(text)).toHaveLength(2);
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  });
}
