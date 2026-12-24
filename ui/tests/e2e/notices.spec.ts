import { expect, test, type Page } from '@playwright/test';

// The notices: the cards, the bell, the one-press update with a stand-in for the desktop app, the settings, and the one
// model that is suggested. The mock's own switches are POST /mock/updates, /mock/readiness and /mock/room.
const set = (page: Page, what: string, data: unknown) => page.request.post(`/mock/${what}`, { data, headers: { authorization: 'Bearer e2e' } });
const FRESH = { version: '0.4.0b2', auto: false, checked: null, newest: null, newer: false, summary: '', why: null, method: 'pipx', here: true, page: null, finds: {} };
test.beforeEach(async ({ page }) => {
  await set(page, 'updates', FRESH);
  await set(page, 'readiness', { missing: null });
  await set(page, 'room', { free: 90e9, low: false });
});

const card = (page: Page, text: string | RegExp) => page.locator('.notice', { hasText: text });
const version = (page: Page) => page.locator('.sidebar').getByTestId('version');

/** The desktop app's side: it hears the page's questions and answers as src-tauri/src/update.rs does. */
async function shellBridge(page: Page) {
  const asked: string[] = [];
  await page.addInitScript(() => { (window as never as Record<string, string>).__RUSHES_UPDATES__ = 'k3y'; });
  await page.route('**/desktop/updates/*', (route) => {
    const u = new URL(route.request().url());
    if (u.searchParams.get('key') === 'k3y') asked.push(u.pathname.split('/').at(-1)!);
    return route.fulfill({ status: 204 }); // no navigation, like the window's own refusal
  });
  const base = { phase: 'idle', version: '0.4.0-beta.2', next: null, summary: null, done: 0, total: 0, asked: false, during: null, why: null, seconds: 0, checked: 1, auto: true, later: false };
  let now = { ...base };
  const tell = async (t: Partial<typeof base> | Record<string, unknown>) => {
    now = { ...now, ...t } as typeof base;
    await page.waitForFunction(() => '__RUSHES_UPDATE__' in window);
    await page.evaluate((x) => (window as never as { __RUSHES_UPDATE__: (t: unknown) => void }).__RUSHES_UPDATE__(x), now);
  };
  return { asked, tell };
}
const READY = { phase: 'ready', next: '0.5.0', summary: 'Rushes 0.5 cuts faster.', asked: false, later: false };

test('one press updates: ready, progress, and after the restart it says so once', async ({ page }) => {
  const app = await shellBridge(page);
  await page.goto('');
  await expect.poll(() => app.asked).toEqual(['hello']);
  await expect(version(page)).toHaveText('Rushes 0.4.0b2');
  await app.tell(READY);
  const c = card(page, 'Rushes 0.5.0 is ready');
  await expect(c).toContainText('Rushes 0.5 cuts faster.');
  await expect(c.getByRole('link', { name: "What's new" })).toHaveAttribute('href', /releases\/tag\/v0\.5\.0$/);
  await expect(version(page)).toContainText('Update ready');
  await expect(page.locator('body')).toBeFocused(); // it took no focus
  await c.getByRole('button', { name: 'Update and restart' }).click();
  await expect(card(page, 'Installing Rushes 0.5.0')).toBeVisible();
  await expect.poll(() => app.asked.at(-1)).toBe('install');
  await set(page, 'updates', { version: '0.5.0', notes: 'https://example.org/0.5.0' });
  await page.reload();
  await expect(card(page, 'Rushes 0.5.0 is installed.').getByRole('link', { name: "What's new" })).toBeVisible();
  await expect(version(page)).toHaveText('Rushes 0.5.0');
  await page.reload();
  await expect(version(page)).toHaveText('Rushes 0.5.0');
  await expect(page.locator('.notice')).toHaveCount(0);
});

test('an edit that is going is never stopped for an update', async ({ page }) => {
  const app = await shellBridge(page);
  await page.route('**/api/runs', async (route) => route.fulfill({ json: { rushes_json: 1, ok: true, command: 'runs', data: [{ run_id: 'r', take: 'x', profile: 'talking-head', state: 'running', started: 1 }], error: null } }));
  await page.goto('');
  await expect.poll(() => app.asked).toContain('hello');
  await app.tell(READY);
  await card(page, 'is ready').getByRole('button', { name: 'Update when this edit finishes' }).click();
  await expect(card(page, 'The update waits for your edit')).toBeVisible();
  await app.tell({ phase: 'soon', seconds: 8, asked: true });
  await card(page, 'Rushes restarts in 8 s').getByRole('button', { name: 'Not now' }).click();
  await expect.poll(() => app.asked.at(-1)).toBe('stop');
});

test('a failed update says what to do, and Later is told to the app', async ({ page }) => {
  const app = await shellBridge(page);
  await page.goto('');
  await expect.poll(() => app.asked).toContain('hello');
  await app.tell({ ...READY, phase: 'downloading', asked: true, done: 120e6, total: 340e6 });
  await expect(card(page, '120 of 340 MB').getByRole('progressbar')).toHaveAttribute('aria-valuenow', '35');
  await app.tell({ phase: 'failed', during: 'download', why: 'GitHub could not be reached.' });
  const c = card(page, 'The update was not downloaded');
  await expect(c).toContainText('Rushes works as before.');
  await expect(page.getByTestId('notices-said-now')).toContainText('The update was not downloaded');
  await c.getByRole('button', { name: 'Later' }).click();
  await expect(page.locator('.notice')).toHaveCount(0);
  await expect.poll(() => app.asked.at(-1)).toBe('later');
});

