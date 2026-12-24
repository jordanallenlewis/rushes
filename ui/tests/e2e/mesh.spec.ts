import { expect, test, type Page } from '@playwright/test';

// The projects of a paired device (ADR 0027), with two mocks: this studio, and "Edit suite", which holds projects with
// the same names. POST /mock/mesh changes how the other one is.
const DEVICE = 'a1b2c3d4e5f60718';
const say = (page: Page, body: object) => page.request.post('/mock/mesh', { data: body, headers: { authorization: 'Bearer e2e' } });
const card = (page: Page, take: string, device = '') => page.locator(`article[data-take="${take}"]${device ? `[data-device="${device}"]` : ':not([data-device])'}`);

test.beforeEach(async ({ page }) => { await page.goto(''); await say(page, { reset: true }); });
const answered = async (page: Page) => { await page.request.post('/api/sharing/pairs/p-edit/projects', { data: { own: true, allow: true }, headers: { authorization: 'Bearer e2e' } }); await page.goto('#/'); await page.reload(); };

test('one list holds the projects of both devices, and one device can be chosen', async ({ page }) => {
  await answered(page);
  await expect(card(page, 'sample-take')).toBeVisible();
  const theirs = card(page, 'sample-take', DEVICE);
  await expect(theirs).toContainText('Edit suite');
  await expect(card(page, 'sample-take')).not.toContainText('Edit suite');
  const filter = page.getByTestId('device-filter');
  await filter.selectOption({ label: 'Edit suite' });
  await expect(card(page, 'sample-take')).toHaveCount(0);
  await expect(theirs).toBeVisible();
  await filter.selectOption({ label: 'This device' });
  await expect(theirs).toHaveCount(0);
});

test('a project of the other device opens, plays and can be changed on the same pages', async ({ page }) => {
  await answered(page);
  await page.goto('about:blank'); // the list's own pictures are over
  const asked: string[] = [];
  page.on('request', (r) => { const u = new URL(r.url()); if (/^\/(api\/takes\/|media\/|mesh\/)/.test(u.pathname)) asked.push(`${r.method()} ${u.pathname}`); });
  await page.goto(`/#/on/${DEVICE}/take/sample-take/talking-head/review`);
  await expect(page.getByTestId('project-device')).toContainText('Edit suite');
  const video = page.locator('video').first();
  await expect.poll(() => video.evaluate((v: HTMLVideoElement) => v.readyState)).toBeGreaterThan(1);
  expect(await video.evaluate((v: HTMLVideoElement) => new URL(v.currentSrc).pathname)).toContain(`/mesh/${DEVICE}/media/sample-take/`);
  await page.getByLabel('Views of this project').getByRole('tab', { name: 'Outputs' }).click();
  await expect(page).toHaveURL(new RegExp(`#/on/${DEVICE}/take/sample-take/talking-head/outputs$`));
  expect(asked.filter((x) => / \/(api\/takes\/|media\/)/.test(x))).toEqual([]); // this device was asked for nothing of it
  await page.getByRole('button', { name: /^More/ }).first().click();
  await expect(page.getByRole('menuitem', { name: 'Rename project' })).toBeVisible();
  await expect(page.getByRole('menuitem', { name: 'Delete project…' })).toHaveCount(0);
});

test('a run is started there and followed here', async ({ page }) => {
  await answered(page);
  await page.goto(`#/on/${DEVICE}/take/sample-take/talking-head/run`);
  const run = page.waitForResponse((r) => r.request().method() === 'POST' && new URL(r.url()).pathname === `/mesh/${DEVICE}/api/takes/sample-take/run`);
  await page.keyboard.press('Control+k');
  await page.getByRole('combobox', { name: 'Command' }).fill('run again');
  await page.keyboard.press('Enter');
  await page.getByRole('button', { name: /^(Run|Start)/ }).last().click();
  expect((await run).ok()).toBe(true);
  await expect(page.getByRole('button', { name: 'Pause' }).first()).toBeVisible();
  const cancel = await page.request.get(`/mesh/${DEVICE}/api/runs`, { headers: { authorization: 'Bearer e2e' } });
  for (const r of (await cancel.json()).data) if (r.state === 'running') await page.request.post(`/mesh/${DEVICE}/api/runs/${r.run_id}/cancel`, { data: {}, headers: { authorization: 'Bearer e2e' } });
});

