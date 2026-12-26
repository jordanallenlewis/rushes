import { expect, test, type Page } from '@playwright/test';

// What a person who opens Rushes for the first time must be able to see, read and press.

const running = { run_id: 'active-test', take: 'sample-take', profile: 'talking-head', state: 'running', argv: [] };
const runs = (page: Page, data: () => object[]) => page.route('**/api/runs', (route) => route.fulfill({ json: { rushes_json: 1, command: 'serve runs', ok: true, warnings: [], data: data() } }));

test('messages that wait in line survive a reload and go out once the run has ended', async ({ page }) => {
  let going = true;
  await runs(page, () => (going ? [running] : []));
  const sent: string[] = [];
  await page.route('**/api/takes/*/thread*', async (route) => {
    const at = new Date().toISOString();
    let data: object = { messages: [] };
    if (route.request().method() === 'POST') {
      const { text } = route.request().postDataJSON();
      sent.push(text);
      data = { message: { id: `m${sent.length}`, from: 'you', text, at }, reply: { id: `r${sent.length}`, from: 'rushes', text: 'Noted.', at }, run: null };
    }
    await route.fulfill({ json: { rushes_json: 1, command: 'thread', ok: true, data, warnings: [] } });
  });
  await page.goto('#/take/sample-take/talking-head/run');
  await expect(page.locator('.status-pill')).toContainText('Building');
  const box = page.getByLabel('Message to Rushes');
  for (const text of ['No music', 'Shorter opening']) {
    await box.fill(text);
    await box.press('Enter');
  }
  const queued = page.getByRole('log').locator('.you').filter({ hasText: 'Queued' });
  await expect(queued).toHaveCount(2);
  await page.reload();
  await expect(queued).toHaveCount(2);
  await expect(queued.first()).toContainText('No music');
  expect(sent).toEqual([]);
  going = false;
  const confirm = page.getByRole('button', { name: /^(Make change|Go ahead)$/ });
  await expect.poll(async () => { if (await confirm.isVisible()) await confirm.click(); return sent; }, { timeout: 15_000 }).toEqual(['No music', 'Shorter opening']);
  await expect(queued).toHaveCount(0);
});

test('every step number of a new project can be read', async ({ page }) => {
  await page.goto('#/new');
  const dots = page.locator('.stepper .dot');
  await expect(dots).toHaveCount(4);
  for (const dot of await dots.all()) {
    const { ink, ground } = await dot.evaluate((el) => ({ ink: getComputedStyle(el).color, ground: getComputedStyle(el).backgroundColor }));
    expect(ink).not.toBe(ground);
  }
});

test('a project that is not there says so in plain words and offers one way back', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('#/take/no-such-take/talking-head/run');
  await expect(page.getByRole('heading', { name: 'No project called no-such-take' })).toBeVisible();
  await expect(page.getByText('It may have been renamed, moved or deleted.')).toBeVisible();
  await expect(page.locator('main, body').first()).not.toContainText(/GET |\/api\//);
  await expect(page.getByRole('button', { name: 'Start', exact: true })).toHaveCount(0);
  await expect(page.locator('.btn.primary:visible')).toHaveCount(1);
});

test('Review: every way to look at the picture is on the screen beside the open inspector', async ({ page }) => {
  for (const width of [1440, 1280]) {
    await page.setViewportSize({ width, height: 900 });
    await page.goto('#/take/sample-take/talking-head/review');
    for (const name of ['Draft', 'Master', 'Before / after']) {
      const tab = page.getByRole('tablist', { name: 'Picture' }).getByRole('tab', { name });
      await expect(tab).toBeVisible();
      expect(await tab.evaluate((el) => {
        const r = el.getBoundingClientRect();
        const at = document.elementFromPoint(r.right - 3, r.top + r.height / 2);
        return !!at && el.contains(at);
      }), `${name} at ${width}`).toBe(true);
    }
  }
});

test('Review before the first run says what to do, without the names of files', async ({ page }) => {
  await page.goto('#/take/obs-take/talking-head/review');
  await expect(page.getByRole('heading', { name: 'Nothing to review yet' })).toBeVisible();
  await expect(page.getByText('Start a run first. The video and the choices made in it appear here.')).toBeVisible();
  await expect(page.locator('body')).not.toContainText('edl.json');
  await expect(page.locator('.tl')).toHaveCount(0);
});

test('Settings on a phone: the open part is in view in the row of parts', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('#/settings/shortcuts');
  const part = page.getByRole('navigation', { name: 'Settings' }).locator('[aria-current="page"]');
  await expect(part).toHaveText('Shortcuts');
  await expect(part).toBeInViewport({ ratio: 1 });
});

test('closing a dialog that the More menu opened puts the focus back on More', async ({ page }) => {
  await page.goto('#/take/sample-take/talking-head/run');
  const more = page.getByRole('button', { name: 'More: cancel run, output folder, shortcuts' });
  for (const item of [/Rename project/, /Delete project/, /Run again|Run from the start/]) {
    await more.focus();
    await page.keyboard.press('Enter');
    // the open menu puts the focus on its first item in the next frame: an Enter before that would press that item
    await expect(page.getByRole('menuitem').first()).toBeFocused();
    await page.getByRole('menuitem', { name: item }).press('Enter');
    const dialog = page.locator('[role="dialog"], [role="alertdialog"], dialog[open]').filter({ visible: true });
    await expect(dialog).toHaveCount(1);
    await page.keyboard.press('Escape');
    await expect(dialog).toHaveCount(0);
    await expect(more).toBeFocused();
  }
});

test('a missing brand file is named, with what to do, and the profile is not called missing', async ({ page }) => {
  const fix = 'Put studio-brand.toml back in /profiles, or change the brand line in /profiles/talking-head.toml.';
  await page.route(/\/api\/takes\/sample-take\/status\?/, (route) =>
    route.fulfill({ status: 400, json: { rushes_json: 1, command: 'status', ok: false, data: {}, warnings: [], error: { kind: 'profile_invalid', message: 'the brand file studio-brand.toml is missing from /profiles', stage: null, file: '/profiles/studio-brand.toml', fix } } }),
  );
  await page.goto('#/take/sample-take/talking-head/review');
  await expect(page.getByRole('heading', { name: 'The brand file studio-brand.toml is missing' })).toBeVisible();
  await expect(page.getByText(fix)).toBeVisible();
  await expect(page.getByText(/No profile called/)).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Back to projects' })).toBeVisible();
});
