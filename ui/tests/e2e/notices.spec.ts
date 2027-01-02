import { expect, test, type Page } from '@playwright/test';
import { drawn } from './util';

// The notices: the cards, the bell, the one-press update with a stand-in for the desktop app, the settings, and the one
// model that is suggested. The mock's own switches are POST /mock/updates, /mock/readiness and /mock/room.
const set = (page: Page, what: string, data: unknown) => page.request.post(`/mock/${what}`, { data, headers: { authorization: 'Bearer e2e' } });
const FRESH = { version: '0.4.0b2', auto: false, checked: null, newest: null, newer: false, summary: '', why: null, method: 'pipx', here: true, page: null, finds: {} };
test.beforeEach(async ({ page }) => {
  await set(page, 'updates', FRESH);
  await set(page, 'readiness', { missing: null });
  await set(page, 'room', { free: 90e9, low: false });
  await set(page, 'going', { work: [] });
});

const WORDS = { task: 'align/words', parts: [{ id: 'wav2vec2-base-960h-onnx', name: 'Word timing', licence: 'Apache-2.0', size: 378e6, download: true }] };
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

test('the NVIDIA choice and its download stay in the studio across views', async ({ page }) => {
  const app = await shellBridge(page);
  const actions: string[] = [];
  await page.addInitScript(() => { Object.assign(window, { __TAURI_INTERNALS__: {} }); });
  await page.route('**/desktop/parts/*', route => {
    const url = new URL(route.request().url());
    if (url.searchParams.get('key') === 'k3y') actions.push(url.pathname.split('/').at(-1)!);
    return route.fulfill({ status: 204 });
  });
  await page.goto('');
  await expect.poll(() => actions).toEqual(['hello']);
  await app.tell({ phase: 'idle' });
  const tell = (job: unknown) => page.evaluate(job => {
    (window as unknown as { __RUSHES_PARTS__: (p: unknown) => void }).__RUSHES_PARTS__({
      nvidia: 'offer', mb: 1824, ffmpeg: false, extras: false, job,
    });
  }, job);
  await tell(null);
  const n = card(page, 'NVIDIA support');
  await expect(n.getByRole('button', { name: 'Stay on the processor' })).toBeVisible();
  await n.getByRole('button', { name: 'Install', exact: true }).click();
  await expect.poll(() => actions.at(-1)).toBe('nvidia');
  const job = { part: 'nvidia', state: 'downloading', done: 0, total: 0, message: 'Downloading NVIDIA support.', log: ['Getting packages'] };
  await tell(job);
  await expect(n.getByRole('progressbar')).toHaveJSProperty('position', -1);
  await n.getByRole('button', { name: 'View in Hardware' }).click();
  const section = page.getByRole('region', { name: 'NVIDIA support' });
  await expect(section.getByText('Getting packages')).toBeHidden();
  await tell({ ...job, state: 'failed', message: 'The download stopped.' });
  await expect(section.getByText('Getting packages')).toBeVisible();
  await section.getByRole('button', { name: 'Stay on the processor' }).click();
  await expect.poll(() => actions.at(-1)).toBe('processor');
  await expect(page).toHaveURL(/#\/hardware$/);
});

test('one press updates: ready, progress, and after the restart it says so once', async ({ page }) => {
  const app = await shellBridge(page);
  await page.goto('');
  await expect.poll(() => app.asked).toEqual(['hello']);
  await expect(version(page)).toHaveText('Rushes 0.4.0b2');
  await app.tell({ ...READY, next: '0.4.1', summary: 'Rushes 0.4.1 cuts faster.' });
  const c = card(page, 'Rushes 0.4.1 is ready');
  await expect(c).toContainText('Rushes 0.4.1 cuts faster.');
  await expect(c.getByRole('link', { name: "What's new" })).toHaveAttribute('href', /releases\/tag\/v0\.4\.1$/);
  await expect(version(page)).toContainText('Update ready');
  await expect(page.locator('body')).toBeFocused(); // it took no focus
  await c.getByRole('button', { name: 'Update and restart' }).click();
  await expect(card(page, 'Checking for updates').getByRole('progressbar')).toHaveJSProperty('position', -1);
  await expect.poll(() => app.asked.at(-1)).toBe('install');
  await app.tell({ phase: 'downloading', next: '0.4.2', asked: true, done: 100e6, total: 200e6 });
  await expect(card(page, 'Downloading Rushes 0.4.2').getByRole('progressbar')).toHaveJSProperty('position', 0.5);
  await app.tell({ phase: 'installing' });
  await expect(card(page, 'Installing Rushes 0.4.2').getByRole('progressbar')).toHaveJSProperty('position', -1);
  expect(app.asked.filter((action) => action === 'install')).toHaveLength(1);
  await set(page, 'updates', { version: '0.4.2', notes: 'https://example.org/0.4.2' });
  await page.reload();
  await expect(card(page, 'Rushes 0.4.2 is installed.').getByRole('link', { name: "What's new" })).toBeVisible();
  await expect(version(page)).toHaveText('Rushes 0.4.2');
  await page.reload();
  await expect(version(page)).toHaveText('Rushes 0.4.2');
  await expect(page.locator('.notice')).toHaveCount(0);
});

test('an edit that is going is never stopped for an update', async ({ page }) => {
  const app = await shellBridge(page);
  await set(page, 'going', { work: ['edit'] });
  await page.goto('');
  await expect.poll(() => app.asked).toContain('hello');
  await app.tell(READY);
  await card(page, 'is ready').getByRole('button', { name: 'Update when this edit finishes' }).click();
  await expect.poll(() => app.asked.at(-1)).toBe('install');
  await app.tell({ phase: 'waiting', asked: true });
  await expect(card(page, 'The update waits for your edit')).toBeVisible();
  await app.tell({ phase: 'soon', seconds: 8, asked: true });
  await card(page, 'Rushes restarts in 8 s').getByRole('button', { name: 'Not now' }).click();
  await expect.poll(() => app.asked.at(-1)).toBe('stop');
  await set(page, 'going', { work: [] });
});

test('a failed update says what to do, and Later is told to the app', async ({ page }) => {
  const app = await shellBridge(page);
  await page.goto('');
  await expect.poll(() => app.asked).toContain('hello');
  await app.tell({ ...READY, phase: 'downloading', asked: true, done: 120e6, total: 340e6 });
  const bar = card(page, '120 of 340 MB').getByRole('progressbar');
  await expect.poll(() => bar.evaluate((e) => (e as HTMLProgressElement).position)).toBeCloseTo(120 / 340);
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
    [{ phase: 'checking' }, 'Checking for updates'], [{ phase: 'newest', asked: true }, 'You have the newest version'], [{ ...READY, phase: 'available' }, 'Rushes 0.5.0 is available'],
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
  const nightly = page.getByRole('switch', { name: 'Get nightly versions' });
  await expect(nightly).toHaveCount(0); // an app from before the switch
  await app.tell({ nightly: false });
  await expect(nightly).not.toBeChecked();
  await nightly.click();
  await expect.poll(() => app.asked.at(-1)).toBe('nightly-on');
  await expect(nightly).toBeChecked();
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
    await drawn(page);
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

test('a missing model is suggested once, downloads in place, and "Not now" holds', async ({ page }) => {
  await set(page, 'readiness', { missing: [WORDS] });
  await page.goto('#/take/sample-take/talking-head/run');
  const c = card(page, 'Cleaner cuts between words');
  await expect(c).toContainText('378 MB, free, licence Apache-2.0');
  await c.getByRole('button', { name: 'Not now' }).click();
  await page.reload();
  await expect(version(page)).toBeVisible();
  await page.waitForTimeout(800);
  await expect(page.locator('.notice')).toHaveCount(0);
  await page.context().clearCookies({ name: 'rushes_suggest_hushed' });
  await page.evaluate(() => localStorage.clear());
  await page.reload();
  await c.getByRole('button', { name: 'Download' }).click();
  await expect(card(page, 'of 378 MB').getByRole('progressbar')).toBeVisible();
  await expect(card(page, 'Downloaded: cleaner cuts between words.')).toBeVisible({ timeout: 10_000 });
});

test('the word timing offer stays in the bell while working on an item', async ({ page }) => {
  await set(page, 'readiness', { missing: [WORDS] });
  await page.goto('#/take/sample-take/talking-head/run');
  const suggestion = card(page, 'Cleaner cuts between words');
  await expect(suggestion).toBeVisible();
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 900 });
    await page.goto('#/take/sample-take/talking-head/review');
    await expect(page.locator('li.dec').first()).toBeVisible();
    await expect(suggestion).toHaveCount(0);
    await page.getByRole('button', { name: /^Notices/ }).click();
    const offer = page.getByRole('listitem').filter({ hasText: 'Cleaner cuts between words' });
    await expect(offer.getByRole('button', { name: 'Download' })).toBeVisible();
    if (width === 390) await offer.getByRole('button', { name: 'Not now' }).click();
    else await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog', { name: 'Notices' })).toHaveCount(0);
    await expect(suggestion).toHaveCount(0);
  }
  await page.goto('#/take/sample-take/talking-head/run');
  await expect(page.locator('.status-strip')).toBeVisible();
  await expect(suggestion).toHaveCount(0);
});

