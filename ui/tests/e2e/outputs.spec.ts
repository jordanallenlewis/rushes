import { expect, test } from '@playwright/test';
import { readFileSync } from 'node:fs';

test('outputs: a thumbnail that needs a look says so on its picture, and why beside it', async ({ page }) => {
  await page.route(/\/file\/thumbnails\.json/, (route) => route.fulfill({ json: { items: [
    { file: '/srv/takes/sample-take/_rushes/talking-head/out/thumbnail_1.jpg', pass: true, needs_a_look: false },
    { file: '/srv/takes/sample-take/_rushes/talking-head/out/thumbnail_2.jpg', pass: true, needs_a_look: true, needs_a_look_reasons: ['No real frame: a drawn background was used'] },
    { file: '/srv/takes/sample-take/_rushes/talking-head/out/thumbnail_3.jpg', pass: true, needs_a_look: false },
  ] } }));
  await page.goto('#/take/sample-take/talking-head/outputs');
  await page.getByRole('navigation', { name: 'Outputs' }).getByRole('button', { name: /^Thumbnails/ }).click();
  const second = page.getByRole('button', { name: 'Thumbnail 2, needs a look' });
  await expect(second.getByText('Needs a look')).toBeVisible();
  await expect(page.locator('.grid3').getByText('Needs a look')).toHaveCount(1);
  await second.click();
  await expect(page.getByText('No real frame: a drawn background was used')).toBeVisible();
});

test('outputs: the words for the upload say what is generated in the video', async ({ page }) => {
  const text = 'Marked as containing generated media: it has a generated clip and a generated picture in the thumbnail.';
  await page.route(/\/file\/meta\.json/, (route) => route.fulfill({ json: {
    snippet: { title: 'Welcome to the sample take', description: 'A short sample.', tags: ['talking head'] },
    generated: { answer: 'yes', asked: 'auto', video: ['clip'], thumbnail: true, text },
  } }));
  await page.goto('#/take/sample-take/talking-head/outputs');
  await page.getByRole('navigation', { name: 'Outputs' }).getByRole('button', { name: /^Title, description, tags/ }).click();
  await expect(page.getByTestId('generated-media')).toContainText('Generated media');
  await expect(page.getByText(text)).toBeVisible();
});

// #29: everything the run made, in one place (mock with the outputs listing and file endpoint: GUI2 asks A1, A4).
test('outputs: a list of what the run made; the selected one is shown, exported and its link copied', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  await page.goto('#/take/sample-take/talking-head/outputs');
  await expect(page.getByRole('tab', { name: /Outputs/ })).toHaveAttribute('aria-selected', 'true');
  const list = page.getByRole('navigation', { name: 'Outputs' });
  const row = (name: RegExp) => list.getByRole('button', { name });
  const pane = page.locator('section.pane');
  await expect(row(/^Master/)).toHaveAttribute('aria-current', 'true');
  await expect(pane.locator('video')).toHaveAttribute('src', /\/media\/sample-take\/talking-head\/master/);
  await expect(pane.locator('video[controls]')).toHaveCount(0); // the studio's own transport, not the browser's
  await expect(pane.getByTestId('timecode')).toBeVisible();
  await row(/^Short 1/).click();
  await expect(pane.locator('video')).toHaveAttribute('src', /preview\/out\/short_1\.mp4/);

  await row(/^Thumbnails/).click();
  await expect(pane.locator('.grid3 img')).toHaveCount(3);
  await expect(pane).toContainText('Fails contrast');
  await expect(pane).toContainText('Passes checks');
  await expect(pane.getByText('Best', { exact: true })).toHaveCount(1);

  await row(/^Title, description, tags/).click();
  await expect(pane.getByText('Welcome to the sample take')).toBeVisible();
  await expect(pane).toContainText('talking head');
  await pane.getByRole('button', { name: 'Copy the title' }).click();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe('Welcome to the sample take');

  await row(/^Captions/).click();
  await expect(pane).toContainText('Welcome to this short sample');
  await pane.getByRole('button', { name: 'Export…' }).click();
  const menu = page.getByRole('menu', { name: 'Quick export' });
  await expect(menu.getByRole('menuitem')).toHaveCount(2);
  const [saved] = await Promise.all([page.waitForEvent('download'), menu.getByRole('menuitem', { name: /Save captions\.srt/ }).click()]);
  expect(saved.suggestedFilename()).toBe('captions.srt');
  expect(saved.url()).toContain('/file/captions.srt');
  // the other format: the link is about the file that is chosen, without the session token
  await pane.getByRole('radio', { name: 'captions.vtt' }).click();
  await pane.getByRole('button', { name: 'More for captions.vtt' }).click();
  await page.getByRole('menuitem', { name: 'Copy link' }).click();
  const link = await page.evaluate(() => navigator.clipboard.readText());
  expect(link).toContain('/file/captions.vtt');
  expect(link).not.toMatch(/[?&]t=/);

  await expect(list.locator('details.checks summary')).toHaveText(/\d+ of \d+ checks passed/);
  await expect(row(/timeline\.edl/)).toBeVisible();
  await page.keyboard.press('1');
  await expect(page.getByRole('tab', { name: /Run/ })).toHaveAttribute('aria-selected', 'true');
  await page.keyboard.press('3');
  await expect(page.getByRole('tab', { name: /Outputs/ })).toHaveAttribute('aria-selected', 'true');
});

