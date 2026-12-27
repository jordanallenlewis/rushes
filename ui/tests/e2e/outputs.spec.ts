import { expect, test } from '@playwright/test';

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
    generated: { answer: 'yes', asked: 'auto', video: ['clip'], thumbnail: true, text, pictures: [{ file: 'boat.mp4', kind: 'clip', service: 'local:studio', request: 'A boat', seed: 0 }] },
  } }));
  await page.goto('#/take/sample-take/talking-head/outputs');
  await page.getByRole('navigation', { name: 'Outputs' }).getByRole('button', { name: /^Title, description, tags/ }).click();
  await expect(page.getByTestId('generated-media')).toContainText('Generated media');
  await expect(page.getByText(text)).toBeVisible();
  await expect(page.getByTestId('generated-media')).toContainText('A boat');
  await expect(page.getByTestId('generated-media')).toContainText('boat.mp4 · local:studio · Seed 0');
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

test('outputs: continue in another editor checks first, reports progress and saves the zip', async ({ page }) => {
  let complete!: () => void;
  const ready = new Promise<void>((resolve) => { complete = resolve; });
  await page.route(/\/api\/takes\/sample-take\/export\?/, async (route) => {
    const query = new URL(route.request().url()).searchParams;
    const send = (data: object) => route.fulfill({ json: { ok: true, data } });
    const plan = {
      steps: ['Unzip the project and keep the media folder beside the timeline.', 'Import timeline.xml into Resolve.'],
      limits: ['Editable captions come in a separate subtitle file.'], missing: ['intro.mov'], withheld: [],
    };
    if (query.has('progress')) return send({ done: 1, total: 3 });
    if (route.request().method() === 'GET') return send(query.get('format') === 'resolve' ? plan : { ...plan, steps: ['Open Premiere Pro.'] });
    expect(route.request().postDataJSON()).toEqual({ format: 'resolve' });
    await ready;
    return send({ ...plan, file: 'out/timeline-resolve.zip', size: 2048 });
  });
  await page.route(/\/file\/timeline-resolve\.zip/, (route) => route.fulfill({ contentType: 'application/zip', body: 'project' }));
  await page.goto('#/take/sample-take/talking-head/outputs');
  await page.getByRole('button', { name: 'Export…' }).click();
  await page.getByRole('menuitem', { name: 'Continue in another editor' }).press('Enter');
  const editor = page.getByRole('combobox', { name: 'Editor' });
  await expect(editor).toBeFocused();
  await expect(editor.locator('option')).toHaveText(['Premiere Pro', 'DaVinci Resolve', 'Final Cut Pro', 'Kdenlive']);
  await editor.selectOption('resolve');
  await expect(page.getByText(/intro\.mov/)).toBeVisible();
  await expect(page.getByText('Import timeline.xml into Resolve.')).toBeVisible();
  await page.getByRole('button', { name: 'Save project' }).click();
  await expect(page.getByRole('progressbar', { name: 'Files packed' })).toHaveAttribute('value', '1');
  const download = page.waitForEvent('download');
  complete();
  expect((await download).suggestedFilename()).toBe('timeline-resolve.zip');
  await expect(page.getByText(/2 KB/)).toBeVisible();
});

test('outputs: the editor export explains how to keep hidden material out', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.route(/\/api\/takes\/sample-take\/export\?/, (route) => route.fulfill({ status: 400, json: {
    ok: false, error: { kind: 'usage', message: 'The recordings would reveal hidden parts.', fix: 'Save the finished video instead.' },
  } }));
  await page.goto('#/take/sample-take/talking-head/outputs');
  await page.getByText('Continue in another editor').click();
  await expect(page.getByRole('alert')).toContainText('hidden parts. Save the finished video instead.');
  await expect(page.getByRole('button', { name: 'Save project' })).toBeDisabled();
});