test('a download that fails can be tried again; nothing is suggested that cannot be downloaded', async ({ page }) => {
  await set(page, 'readiness', { missing: [WORDS], fails: 'Not enough disk space. Free some space and try again.' });
  await page.goto('#/take/sample-take/talking-head/run');
  await card(page, 'Cleaner cuts').getByRole('button', { name: 'Download' }).click();
  await expect(card(page, 'Not enough disk space').getByRole('button', { name: 'Try again' })).toBeVisible();
  await set(page, 'readiness', { missing: [{ ...WORDS, parts: [{ ...WORDS.parts[0], download: false }] }] });
  await page.reload();
  await expect(version(page)).toBeVisible();
  await page.waitForTimeout(800);
  await expect(page.locator('.notice')).toHaveCount(0);
});

test('little space is said once a day; a kind that is off is only in the list', async ({ page }) => {
  await set(page, 'room', { free: 2.1e9, low: true });
  await page.goto('#/settings/notices');
  await page.getByRole('switch', { name: 'Storage' }).click();
  await page.goto('#/take/sample-take/talking-head/run');
  const bell = page.getByRole('button', { name: /^Notices/ });
  await bell.click();
  await expect(page.getByRole('dialog', { name: 'Notices' })).toContainText('2.1 GB is free');
  await expect(page.locator('.notice')).toHaveCount(0);
});