test('run switcher: every run of the take with its profile, status and time, newest first (#16)', async ({ page }) => {
  // The fixture runs are dated 2026-12-08/09; past 7 days the label turns into a date. Pin the clock so it reads "ago".
  await page.clock.install({ time: new Date('2026-12-10T12:00:00Z') });
  await page.goto('#/take/sample-take/talking-head/run');
  await page.getByRole('button', { name: /^Run: Talking head/i }).click();
  const list = page.getByRole('listbox', { name: 'Runs of this project' });
  const opts = list.getByRole('option');
  await expect(opts).toHaveCount(2);
  await expect(opts.nth(0)).toContainText('Talking head');
  await expect(opts.nth(0)).toHaveAttribute('aria-selected', 'true');
  await expect(opts.nth(1)).toContainText('Screen tutorial');
  await expect(opts.nth(1)).toContainText(/Stopped · .*ago/);
  await page.keyboard.press('Escape');
  await expect(list).toBeHidden();
});

test('remake the selected thumbnail without changing its neighbours', async ({ page }) => {
  const jpeg = (n: number) => readFileSync(`mock/fixtures/root/sample-take/_rushes/talking-head/mock/live/render/${n}.jpg`, 'base64');
  await page.route(/\/file\/thumbnails\.json/, (route) => route.fulfill({ json: {
    items: [1, 2, 3].map(slot => ({ slot, idea: 'What changed?', design: 'number', take_t: slot, text: 'COST 20 DOLLARS' })),
    ideas: [{ question: 'Six weeks?', layout: 'number', words: 'SIX WEEKS', at: 5 }],
    frames: [2, 8.5],
  } }));
  await page.route(/\/thumbnail\/preview\?/, route => {
    const { slot, change } = route.request().postDataJSON();
    const n = slot === 2 && change.text === '6 WEEKS' ? change.frame === 8.5 ? 3 : 2 : 1;
    return route.fulfill({ json: { ok: true, data: { jpeg: jpeg(n) } } });
  });
  let writes = 0;
  page.on('request', request => { if (/\/(thumbnail|rerun)\?/.test(request.url())) writes++; });
  await page.route(/\/thumbnail\?/, route => route.fulfill({ json: { ok: true, data: { written: true } } }));
  await page.route(/\/rerun/, route => route.fulfill({ json: { ok: true, data: {} } }));
  await page.goto('#/take/sample-take/talking-head/outputs');
  await page.getByRole('navigation', { name: 'Outputs' }).getByRole('button', { name: /^Thumbnails/ }).click();
  await page.getByRole('button', { name: 'Thumbnail 2', exact: true }).click();
  const wordsOnly = page.waitForRequest(/\/thumbnail\/preview\?/);
  await page.getByLabel('Words', { exact: true }).fill('BUDGET TRIP');
  expect((await wordsOnly).postDataJSON()).toEqual({ slot: 2, change: { text: 'BUDGET TRIP' } });
  await page.getByRole('combobox', { name: 'Idea' }).selectOption('Six weeks?');
  await expect(page.getByLabel('Words', { exact: true })).toHaveValue('SIX WEEKS');
  await page.getByLabel('Words', { exact: true }).fill('6 WEEKS');
  const preview = page.getByRole('img', { name: 'Thumbnail 2 preview' });
  await expect(preview).toHaveAttribute('src', `data:image/jpeg;base64,${jpeg(2)}`);
  await page.getByRole('combobox', { name: 'Layout' }).selectOption('detail');
  await page.getByLabel('Frame in recording (s)').fill('7.75');
  const pick = page.getByRole('button', { name: 'Use frame at 8.5 seconds' });
  await expect(pick).toHaveAttribute('aria-pressed', 'false');
  await pick.press('Enter');
  await expect(pick).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByLabel('Frame in recording (s)')).toHaveValue('8.5');
  await expect(preview).toHaveAttribute('src', `data:image/jpeg;base64,${jpeg(3)}`);
  expect(writes).toBe(0);
  await page.setViewportSize({ width: 390, height: 844 });
  const form = page.locator('form').filter({ hasText: 'Edit thumbnail 2' });
  await expect(form).toBeVisible();
  expect(await form.evaluate(e => e.scrollWidth <= e.clientWidth + 1)).toBe(true);
  const saved = page.waitForRequest(/\/thumbnail\?/);
  const rerun = page.waitForRequest(/\/rerun/);
  await page.getByRole('button', { name: 'Remake thumbnail 2' }).click();
  expect((await saved).postDataJSON()).toEqual({ slot: 2, change: { idea: 'Six weeks?', text: '6 WEEKS', layout: 'detail', frame: 8.5 } });
  expect((await rerun).postDataJSON().stage).toBe('thumbnails');
});
