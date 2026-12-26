// The studio says what is true: a run that waits, a check that failed, an error inside Rushes, a long name on a phone.
import { expect, test, type Page } from '@playwright/test';
import { lay, LONG, overlap } from './world';

const RUN = '#/take/sample-take/talking-head/run';
/** Text only, twice as large, as calm.spec.ts does it. */
const twice = (page: Page) => page.evaluate(() => {
  const all = [...document.querySelectorAll<HTMLElement>('body, body *')].filter((e) => !(e instanceof SVGElement));
  const was = all.map((e) => [parseFloat(getComputedStyle(e).fontSize), parseFloat(getComputedStyle(e).lineHeight)]);
  all.forEach((e, i) => { e.style.setProperty('font-size', `${was[i][0] * 2}px`, 'important'); if (was[i][1]) e.style.setProperty('line-height', `${was[i][1] * 2}px`, 'important'); });
});
const wide = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

for (const width of [320, 393, 600]) {
  // #1018
  test(`a name of 60 letters takes two lines at most at ${width} px and nothing lies over it`, async ({ page }) => {
    await page.setViewportSize({ width, height: 852 });
    await lay(page, { end: 'checks', name: LONG });
    await page.goto(RUN);
    const name = page.getByTestId('project-name');
    await expect(name).toHaveText(LONG); // whole, for a screen reader
    await expect(page.locator('.status-pill')).toBeVisible();
    await page.evaluate(() => document.fonts.ready);
    const lines = () => name.evaluate((el) => el.getBoundingClientRect().height / parseFloat(getComputedStyle(el).lineHeight));
    expect(await lines()).toBeLessThanOrEqual(2.05);
    expect(await name.evaluate((el) => el.getBoundingClientRect().width)).toBeGreaterThan(80); // room for a word and more
    const over = async () => {
      const box = (await name.boundingBox())!;
      for (const el of await page.locator('.toolbar :is(button, .status-pill):visible').all()) {
        const b = (await el.boundingBox())!;
        expect(overlap(box, b), `${await el.innerText()} ${await el.getAttribute("aria-label")} ${JSON.stringify([box, b])}`).toBe(false);
        expect(b.x + b.width).toBeLessThanOrEqual(width);
      }
    };
    await over();
    expect(await wide(page)).toBeLessThanOrEqual(0);
    // it says that there is more
    expect(await name.evaluate((el) => el.scrollHeight > el.clientHeight + 1 ? getComputedStyle(el).webkitLineClamp : '2')).toBe('2');
    // the project's details have the whole name
    await page.getByRole('button', { name: /^More: cancel run/ }).click();
    await expect(page.getByRole('menu').getByText(LONG)).toBeVisible();
    await page.keyboard.press('Escape');
    // text at 200 %: the buttons go under the name
    await twice(page);
    await over();
    expect(await lines()).toBeLessThanOrEqual(2.05);
    expect(await wide(page)).toBeLessThanOrEqual(0);
    if (width < 600) expect((await page.locator('.toolbar .trail').boundingBox())!.y).toBeGreaterThanOrEqual((await name.boundingBox())!.y + (await name.boundingBox())!.height - 1);
  });
}

test.describe('touch', () => {
  test.use({ viewport: { width: 393, height: 852 }, hasTouch: true, isMobile: true });
  for (const end of ['board', 'checks', 'internal'] as const) {
    test(`the buttons keep their place beside a long name and its state: ${end}`, async ({ page }) => {
      await lay(page, { end, name: LONG, board: true });
      await page.goto(RUN);
      await expect(page.locator('.status-pill')).toBeVisible();
      const [name, buttons] = await Promise.all(['[data-testid=project-name]', '.toolbar .trail'].map(async (s) => (await page.locator(s).boundingBox())!));
      expect(buttons.y).toBeLessThan(name.y + name.height);
      expect(buttons.x).toBeGreaterThanOrEqual(name.x + name.width - 1);
    });
  }
  test('text at 200 % leaves no button and no page', async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 852 });
    for (const end of ['checks', 'board'] as const) {
      await page.goto('about:blank');
      await lay(page, { end, name: 'Go', board: true });
      await page.goto(RUN);
      const button = page.locator('.status-strip .btn.primary');
      await button.waitFor();
      await twice(page);
      expect(await wide(page), end).toBeLessThanOrEqual(0);
      const spills = await button.evaluate((el) => { const range = document.createRange(); range.selectNodeContents(el); const w = range.getBoundingClientRect(); const r = el.getBoundingClientRect(); return Math.max(r.top - w.top, w.bottom - r.bottom, w.right - r.right); });
      expect(spills, end).toBeLessThanOrEqual(1);
      await page.unrouteAll();
    }
  });
});