// ---- the stack itself
async function several(page: Page) {
  const app = await shellBridge(page);
  await set(page, 'readiness', { missing: [WORDS] });
  await set(page, 'room', { free: 2.1e9, low: true });
  await page.goto('#/take/sample-take/talking-head/run');
  await expect(card(page, 'Little space')).toBeVisible();
  await expect(card(page, 'Cleaner cuts')).toHaveCount(0); // a suggestion waits until nothing else asks
  await app.tell(READY);
  await expect(card(page, 'is ready')).toBeVisible();
  return app;
}

test('the stack: newest first, in order, clear of the player, closed by keys and by a swipe', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await several(page);
  await expect(page.locator('.notice')).toHaveCount(2);
  await page.waitForTimeout(400);
  const boxes = await page.locator('.notice').evaluateAll((all) => all.map((e) => e.getBoundingClientRect()).sort((a, b) => a.top - b.top).map((r) => [r.top, r.bottom, r.right]));
  await expect(page.locator('.notice').first()).toContainText('is ready');
  for (let i = 1; i < boxes.length; i++) expect(boxes[i][0]).toBeGreaterThanOrEqual(boxes[i - 1][1]);
  expect(boxes[0][0]).toBeGreaterThanOrEqual((await page.locator('.toolbar').boundingBox())!.height);
  // the shortcut goes to the newest, the arrows on, Escape closes it and the next one has the focus
  await page.keyboard.press('Control+8');
  await expect(card(page, 'is ready')).toBeFocused();
  await page.keyboard.press('ArrowDown');
  await page.keyboard.press('ArrowUp');
  await page.keyboard.press('Escape');
  await expect(card(page, 'is ready')).toHaveCount(0);
  await expect(page.locator('.notice:focus')).toHaveCount(1);
  // a swipe to the right closes, one to the left does not
  const c = page.locator('.notice').first();
  const b = (await c.boundingBox())!;
  const drag = async (dx: number) => { await page.mouse.move(b.x + 60, b.y + 12); await page.mouse.down(); await page.mouse.move(b.x + 60 + dx, b.y + 12, { steps: 6 }); await page.mouse.up(); };
  await drag(-120);
  await page.waitForTimeout(400);
  await expect(card(page, 'Little space')).toBeVisible();
  await drag(160);
  await expect(card(page, 'Little space')).toHaveCount(0);
  await expect(card(page, 'Cleaner cuts')).toBeVisible(); // now it is the only one
});