test('a device that is off keeps its projects in the list and says so', async ({ page }) => {
  await answered(page);
  await expect(card(page, 'sample-take', DEVICE)).toBeVisible();
  await say(page, { state: 'offline' });
  await expect(page.getByTestId('mesh-line')).toContainText('Edit suite does not answer', { timeout: 10_000 });
  const theirs = card(page, 'sample-take', DEVICE);
  await expect(theirs.getByTestId('project-status')).toHaveText('Offline');
  await expect(theirs.locator('.actions .btn').first()).toBeDisabled();
  await page.goto(`#/on/${DEVICE}/take/sample-take/talking-head/review`);
  await expect(page.getByRole('heading', { name: 'Offline' })).toBeVisible();
  await expect(page.getByLabel('Message to Rushes')).toHaveCount(0);
  await expect(page.locator('.toast, [data-toast]')).toHaveCount(0);
  await say(page, { state: 'ready' }); // and it goes on by itself
  await expect(page.locator('video').first()).toBeVisible({ timeout: 15_000 });
});

test('another release says that you can only look, before anything is tried', async ({ page }) => {
  await answered(page);
  await say(page, { level: 'look', version: '0.5.0', update: 'this computer' });
  await page.goto(`#/on/${DEVICE}/take/sample-take/talking-head/review`);
  await expect(page.getByTestId('mesh-notice')).toContainText('You can look at this project, but not change it');
  await expect(page.getByTestId('mesh-notice')).toContainText('Update Rushes on this device');
  await expect(page.locator('video').first()).toBeVisible();
  const posts: string[] = [];
  page.on('request', (r) => { if (r.method() !== 'GET' && r.url().includes('/mesh/')) posts.push(r.url()); });
  await page.keyboard.press('a');
  await page.keyboard.press('Control+s');
  await page.waitForTimeout(300);
  expect(posts).toEqual([]);
  await page.getByRole('button', { name: /^More/ }).first().click();
  await expect(page.getByRole('menuitem', { name: /Run again|Start the run|Run from the start|Rename/ })).toHaveCount(0);
});

test('somebody else’s device: the project says that AI services stay off', async ({ page }) => {
  await answered(page);
  await say(page, { hosted_ai: false, own: false });
  await page.goto(`#/on/${DEVICE}/take/sample-take/talking-head/run`);
  await expect(page.getByTestId('mesh-hosted')).toContainText('only used between your own devices');
});

test('the owner is asked once; the switch starts on only for an own device', async ({ page }) => {
  await page.goto('#/');
  const ask = page.getByTestId('mesh-ask');
  await expect(ask).toContainText('Is Edit suite your own device?');
  await expect(ask.getByRole('switch')).toHaveCount(0);
  await ask.getByRole('button', { name: 'No, somebody else’s' }).click();
  await expect(ask.getByRole('switch')).toHaveAttribute('aria-checked', 'false');
  await ask.getByRole('button', { name: 'Yes, it is mine' }).click();
  await expect(ask.getByRole('switch')).toHaveAttribute('aria-checked', 'true');
  const sent = page.waitForRequest('**/api/sharing/pairs/p-edit/projects');
  await ask.getByRole('button', { name: 'Save' }).click();
  expect((await sent).postDataJSON()).toEqual({ own: true, allow: true });
  await expect(ask).toHaveCount(0);
  // and the same answer in Hardware, where it can be taken back
  await page.goto('#/hardware');
  const row = page.getByTestId('sharing-pairs').getByRole('listitem').filter({ hasText: 'Edit suite' });
  const may = row.getByRole('switch', { name: 'Edit suite may open the projects here' });
  await expect(may).toHaveAttribute('aria-checked', 'true');
  await may.click();
  await expect(may).toHaveAttribute('aria-checked', 'false');
  await expect(row.getByRole('switch', { name: 'Edit suite is my own device' })).toHaveAttribute('aria-checked', 'true');
});

test('a project can be kept off the device mesh', async ({ page }) => {
  await answered(page);
  const mine = card(page, 'sample-take');
  const menu = async (item: string) => { await mine.hover(); await mine.getByRole('button', { name: /^More for/ }).click(); await page.getByRole('menuitem', { name: item }).click(); };
  await menu('Keep off your device mesh');
  await expect(mine).toContainText('Only here');
  await menu('Show on your device mesh');
  await expect(mine).not.toContainText('Only here');
  await card(page, 'sample-take', DEVICE).hover();
  await card(page, 'sample-take', DEVICE).getByRole('button', { name: /^More for/ }).click();
  await expect(page.getByRole('menuitem')).toHaveText(['Rename']);
});