test('the settings show every state with the app, and keep the switch in step', async ({ page }) => {
  const app = await shellBridge(page);
  await page.goto('#/settings/updates');
  await expect.poll(() => app.asked).toContain('hello');
  await app.tell({ phase: 'idle' });
  const state = page.locator('.state');
  await state.getByRole('button', { name: 'Check for updates' }).click();
  await expect.poll(() => app.asked.at(-1)).toBe('check');
  for (const [told, says] of [
    [{ phase: 'checking' }, 'Checking…'], [{ phase: 'newest', asked: true }, 'You have the newest version'], [{ ...READY, phase: 'available' }, 'Rushes 0.5.0 is available'],
    [{ phase: 'downloading', done: 1e6, total: 2e6 }, '1 of 2 MB'], [READY, 'Rushes 0.5.0 is ready'],
    [{ phase: 'failed', during: 'check', why: 'GitHub could not be reached.' }, 'GitHub could not be reached.'],
  ] as const) {
    await app.tell(told);
    await expect(state).toContainText(says);
    await expect(page.locator('.notice')).toHaveCount(0); // said once, here
  }
  const auto = page.getByRole('switch', { name: 'Look for updates automatically' });
  await expect(auto).toBeChecked();
  await auto.click();
  await expect.poll(() => app.asked.at(-1)).toBe('auto-off');
  await app.tell({ auto: true }); // the menu item changed it back
  await expect(auto).toBeChecked();
});

test('without the app the check asks when pressed and says how to update', async ({ page }) => {
  const checks: string[] = [];
  page.on('request', (r) => { if (r.url().includes('/api/updates/check')) checks.push(r.postData() ?? ''); });
  await page.goto('#/settings/updates');
  const state = page.locator('.state');
  await expect(state).toContainText('Not checked yet');
  await page.waitForTimeout(300);
  expect(checks).toEqual([]);
  await state.getByRole('button', { name: 'Check for updates' }).click();
  await expect(state).toContainText('You have the newest version');
  await expect(state).toContainText('Checked just now.');
  await set(page, 'updates', { finds: { why: 'GitHub could not be reached.' } });
  await state.getByRole('button', { name: 'Check for updates' }).click();
  await expect(state).toContainText('Could not check');
  await set(page, 'updates', { finds: { newest: '0.5.0', newer: true } });
  await state.getByRole('button', { name: 'Try again' }).click();
  await expect(state).toContainText('Rushes 0.5.0 is out');
  await expect(state.locator('code')).toHaveText('pipx upgrade rushes');
  await expect(version(page)).toContainText('Update available');
});

test('automatic checks without the app tell once, and Later holds over a new start', async ({ page }) => {
  await set(page, 'updates', { auto: true, finds: { newest: '0.5.0', newer: true } });
  await page.goto('');
  await card(page, 'Rushes 0.5.0 is out').getByRole('button', { name: 'Later' }).click();
  await expect(page.locator('.notice')).toHaveCount(0);
  await page.reload();
  await expect(version(page)).toContainText('Update available');
  await expect(page.locator('.notice')).toHaveCount(0);
});

test('another device sees the version and no way to update', async ({ page }) => {
  await set(page, 'updates', { here: false });
  await page.goto('#/settings/updates');
  await expect(page.locator('.state')).toContainText('updated on the device it runs on');
  await expect(page.locator('.state').getByRole('button')).toHaveCount(0);
  await expect(page.getByRole('switch')).toHaveCount(0);
});

test('the version is easy to find: the foot, the rail, a phone, the palette, and what to copy', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  await page.goto('');
  await version(page).click();
  await expect(page).toHaveURL(/#\/settings\/updates$/);
  await page.getByRole('button', { name: 'Copy the versions for a bug report' }).click();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe('Rushes: 0.4.0b2\nSystem: Example OS 1, x86_64');
  for (const words of ['Version', 'About Rushes']) {
    await page.goto('#/');
    await page.keyboard.press('Control+k');
    await page.keyboard.type(words);
    await expect(page.getByRole('listbox').getByRole('option').first()).toContainText('Updates');
    await page.keyboard.press('Enter');
    await expect(page).toHaveURL(/#\/settings\/updates$/);
  }
  await page.setViewportSize({ width: 1100, height: 800 });
  await expect(version(page)).toHaveText('0.4.0b2');
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole('button', { name: 'Open navigation' }).click();
  await page.getByRole('dialog', { name: 'Navigation' }).getByTestId('version').click();
  await expect(page.getByRole('dialog', { name: 'Navigation' })).toHaveCount(0);
});

test('a page from before the update says to reload', async ({ page }) => {
  await set(page, 'updates', { version: '0.5.0', page: 'index-other.js' });
  await page.goto('');
  await expect(card(page, 'Reload to finish the update').getByRole('button', { name: 'Reload' })).toBeVisible();
  await expect(version(page)).toContainText('Reload to finish');
});