test('the bell keeps them, and Clear all empties it', async ({ page }) => {
  await several(page);
  const bell = page.getByRole('button', { name: /^Notices/ });
  await expect(bell).toHaveAccessibleName(/3 new/); // the suggestion that waits is there too
  await bell.click();
  const list = page.getByRole('dialog', { name: 'Notices' });
  await expect(list.getByRole('listitem')).toHaveCount(3);
  await expect(page.locator('.notice')).toHaveCount(0); // not twice
  await expect(bell).toHaveAccessibleName('Notices');
  await list.getByRole('button', { name: 'Clear all' }).click();
  await expect(list).toContainText('Nothing new.');
  await page.keyboard.press('Escape');
  await expect(list).toHaveCount(0);
  await expect(bell).toBeFocused();
});

test('a phone shows one at a time with large targets, below the bar', async ({ browser }) => {
  const ctx = await browser.newContext({ baseURL: test.info().project.use.baseURL, viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true, colorScheme: 'dark' });
  const page = await ctx.newPage();
  await set(page, 'readiness', { missing: [WORDS] });
  await set(page, 'room', { free: 2.1e9, low: true });
  await page.goto('#/take/sample-take/talking-head/run');
  await expect(page.locator('.notice')).toHaveCount(1);
  for (const b of await page.locator('.notice button').all()) expect((await b.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  const box = (await page.locator('.notice').boundingBox())!;
  expect(box.x).toBeGreaterThanOrEqual(0);
  expect(box.x + box.width).toBeLessThanOrEqual(390);
  await page.locator('.notice').getByRole('button').last().click();
  await expect(page.locator('.notice')).toHaveCount(1); // the next one takes the place
  await ctx.close();
});

test('hover holds a confirmation; with less motion nothing travels', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto('#/settings/appearance');
  await page.getByRole('radio', { name: 'Light' }).click();
  await page.goto('#/settings/advanced');
  await page.getByRole('button', { name: 'Reset appearance' }).click();
  const c = card(page, 'The appearance is back');
  await expect(c).toBeVisible();
  expect(await c.evaluate((e) => new DOMMatrix(getComputedStyle(e).transform).e)).toBe(0);
  await c.hover();
  await page.waitForTimeout(4600);
  await expect(c).toBeVisible();
  await page.mouse.move(5, 500);
  await expect(c).toHaveCount(0, { timeout: 6000 });
});

/** Text under 4.5:1 against what is behind it, controls without a name, and targets that are very small. */
const faults = (page: Page, where: string) => page.locator(where).evaluate((root) => {
  const rgb = (c: string) => { const cv = document.createElement('canvas').getContext('2d', { willReadFrequently: true })!; cv.fillStyle = c; cv.fillRect(0, 0, 1, 1); return [...cv.getImageData(0, 0, 1, 1).data]; };
  const light = (c: number[]) => c.slice(0, 3).map((v) => v / 255).map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)).reduce((n, v, i) => n + v * [0.2126, 0.7152, 0.0722][i], 0);
  const behind = (e: Element | null): number[] => { for (; e; e = e.parentElement) { const c = rgb(getComputedStyle(e).backgroundColor); if (c[3] > 250) return c; } return [255, 255, 255, 255]; };
  const out: string[] = [];
  for (const e of root.querySelectorAll<HTMLElement>('*')) {
    if (!e.checkVisibility()) continue;
    const own = [...e.childNodes].some((n) => n.nodeType === 3 && n.textContent!.trim());
    if (own && !e.closest(':disabled')) {
      const [a, b] = [light(rgb(getComputedStyle(e).color)), light(behind(e))].sort((x, y) => y - x);
      if ((a + 0.05) / (b + 0.05) < 4.5) out.push(`contrast ${((a + 0.05) / (b + 0.05)).toFixed(1)}: ${e.textContent!.trim().slice(0, 30)}`);
    }
    if (e.matches('button, a[href], [role="switch"], [role="progressbar"], progress')) {
      if (!(e.innerText.trim() || e.getAttribute('aria-label') || e.getAttribute('aria-labelledby'))) out.push(`no name: ${e.outerHTML.slice(0, 60)}`);
      const r = e.getBoundingClientRect();
      if (!e.matches('[role="progressbar"], progress, .switch') && (r.height < 20 || r.width < 20)) out.push(`small: ${e.outerHTML.slice(0, 60)}`);
    }
  }
  return out;
});

