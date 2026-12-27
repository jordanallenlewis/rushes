import { expect, test } from '@playwright/test';

const project = '#/take/sample-take/talking-head';

test('strip, timeline, checks and history share one edit', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto(project + '/review');
  await expect(page).toHaveURL(/\/edit$/);
  await expect(page.getByRole('tablist', { name: 'Views of this project' }).getByRole('tab')).toHaveText(['Edit', 'Export']);
  const checks = page.getByRole('tab', { name: /^To check/ });
  await expect(checks).toHaveAttribute('aria-selected', 'true');
  const cards = page.locator('[data-check]');
  await expect(cards).toHaveCount(3);
  await expect(checks).toHaveText('To check (3)');
  await expect(cards.locator('img')).toHaveCount(3);
  const parts = page.locator('.parts [data-part]');
  await expect(parts).toHaveCount(8);
  const first = await parts.first().getAttribute('data-part');
  await parts.first().click();
  await expect(page.getByRole('tab', { name: 'Selection' })).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByLabel('Message to Rushes')).toBeVisible();
  await page.getByRole('button', { name: 'Remove part' }).click();
  await expect(parts).toHaveCount(7);
  await expect(page.locator('.status-strip')).toContainText('1 change not in the video yet.');
  await page.getByRole('button', { name: 'Timeline', exact: true }).click();
  await expect(page.locator('[data-mark^="cut:"]').first()).toBeAttached();
  await expect(page.locator('[data-mark="' + first + '"]')).toHaveCount(0);
  await page.getByRole('button', { name: 'Undo', exact: true }).click();
  await expect(page.locator('[data-mark="' + first + '"]').first()).toBeAttached();
  await page.locator('[data-mark="' + first + '"]').first().click();
  await page.getByRole('button', { name: 'Remove part' }).click();
  await page.getByRole('button', { name: 'Parts', exact: true }).click();
  await expect(parts).toHaveCount(7);
  await page.getByRole('tab', { name: 'History' }).click();
  await page.locator('.line').filter({ hasText: 'Remove' }).getByText('Undo').click();
  await expect(parts).toHaveCount(8);
  await expect(page.locator('.save-state')).toHaveText('Saved');
});