test('a new project can be made there, and footage is sent only after a yes', async ({ page }) => {
  await answered(page);
  await page.goto('#/new');
  await page.getByTestId('new-device').selectOption({ label: 'Edit suite' });
  await page.getByLabel('Project name').fill('mesh-new');
  await page.getByRole('button', { name: 'Create folder' }).click();
  await expect(page).toHaveURL(new RegExp(`#/on/${DEVICE}/new/mesh-new$`));
  await page.getByLabel('Footage files').setInputFiles({ name: 'take.mp4', mimeType: 'video/mp4', buffer: Buffer.alloc(2048) });
  const dialog = page.getByRole('alertdialog').or(page.getByRole('dialog'));
  await expect(dialog).toContainText('Send take.mp4 to Edit suite?');
  await expect(dialog).toContainText('2');
  const put = page.waitForRequest((r) => r.method() === 'PUT');
  await dialog.getByRole('button', { name: 'Send' }).click();
  expect(new URL((await put).url()).pathname).toBe(`/mesh/${DEVICE}/api/takes/mesh-new/upload/take.mp4`);
  await expect(page.getByTestId('take-files')).toContainText('take.mp4');
});

for (const theme of ['dark', 'light'] as const) for (const width of [390, 1440]) {
  test(`the list and the question fit, ${theme} at ${width}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.emulateMedia({ colorScheme: theme });
    await page.goto('#/');
    await expect(page.getByTestId('mesh-ask')).toBeVisible();
    await expect(page.getByTestId('device-filter')).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
    for (const el of await page.locator('[data-testid="mesh-ask"] button, [data-testid="mesh-ask"] h2').all()) {
      const box = (await el.boundingBox())!;
      expect(box.x).toBeGreaterThanOrEqual(0);
      expect(box.x + box.width).toBeLessThanOrEqual(width);
    }
  });
}

test('opened on another computer, the studio asks nothing and changes no permission', async ({ page }) => {
  await say(page, { here: false });
  await page.goto('#/'); await page.reload();
  await expect(card(page, 'sample-take')).toBeVisible();
  await expect(page.getByTestId('mesh-ask')).toHaveCount(0);
  await page.goto('#/hardware');
  await expect(page.getByRole('switch', { name: 'Edit suite may open the projects here' })).toBeDisabled();
  await expect(page.getByText('Only the person at the device itself can change this.').first()).toBeVisible();
});

test('a member says how it joined, and leaving the mesh is asked first', async ({ page }) => {
  await answered(page);
  await say(page, { via: 'Studio PC' });
  await page.goto('#/hardware');
  const row = page.getByTestId('sharing-pairs').getByRole('listitem').filter({ hasText: 'Edit suite' });
  await expect(row).toContainText('Joined through Studio PC');
  // neither the switch nor Remove reaches the whole mesh without a question
  await row.getByRole('switch', { name: 'Edit suite is my own device' }).click();
  await expect(page.getByRole('alertdialog').or(page.getByRole('dialog'))).toContainText('your other devices forget it');
  await page.getByRole('button', { name: 'Keep it' }).click();
  await expect(row.getByRole('switch', { name: 'Edit suite is my own device' })).toHaveAttribute('aria-checked', 'true');
  await say(page, { brought: ['Laptop', 'Tower'] });
  await page.reload();
  await expect(page.getByText('Any of your devices can add and remove devices for all of them.')).toBeVisible();
  await row.getByRole('button', { name: 'Remove Edit suite' }).click();
  await expect(page.getByRole('alertdialog')).toContainText('Laptop and Tower joined through Edit suite.');
  await expect(page.getByRole('switch', { name: 'Remove these too' })).toHaveAttribute('aria-checked', 'true');
  await expect(page.getByRole('alertdialog').or(page.getByRole('dialog'))).toContainText('All your devices forget it');
  await page.getByRole('button', { name: 'Keep it' }).click();
  await page.getByTestId('mesh-leave').click();
  await page.getByRole('button', { name: 'Leave', exact: true }).click();
  await expect(row).toHaveCount(0);
  await expect(page.getByTestId('mesh-leave')).toHaveCount(0);
});