for (const scheme of ['dark', 'light'] as const) test(`accessible, ${scheme}`, async ({ page }) => {
  await page.emulateMedia({ colorScheme: scheme });
  const app = await several(page);
  await page.waitForTimeout(400);
  const check = async (where: string) => { await page.waitForTimeout(300); expect(await faults(page, where)).toEqual([]); }; // after the colours have moved
  await check('.notices');
  await page.getByRole('button', { name: /^Notices/ }).click();
  await check('.list');
  await page.keyboard.press('Escape');
  await page.goto('#/settings/updates');
  await app.tell(READY);
  await check('.settings');
  await page.goto('#/settings/notices');
  await check('.settings');
});

// ---- a card never lies on what a page is used with
/** The main controls a card covers now: what a person would hit at several points of each one. */
const covered = (page: Page, scrolled = false) => page.evaluate((scrolled) => {
  const names = /^(Keep|Kept|Reject|Rejected|Apply|Run|Review|Outputs|Start|Resume|Watch|Play|Pause|Sign off|Continue|Save as|Duplicate|Export|New project|Approve|Make storyboard|Send|Position)\b(?!:)/; // "Start: name" is the picture of a project
  const out: string[] = [];
  const parts = [...document.querySelectorAll<HTMLElement>('.ctrl, .tl, .phone-bar')];
  const controls = [...document.querySelectorAll<HTMLElement>('button, a[href], input, [role="tab"]')].filter((e) => !e.closest('.notices') && names.test(e.getAttribute('aria-label') ?? e.innerText.trim()));
  for (const e of [...parts, ...controls]) {
    const r = e.getBoundingClientRect();
    // in a phone's list that was scrolled there are only rows: the one that is picked stays free
    if (scrolled && e.closest('.dec:not(.current)')) continue;
    if (!r.width || !r.height || !e.checkVisibility({ opacityProperty: true })) continue;
    const at = [0.02, 0.25, 0.5, 0.75, 0.98];
    if (at.some((x) => at.some((y) => document.elementFromPoint(r.left + r.width * x, r.top + r.height * y)?.closest('.notice')))) out.push(e.getAttribute('aria-label') ?? (e.innerText.trim().slice(0, 30) || e.className));
  }
  return out;
}, scrolled);
const PAGES = ['#/', '#/new', '#/take/sample-take/talking-head/run', '#/take/sample-take/talking-head/review', '#/take/sample-take/talking-head/outputs', '#/take/sample-take/talking-head/storyboard', '#/hardware', '#/profiles', '#/settings/general'];
for (const [w, h] of [[1600, 1000], [1440, 900], [1100, 760], [820, 900], [390, 844], [360, 640]] as const) {
  test(`no card covers a main control, ${w} x ${h}`, async ({ browser }) => {
    const phone = w < 600;
    const ctx = await browser.newContext({ baseURL: test.info().project.use.baseURL, viewport: { width: w, height: h }, ...(phone ? { hasTouch: true, isMobile: true } : {}) });
    const page = await ctx.newPage();
    const app = await several(page);
    const go = (hash: string) => page.evaluate((h) => { location.hash = h; }, hash); // the same page, so the cards stay
    const look = async (where: string, scrolled = false) => {
      await page.waitForTimeout(450); // it looks for a place four times a second
      expect.soft(await covered(page, scrolled), where).toEqual([]);
      const b = (await page.locator('.notice').first().boundingBox())!;
      expect.soft(b.x >= 0 && b.y >= 0 && b.x + b.width <= w && b.y + b.height <= h && b.height > 60, `${where}: in the window, ${JSON.stringify(b)}`).toBe(true);
    };
    for (const where of PAGES) {
      await go(where);
      await look(where);
    }
    await go(PAGES[3]);
    // another decision moves the two buttons; what is said about the update changes the height of the card
    for (const i of [2, 6]) { await page.locator('.dec .body').nth(i).click(); await look(`decision ${i}`, phone); }
    for (const t of [{ phase: 'downloading', asked: true, done: 120e6, total: 340e6 }, { phase: 'failed', during: 'download', why: 'GitHub could not be reached.' }]) { await app.tell(t); await look(t.phase, phone); }
    if (w > 1100) { await page.getByRole('tab', { name: 'Agent' }).click(); await look('the agent'); }
    await ctx.close();
  });
}

test('the version is whole at the foot of the phone\'s navigation, however long the list is', async ({ browser }) => {
  for (const height of [844, 568]) {
    const ctx = await browser.newContext({ baseURL: test.info().project.use.baseURL, viewport: { width: 390, height }, hasTouch: true, isMobile: true });
    const page = await ctx.newPage();
    await page.goto('#/');
    await page.getByRole('button', { name: 'Open navigation' }).click();
    const v = page.getByRole('dialog', { name: 'Navigation' }).getByTestId('version');
    await expect(v).toBeInViewport({ ratio: 1 });
    await page.getByRole('dialog', { name: 'Navigation' }).getByRole('button', { name: 'Help' }).scrollIntoViewIfNeeded();
    await expect(v).toBeInViewport({ ratio: 1 });
    await ctx.close();
  }
});

