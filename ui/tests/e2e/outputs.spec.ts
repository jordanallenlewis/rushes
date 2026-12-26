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

// #1075: each thumbnail has its own words and its own picture.
test('outputs: new words and another picture for the second thumbnail leave the others', async ({ page }) => {
  await page.goto('#/take/sample-take/talking-head/outputs');
  await page.getByRole('navigation', { name: 'Outputs' }).getByRole('button', { name: /^Thumbnails/ }).click();
  const srcs = () => page.locator('.grid3 img').evaluateAll((all) => all.map((img) => (img as HTMLImageElement).src));
  const before = await srcs();
  await page.getByRole('button', { name: 'Thumbnail 2' }).click();
  const edit = page.getByRole('region', { name: 'Change thumbnail 2' });
  await expect(edit.getByLabel('Words')).toHaveValue('Sample take');
  await expect(edit.getByRole('button', { name: 'Save words' })).toBeDisabled();
  await edit.getByLabel('Words').fill('Why ice melts');
  await edit.getByLabel('Words').press('Enter');
  await expect(page.getByText('Making it again')).toHaveCount(1);
  await expect(page.getByText('Making it again')).toHaveCount(0);
  await expect(edit.getByLabel('Words')).toHaveValue('Why ice melts');
  await expect(edit.getByRole('button', { name: 'Put back', exact: true })).toBeVisible();
  await expect(edit.getByRole('button', { name: /, not in the video/ })).toHaveCount(1);
  await edit.getByRole('button', { name: 'Use the picture at 0:13.5' }).click();
  await expect(edit.getByRole('button', { name: 'Use the picture at 0:13.5' })).toHaveAttribute('aria-pressed', 'true');
  const after = await srcs();
  expect([after[0], after[2]]).toEqual([before[0], before[2]]);
  expect(after[1]).not.toBe(before[1]);
  await page.getByRole('button', { name: 'Thumbnail 3' }).click();
  await expect(page.getByRole('region', { name: 'Change thumbnail 3' }).getByLabel('Words')).toHaveValue('Sample take');
  await page.getByRole('button', { name: 'Thumbnail 2' }).click();
  await edit.getByRole('button', { name: 'Put back', exact: true }).click();
  await expect(edit.getByLabel('Words')).toHaveValue('Sample take');
  await edit.getByRole('button', { name: 'Put the picture back' }).click();
  await expect(edit.getByRole('button', { name: 'Put the picture back' })).toHaveCount(0);
});

test('outputs: words or a moment that cannot be used are refused, with the reason, and stay in the field', async ({ page }) => {
  await page.goto('#/take/sample-take/talking-head/outputs');
  await page.getByRole('navigation', { name: 'Outputs' }).getByRole('button', { name: /^Thumbnails/ }).click();
  await page.getByRole('button', { name: 'Thumbnail 3' }).click();
  const edit = page.getByRole('region', { name: 'Change thumbnail 3' });
  const notices = page.getByRole('region', { name: 'Notices' });
  await edit.getByLabel('Other moment').fill('99:59');
  await edit.getByRole('button', { name: 'Use this moment' }).click();
  await expect(notices.getByText(/it ends at 0:51/)).toBeVisible();
  await expect(edit.getByLabel('Other moment')).toHaveValue('99:59');
  await edit.getByLabel('Words').fill('氷');
  await edit.getByRole('button', { name: 'Save words' }).click();
  await expect(notices.getByText(/no font on this computer has 氷/)).toBeVisible();
  await expect(edit.getByLabel('Words')).toHaveValue('氷');
  await expect(page.getByText('Making it again')).toHaveCount(0);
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

// #1143: each thumbnail can have another idea and another layout, and the others stay.
test('outputs: another idea and another layout for one thumbnail leave the others', async ({ page }) => {
  await page.goto('#/take/sample-take/talking-head/outputs');
  await page.getByRole('navigation', { name: 'Outputs' }).getByRole('button', { name: /^Thumbnails/ }).click();
  await page.getByRole('button', { name: 'Thumbnail 2' }).click();
  const edit = page.getByRole('region', { name: 'Change thumbnail 2' });
  const sent = page.waitForRequest((r) => r.method() === 'POST' && r.url().includes('/thumbnails'));
  await edit.getByLabel('Idea').selectOption({ label: 'Nobody waits · One thing' });
  expect((await sent).postDataJSON()).toEqual({ candidate: 2, idea: 'i3' });
  await expect(edit.getByLabel('Words')).toHaveValue('Nobody waits');
  await expect(edit.getByRole('button', { name: 'One thing' })).toHaveAttribute('aria-pressed', 'true');
  await edit.getByRole('button', { name: 'Statement' }).click();
  await expect(edit.getByRole('button', { name: 'Statement' })).toHaveAttribute('aria-pressed', 'true');
  await expect(edit.getByLabel('Words')).toHaveValue('Nobody waits');
  await page.getByRole('button', { name: 'Thumbnail 1' }).click();
  await expect(page.getByRole('region', { name: 'Change thumbnail 1' }).getByRole('button', { name: 'Giant number' })).toHaveAttribute('aria-pressed', 'true');
});
