import { expect, test } from '@playwright/test';

test('outputs: reveal a rejected picture only on request and remake just the thumbnails', async ({ page }) => {
  await page.route(/\/file\/thumbnails\.json/, (route) => route.fulfill({ json: { items: [
    { file: '/srv/takes/sample-take/_rushes/talking-head/out/thumbnail_1.jpg', pass: true, needs_a_look: false },
    { file: '/srv/takes/sample-take/_rushes/talking-head/out/thumbnail_2.jpg', pass: true, needs_a_look: true, needs_a_look_reasons: ['No real frame: a drawn background was used'] },
    { file: '/srv/takes/sample-take/_rushes/talking-head/out/thumbnail_3.jpg', pass: true, needs_a_look: false },
  ] } }));
  await page.goto('#/take/sample-take/talking-head/outputs');
  await page.getByRole('navigation', { name: 'Outputs' }).getByRole('button', { name: /^Thumbnails/ }).click();
  const second = page.getByRole('button', { name: 'View thumbnail 2, Needs a look' });
  await expect(page.locator('img[src*="thumbnail_2.jpg"]')).toHaveCount(0);
  await expect(page.locator('.grid3 img')).toHaveCount(2);
  await expect(page.locator('.grid3').getByText('Needs a look')).toHaveCount(1);
  await page.keyboard.press('Space');
  await page.keyboard.press('ArrowLeft');
  await expect(page.locator('.peek img')).toHaveAttribute('src', /thumbnail_3.jpg/);
  await page.keyboard.press('Escape');
  await second.click();
  await expect(page.locator('.peek img')).toHaveAttribute('src', /thumbnail_2.jpg/);
  await page.keyboard.press('Escape');
  await expect(page.getByText('No real frame: a drawn background was used')).toBeVisible();
  await expect(page.locator('img[src*="thumbnail_2.jpg"]')).toHaveCount(0);

  await page.route('**/api/takes/sample-take/rerun', async route => {
    await page.route(/\/file\/thumbnails\.json/, r => r.fulfill({ json: { items: Array(3).fill({ pass: true }) } }));
    await route.fulfill({ json: { ok: true, data: {} } });
  });
  const request = page.waitForRequest('**/api/takes/sample-take/rerun');
  await page.getByRole('button', { name: 'Make another' }).click();
  expect((await request).postDataJSON()).toEqual({ profile: 'talking-head', stage: 'thumbnails' });
  await expect(page.locator('.grid3 img')).toHaveCount(3);
  await expect(page.getByRole('button', { name: 'Make another' })).toHaveCount(0);
});

test('outputs: when every picture failed, only the view button can open one', async ({ page }) => {
  await page.route(/\/file\/thumbnails\.json/, route => route.fulfill({ json: { items: Array(3).fill({ pass: false }) } }));
  await page.goto('#/take/sample-take/talking-head/outputs');
  await page.locator('button[data-output=thumbnails]').click();
  await expect(page.getByRole('button', { name: 'Make another' })).toHaveCount(3);
  await page.keyboard.press('Space');
  await expect(page.locator('img[src*="thumbnail_"]')).toHaveCount(0);
  await page.getByRole('button', { name: /View thumbnail 2/ }).press('Space');
  await expect(page.locator('.peek img')).toHaveAttribute('src', /thumbnail_2.jpg/);
  await page.keyboard.press('ArrowRight');
  await expect(page.locator('.peek img')).toHaveAttribute('src', /thumbnail_2.jpg/);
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
  await expect(pane.locator('.grid3 img')).toHaveCount(2);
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

for (const passes of [true, false]) {
  test(`thumbnail order and accessible best reflect passing checks (${passes})`, async ({ page }) => {
    await page.route(/\/file\/thumbnails\.json/, route => route.fulfill({ json: { items: [
      { pass: false, needs_a_look: true, judged_best: true },
      { pass: passes, score: { rank: 2 } },
      { pass: passes, score: { rank: 1 } },
    ] } }));
    await page.goto('#/take/sample-take/talking-head/outputs');
    await page.getByRole('navigation', { name: 'Outputs' }).getByRole('button', { name: /^Thumbnails/ }).click();
    const grid = page.locator('.grid3');
    await expect(grid.getByText('Needs a look')).toBeVisible();
    await expect(grid.locator('img')).toHaveCount(passes ? 2 : 0);
    await expect(grid.getByRole('button', { name: 'Make another' })).toHaveCount(passes ? 1 : 3);
    if (!passes) await expect(page.locator('.olist img[src*="thumbnail_"]')).toHaveCount(0);
    await expect(grid.getByText('Best', { exact: true })).toHaveCount(passes ? 1 : 0);
    await expect(grid.getByRole('button', { name: /best/ })).toHaveCount(passes ? 1 : 0);
    if (passes) {
      await expect(grid.locator('button').first()).toHaveAccessibleName('Thumbnail 3, the best one');
      await expect(grid.locator('button').first()).toHaveAttribute('aria-pressed', 'true');
      await expect(page.locator('.head .fname')).toHaveText('thumbnail_3.jpg');
    }
  });
}

for (const canShow of [true, false]) {
  test(`export identifies the saved master and respects folder access (${canShow})`, async ({ page }) => {
    await page.route('**/api/contract', async route => {
      const json = await (await route.fetch()).json();
      json.data.serve.capabilities.open_folder = canShow;
      await route.fulfill({ json });
    });
    await page.goto('#/take/sample-take/talking-head/outputs');
    await page.getByRole('button', { name: 'Export…' }).click();
    const [copy] = await Promise.all([
      page.waitForEvent('download'),
      page.getByRole('menuitem', { name: /YouTube/ }).click(),
    ]);
    expect(copy.suggestedFilename()).toBe('master.mp4');
    expect(await copy.failure()).toBeNull();
    const card = page.getByRole('status', { name: 'master.mp4 is saved' });
    await expect(card).toContainText('output folder for sample-take');
    const button = card.getByRole('button', { name: 'Show in folder' });
    if (!canShow) return expect(button).toHaveCount(0);
    const open = page.waitForRequest('**/api/takes/sample-take/open');
    await button.press('Enter');
    expect((await open).postDataJSON()).toEqual({ profile: 'talking-head', what: 'out' });
  });
}