test('the page about updates says it itself: no card over it, and the card is back after it', async ({ page }) => {
  const app = await shellBridge(page);
  await page.goto('#/');
  await app.tell(READY);
  await expect(card(page, 'is ready')).toBeVisible();
  await page.evaluate(() => { location.hash = '#/settings/updates'; });
  await expect(page.locator('.notice')).toHaveCount(0);
  await expect(page.locator('.settings')).toContainText('Rushes 0.5.0 is ready');
  await page.evaluate(() => { location.hash = '#/'; });
  await expect(card(page, 'is ready')).toBeVisible();
});

test('a card stands clear of the switches and buttons of the settings', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await several(page);
  for (const part of ['general', 'updates', 'notices']) {
    await page.evaluate((p) => { location.hash = `#/settings/${p}`; }, part);
    await expect(page.locator('.set-row').first()).toBeVisible();
    await page.waitForTimeout(450);
    await expect(page.locator('.notice').first()).toBeVisible();
    expect(await page.evaluate(() => {
      const cards = [...document.querySelectorAll('.notice')].map((e) => e.getBoundingClientRect());
      return [...document.querySelectorAll('.set-row > :last-child')].filter((e) => { const r = e.getBoundingClientRect(); return cards.some((c) => c.left < r.right && r.left < c.right && c.top < r.bottom && r.top < c.bottom); }).length;
    }), part).toBe(0);
  }
});

test('whatever goes on, the button says what the update waits for', async ({ page }) => {
  const app = await shellBridge(page);
  await page.goto('');
  await expect.poll(() => app.asked).toContain('hello');
  const kinds = { storyboard: 'the storyboard is made', upload: 'the files are here', feedback: 'your feedback is applied', download: 'the download finishes', device: 'the other device is done', other: 'this finishes' };
  try {
    for (const [kind, when] of Object.entries(kinds)) {
      await set(page, 'going', { work: [kind] });
      await app.tell({ phase: 'idle' });
      await app.tell(READY);
      await expect(card(page, 'is ready').getByRole('button', { name: `Update when ${when}` })).toBeVisible();
    }
    // it ends by itself: the button follows within seconds
    await set(page, 'going', { work: [] });
    await expect(card(page, 'is ready').getByRole('button', { name: 'Update and restart' })).toBeVisible();
  } finally { await set(page, 'going', { work: [] }); }
});

test('the presence question goes to the paired devices only', async ({ page }) => {
  const asked: string[] = [];
  page.on('request', (r) => { if (r.url().includes('/api/workers')) asked.push(new URL(r.url()).search); });
  await page.goto('');
  await expect.poll(() => asked.length).toBeGreaterThan(0);
  await page.waitForTimeout(500);
  expect(asked.every((q) => q.includes('only=paired'))).toBe(true);
});

test('a question of a paired device reaches the owner on another page, on a phone too, and goes when it is answered', async ({ page }) => {
  const post = (path: string, data: unknown) => page.request.post(path, { data, headers: { authorization: 'Bearer e2e' } });
  await page.setViewportSize({ width: 390, height: 844 });
  await post('/api/sharing', { on: true });
  try {
    await post('/api/sharing/code', {}); // the mock's other device pairs at once and asks for a part
    await page.goto('#/settings');
    const c = card(page, 'Example laptop asks for missing parts');
    await expect(c).toBeVisible();
    await expect(c).toContainText('224 MB');
    await c.getByRole('button', { name: 'Open Hardware' }).click();
    await expect(page).toHaveURL(/#\/hardware$/);
    await page.getByTestId('sharing').getByRole('button', { name: 'Allow', exact: true }).click();
    await expect(page.getByTestId('sharing').getByLabel('Adding parts')).toBeVisible();
    await page.reload();
    await page.waitForTimeout(800);
    await expect(c).toHaveCount(0);
    await page.getByTestId('sharing').getByRole('button', { name: 'Stop', exact: true }).click(); // the owner may end it
    await expect(page.getByTestId('sharing').getByLabel('Adding parts')).toHaveCount(0);
  } finally { await post('/api/sharing', { on: false }); }
});