test('previewing an alternative only changes the picture until it is chosen', async ({ page }) => {
  await page.goto(project + '/edit');
  const cards = page.locator('[data-check]');
  await expect(cards).toHaveCount(3);
  const first = cards.first();
  const key = await first.getAttribute('data-check');
  await first.getByRole('button', { name: 'Preview' }).click();
  await expect(page.locator('img.preview')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Update video' })).toHaveCount(0);
  await first.getByRole('button', { name: 'Show original' }).click();
  await expect(page.locator('img.preview')).toHaveCount(0);
  await first.getByRole('button', { name: 'Use that instead' }).click();
  await expect(cards).toHaveCount(2);
  await expect(first).not.toHaveAttribute('data-check', key!);
  await expect(page.getByRole('tab', { name: 'To check (2)' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Update video' })).toBeVisible();
  await page.keyboard.press('Control+z');
  await page.getByRole('tab', { name: 'To check (3)' }).click();
  await expect(cards).toHaveCount(3);
  await expect(page.locator('.save-state')).toHaveText('Saved');
});

test('a new render opens Export only when there are no edits, never on socket replay', async ({ page }) => {
  let finish: (run: string) => void;
  await page.routeWebSocket(/\/api\/events\/sample-take/, socket => {
    finish = (run: string) => {
      let seq = 0;
      const send = (type: string, stage: string | null, fields = {}) => socket.send(JSON.stringify({
        schema: 'rushes.event/1', run, seq: seq++, t: Date.now() / 1000, type, stage, ...fields,
      }));
      send('run_start', null, { take: 'sample-take', profile: 'talking-head', stages: ['render'] });
      send('start', 'render', { index: 0, of: 1 });
      send('done', 'render', { cache: 'miss', secs: 10 });
      send('run_end', null, { ok: true, failed: null, secs: 10 });
    };
    finish('previous');
  });
  await page.goto(project + '/edit');
  await expect(page.locator('.status-strip')).toContainText('Ready');
  await expect(page).toHaveURL(/\/edit$/);
  finish!('first');
  await expect(page).toHaveURL(/\/export$/);
  await expect(page.getByRole('heading', { name: 'Your video is ready' })).toBeVisible();
  await page.getByRole('tab', { name: 'Edit', exact: true }).click();
  await page.locator('.parts [data-part]').first().click();
  await page.getByRole('button', { name: 'Remove part' }).click();
  await expect(page.locator('.save-state')).toHaveText('Saved');
  const refresh = page.waitForResponse(r => r.url().includes('/data/edl'));
  finish!('second');
  await refresh;
  await expect(page.getByRole('button', { name: 'Update video' })).toBeVisible();
  await expect(page).toHaveURL(/\/edit$/);
  await page.keyboard.press('Control+z');
  await expect(page.locator('.save-state')).toHaveText('Saved');
});

test('a transcript selection across two parts is one undo', async ({ page }) => {
  await page.goto(project + '/storyboard');
  await expect(page).toHaveURL(/\/edit\/parts$/);
  await expect(page.locator('.dl details[open] summary')).toContainText('Parts');
  await page.getByRole('button', { name: 'Transcript' }).click();
  await page.locator('.transcript .text').evaluate(el => {
    const spans = el.querySelectorAll('span');
    const range = new Range();
    range.setStartBefore(spans[5]);
    range.setEndAfter(spans[6]);
    window.getSelection()!.addRange(range);
  });
  await page.getByRole('button', { name: 'Cut selection' }).click();
  await expect(page.locator('.status-strip')).toContainText('2 changes not in the video yet.');
  await page.keyboard.press('Control+z');
  await expect(page.getByRole('button', { name: 'Update video' })).toHaveCount(0);
  await expect(page.locator('.save-state')).toHaveText('Saved');
});

test('phone selection stays below the picture and a completed video saves in one press', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(project + '/run');
  await expect(page).toHaveURL(/\/edit$/);
  await page.locator('.parts [data-part]').nth(1).click();
  await expect(page.getByRole('button', { name: 'Remove part' })).toBeInViewport();
  await expect(page.locator('.viewer .stage')).toBeInViewport({ ratio: 1 });
  await expect(page.locator('dialog[open]')).toHaveCount(0);
  await page.getByRole('tab', { name: 'Export' }).click();
  await expect(page.getByRole('heading', { name: 'Your video is ready' })).toBeInViewport();
  const save = page.getByRole('link', { name: 'Save video' });
  await expect(save).toBeInViewport();
  await expect(page.locator('.player video')).toBeInViewport();
  await expect(save).toHaveAttribute('download', 'Welcome to the sample take.mp4');
  const [download] = await Promise.all([page.waitForEvent('download'), save.click()]);
  expect(download.suggestedFilename()).toBe('Welcome to the sample take.mp4');
  await expect(page.getByText('For other programs').locator('..')).not.toHaveAttribute('open');
  await expect(page.getByRole('link', { name: /Upload/ })).toBeVisible();
});

test('keep editing captions during a build, with one undo for all similar places', async ({ page }) => {
  await page.route('**/api/runs', r => r.fulfill({ json: {
    rushes_json: 1, command: 'serve runs', ok: true, warnings: [],
    data: [{ run_id: 'active-test', take: 'sample-take', profile: 'talking-head', state: 'running', argv: [] }],
  } }));
  await page.route('**/api/takes/sample-take/review-pack?**', async r => {
    const json = await (await r.fetch()).json();
    json.data.captions[0].text = 'At the pier';
    json.data.captions[1].text = 'Walk down the pier';
    await r.fulfill({ json });
  });
  await page.goto(project + '/edit');
  const line = page.locator('.status-strip');
  await expect(line.getByRole('button', { name: 'Pause' })).toBeVisible();
  const details = line.getByRole('button', { name: 'Details' });
  await details.click();
  await expect(details).toHaveAttribute('aria-expanded', 'true');
  await details.click();
  await page.locator('.dl summary', { hasText: 'Captions' }).click();
  await page.locator('.dec[data-id^="caption:"] .body').first().click();
  await page.locator('#caption-text').fill('At the harbour');
  await page.getByRole('button', { name: 'Apply to all 2 similar captions' }).click();
  await expect(line).toContainText('2 changes not in the video yet.');
  await page.getByRole('button', { name: 'Undo', exact: true }).click();
  await expect(page.locator('#caption-text')).toHaveValue('At the pier');
  await expect(line).not.toContainText('not in the video yet');
  await expect(page).toHaveURL(/\/edit$/);
});

test('Export retains a cover and a new title across reloads', async ({ page }) => {
  await page.goto(project + '/outputs');
  await expect(page).toHaveURL(/\/export$/);
  await page.locator('[data-output="thumbnails"]').click();
  await page.getByRole('button', { name: 'Use this' }).nth(1).click();
  await expect(page.getByRole('link', { name: 'Save thumbnail' })).toHaveAttribute('download', 'thumbnail_2.jpg');
  await page.locator('[data-output="words"]').click();
  const title = page.getByLabel('Title', { exact: true });
  await title.fill('New: morning / walk');
  await title.blur();
  await expect(page.locator('.save[href^="data:"]')).toHaveAttribute('href', /New%3A/);
  await page.reload();
  await expect(page.getByRole('link', { name: 'Save video' })).toHaveAttribute('download', 'New morning walk.mp4');
  await page.locator('[data-output="thumbnails"]').click();
  await expect(page.locator('.grid3 li').nth(1)).toContainText('In use');
  await page.getByRole('button', { name: 'Edit words' }).nth(1).click();
  await page.getByLabel('Thumbnail words').fill('Morning');
  await page.locator('.grid3 form').getByText('Use this').click();
  await expect(page.locator('.grid3 li').first()).toContainText('In use');
  await page.getByRole('button', { name: 'Another moment' }).first().click();
  await page.getByLabel('Moment in the recording').fill('1.5');
  const saved = page.waitForResponse(r => r.url().includes('/edits') && r.request().method() === 'POST');
  await page.locator('.grid3 form').getByText('Use this').click();
  expect((await (await saved).json()).data.edits.export).toMatchObject({ text: 'Morning', frame: 1.5 });
});