test('a short name on a phone stays on one line beside the buttons', async ({ page }) => {
  await page.setViewportSize({ width: 393, height: 852 });
  await lay(page, { end: 'board', board: true, name: 'Harbour' });
  await page.goto(RUN);
  await expect(page.getByTestId('project-name')).toHaveText('Harbour');
  const [name, buttons, bar] = await Promise.all(['[data-testid=project-name]', '.toolbar .trail', '.toolbar'].map(async (s) => (await page.locator(s).boundingBox())!));
  expect(buttons.y).toBeLessThan(name.y + name.height);
  expect(bar.height).toBeLessThanOrEqual(56);
});

for (const [width, height] of [[1440, 900], [393, 852], [320, 568]] as const) {
  const phone = width < 600;
  test.describe(`${width} x ${height}`, () => {
    test.use({ viewport: { width, height } });

    // #988
    test('a failed final check is said once, in the same words everywhere', async ({ page }) => {
      await lay(page, { end: 'checks' });
      await page.goto(RUN);
      const said = 'The video is made, but 6 checks failed';
      await expect(page.locator('.status-strip h1')).toHaveText(said);
      if (phone) await expect(page.locator('.status-pill')).toHaveText('6 checks failed');
      else {
        await expect(page.locator('.statusbar .state')).toHaveText(said);
        await expect(page.getByRole('region', { name: 'Final check' }).locator('.summary')).toHaveText(said);
      }
      expect(await page.locator('body').innerText()).not.toMatch(/video is ready|need a look/i);
      await page.goto('#/');
      const card = page.locator('article[data-take="sample-take"]');
      await expect(card.getByTestId('project-status')).toHaveText('6 checks failed');
      await card.getByRole('button', { name: 'See the checks', exact: true }).click();
      await expect(page).toHaveURL(/\/run$/);
    });

    // #979
    for (const [end, button] of [['board', 'Open the storyboard'], ['board-none', 'Make the storyboard']] as const) {
      test(`a run that waits for its storyboard says so: ${button}`, async ({ page }) => {
        await lay(page, { end, board: true });
        const made: string[] = [];
        page.on('request', (r) => { if (r.url().endsWith('/storyboard/make')) made.push(r.method()); });
        await page.goto('#/');
        await expect(page.locator('article[data-take="sample-take"]').getByTestId('project-status')).toHaveText('Waiting for your storyboard');
        await page.goto(RUN);
        await expect(page.locator('.status-strip h1')).toHaveText('Waiting for your storyboard');
        await expect(page.locator('.status-strip')).toContainText(end === 'board' ? 'waiting for your approval' : 'There is no storyboard yet');
        if (phone) await expect(page.getByRole('tab', { name: 'Storyboard, waiting for you' })).toBeVisible();
        else await expect(page.locator('.statusbar .state')).toHaveText('Waiting for your storyboard');
        expect(await page.locator('body').innerText()).not.toMatch(/\bfailed\b|stopped/i);
        await page.locator('.status-strip').getByRole('button', { name: button }).click();
        await expect(page).toHaveURL(/\/storyboard$/);
        expect(made).toEqual(end === 'board' ? [] : ['POST']);
      });
    }

    for (const end of ['failed-then-held', 'held-then-failed'] as const) {
      test(`a step that failed is what both pages tell, not the sign-off that waits: ${end}`, async ({ page }) => {
        await lay(page, { end });
        await page.goto('#/');
        const card = page.locator('article[data-take="sample-take"]');
        await expect(card.getByTestId('project-status')).toHaveText('Failed');
        await expect(card.getByRole('button', { name: 'Resume', exact: true })).toBeVisible();
        await page.goto(RUN);
        await expect(page.locator('.status-strip h1')).toHaveText('Rushes could not create the thumbnails');
        if (phone) await expect(page.locator('.status-pill')).toHaveText('Failed');
        await expect(page.locator('.status-strip').getByRole('button', { name: 'Try again', exact: true })).toBeInViewport();
        expect(await page.locator('body').innerText()).not.toMatch(/waiting for your sign-off|waits for your sign-off|review\.signoff|stage keys/i);
      });
    }

    test('a change of the storyboard that was taken back leaves the finished video done', async ({ page }) => {
      await lay(page, { end: 'undone', board: true });
      await page.goto('#/');
      const card = page.locator('article[data-take="sample-take"]');
      await expect(card.getByTestId('project-status')).toHaveText('Done');
      await expect(card.getByRole('button', { name: 'Open', exact: true })).toBeVisible();
      await page.goto(RUN);
      await expect(page.locator('.status-strip h1')).toHaveText(/^The video is made/);
      await expect(page.locator('.phases [aria-current="step"]')).toHaveCount(0);
      await expect(page.locator('.status-strip').getByRole('button', { name: 'Review', exact: true })).toBeVisible();
      expect(await page.locator('body').innerText()).not.toMatch(/waiting for your storyboard|\bfailed\b|stopped/i);
    });

    test('a project whose parts are all signed can make its video: it is not broken and not done', async ({ page }) => {
      await lay(page, { end: 'signed' });
      await page.goto('#/');
      const card = page.locator('article[data-take="sample-take"]');
      await expect(card.getByTestId('project-status')).toHaveText('All signed');
      await expect(card.getByRole('button', { name: 'Make the video', exact: true })).toBeVisible();
      await page.goto(RUN);
      await expect(page.locator('.status-strip h1')).toHaveText('All signed');
      await expect(page.locator('.status-strip')).toContainText('The video can be made now.');
      if (!phone) await expect(page.locator('.statusbar .state')).toHaveText('All signed');
      expect(await page.locator('body').innerText()).not.toMatch(/\bfailed\b|stopped|went wrong|could not/i);
      const start = page.waitForRequest((r) => r.method() === 'POST' && r.url().endsWith('/run'));
      await page.locator('.status-strip').getByRole('button', { name: 'Make the video' }).click();
      expect((await start).postDataJSON()).not.toHaveProperty('from');
    });

    // a run that somebody started in a terminal: its video is being made, so nothing offers to make it
    test('a run from a terminal is shown as running, and only what works on it is offered', async ({ page }) => {
      await lay(page, { end: 'terminal' });
      await page.addInitScript(() => { const w = window as unknown as { __said: string[] }; w.__said = []; new MutationObserver(() => { const h = document.querySelector('.status-strip h1')?.textContent?.trim(); if (h && w.__said.at(-1) !== h) w.__said.push(h); }).observe(document, { childList: true, subtree: true, characterData: true }); });
      await page.goto('#/');
      const card = page.locator('article[data-take="sample-take"]');
      await expect(card.getByTestId('project-status')).toHaveText(/^Running/);
      await expect(card.getByRole('button', { name: 'Make the video' })).toHaveCount(0);
      await card.getByRole('button', { name: 'Watch progress', exact: true }).click();
      const strip = page.locator('.status-strip');
      await expect(strip.locator('h1')).toHaveText('Planning the picture');
      await expect(strip.getByRole('button', { name: /^(Pause|Stop|Cancel|Resume|Start|Make the video)$/ })).toHaveCount(0); // it is stopped where it was started
      expect(await page.evaluate(() => (window as unknown as { __said: string[] }).__said)).not.toContain('Not started');
      if (phone) await expect(page.locator('.status-pill')).toHaveText('Running');
      else await expect(page.locator('.statusbar .state')).toHaveText('Running');
    });

    // #372
    test('an error inside Rushes is one line and a way on; what the program said is one press away', async ({ page, context }) => {
      await context.grantPermissions(['clipboard-read', 'clipboard-write']);
      await lay(page, { end: 'internal' });
      await page.goto(RUN);
      const strip = page.locator('.status-strip');
      await expect(strip.getByRole('alert')).toHaveText('Rushes could not create the thumbnails');
      await expect(strip.getByRole('button', { name: 'Try again' })).toBeInViewport({ ratio: 1 });
      await expect(strip.locator('.why')).toContainText('Try this step again. If it stops again, copy the report and open an issue.');
      await expect(strip.locator('.why')).toBeInViewport({ ratio: 1 });
      expect(await page.locator('body').innerText()).not.toMatch(/Traceback|site-packages|KeyError/);
      await strip.getByRole('button', { name: 'Details' }).click();
      await expect(strip.getByRole('button', { name: 'Try again' })).toBeInViewport({ ratio: 1 });
      await expect(strip.getByRole('link', { name: 'Open an issue' })).toHaveAttribute('href', /^https:\/\/github\.com\/.+\/issues\/new\/choose$/);
      const technical = strip.locator('.technical');
      await expect(technical).not.toHaveAttribute('open', '');
      await strip.getByRole('button', { name: 'Copy report' }).click();
      const copied = await page.evaluate(() => navigator.clipboard.readText());
      expect(copied).toContain('Stage: thumbnails\nKind: internal\nError: KeyError\nFile "rushes/pipeline.py", line 1175, in run_stage');
      expect(copied).not.toMatch(/anna|lake/i);
      await technical.locator('summary').click();
      const text = technical.locator('pre');
      await expect(text).toContainText('File "rushes/stages/thumbnails.py", line 2411, in run');
      await expect(text).not.toContainText('site-packages');
      expect(await text.evaluate((el) => getComputedStyle(el).fontFamily)).toMatch(/mono/i);
      expect(await text.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(0);
      expect(await wide(page)).toBeLessThanOrEqual(0);
      const again = page.waitForRequest((r) => r.method() === 'POST' && r.url().includes('/run'));
      await strip.getByRole('button', { name: 'Try again' }).click();
      expect((await again).postDataJSON()).toMatchObject({ from: 'thumbnails' });
    });
  });
}

// #979, #372: the same is true where only a draft was asked for
for (const [what, error, says] of [
  ['waits for the storyboard', { kind: 'needs_answer', message: 'There is no storyboard yet.', stage: 'plan', file: null, fix: 'x' }, /The project waits for its storyboard/],
  ['met an error in Rushes', { kind: 'internal', message: 'KeyError: x\nTraceback (most recent call last):\n  File "/opt/site-packages/a.py", line 1, in f', stage: 'cut', file: null, fix: 'read the traceback' }, /Something in Rushes went wrong/],
] as const) {
  test(`a look preview that ${what} says so in plain words`, async ({ page }) => {
    const run = { run_id: 'd1', state: 'running', take: 'sample-take', profile: 'talking-head', argv: ['run', '--tier', 'draft'], started: 1, ended: null, events_run: null };
    const say = (data: unknown) => ({ json: { rushes_json: 1, command: 'x', ok: true, data, error: null, warnings: [] } });
    await page.route('**/api/takes/sample-take/run', (r) => r.fulfill({ status: 202, ...say(run) }));
    await page.route('**/api/runs/d1', (r) => r.fulfill(say({ ...run, state: error.kind === 'internal' ? 'failed' : 'waiting', ended: 2, exit_code: 6, stderr_tail: 'some log line', envelope: { rushes_json: 1, command: 'run', ok: false, data: {}, error, warnings: [] } })));
    await page.goto('#/take/sample-take/talking-head/review');
    await page.getByRole('button', { name: /^Look/ }).first().click();
    await page.getByRole('button', { name: /Preview/ }).first().click();
    const notice = page.locator('.notice').filter({ hasText: 'No draft was made.' });
    await expect(notice).toContainText(says, { timeout: 10_000 });
    await expect(notice).not.toContainText(/Traceback|log line|waiting:/);
    if (error.kind === 'needs_answer') { await notice.getByRole('button', { name: 'Open the storyboard' }).click(); await expect(page).toHaveURL(/\/storyboard$/); }
  });
}
