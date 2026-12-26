import { expect, test, type Page } from '@playwright/test';

// The desktop shell loads this same build and announces itself with one global before the page's scripts run. These
// tests stand in for the shell: they record what the page tells it and call what it would call.

interface Item { id: string; title: string; keys?: string; accelerator?: string; enabled: boolean }
interface Menu { menu: string; items: Item[] }
interface Seen { menus: Menu[][]; themes: [string, string][]; window: string[] }
type Stand = Window & { __seen: Seen; __run?: (id: string) => void; __tell?: (s: { maximized?: boolean; fullscreen?: boolean }) => void };

const stand = (page: Page, opts: { captions?: boolean; material?: 'vibrancy' | 'mica' } = {}) =>
  page.addInitScript((o) => {
    const w = window as unknown as Stand & { __RUSHES_SHELL__: object };
    const seen: Seen = { menus: [], themes: [], window: [] };
    w.__seen = seen;
    w.__RUSHES_SHELL__ = {
      overlayTitleBar: true, captionButtons: !!o.captions, material: o.material,
      setMenus: (m: Menu[]) => seen.menus.push(m),
      setTheme: (t: string, bg: string) => seen.themes.push([t, bg]),
      onCommand: (run: (id: string) => void) => (w.__run = run),
      onWindowState: (tell: (s: object) => void) => (w.__tell = tell),
      minimize: () => seen.window.push('minimize'), toggleMaximize: () => seen.window.push('maximize'), close: () => seen.window.push('close'),
    };
  }, opts);
const home = async (page: Page) => {
  await page.goto('');
  await expect(page.locator('article[data-take]').first()).toBeVisible();
};
const menus = (page: Page) => page.evaluate(() => (window as unknown as Stand).__seen.menus.at(-1) ?? []);
const item = async (page: Page, id: string) => (await menus(page)).flatMap((m) => m.items.map((i) => ({ ...i, menu: m.menu }))).find((i) => i.id === id);
const bg = (page: Page, selector: string) => page.locator(selector).first().evaluate((el) => getComputedStyle(el).backgroundColor);

test('the native menu bar is the command registry, and a menu item runs its command', async ({ page }) => {
  await stand(page);
  await home(page);
  expect((await menus(page)).map((m) => m.menu)).toEqual(expect.arrayContaining(['File', 'View', 'Window', 'Help']));
  expect(await item(page, 'project.new')).toMatchObject({ menu: 'File', title: 'New project', keys: 'Mod+N', accelerator: 'CmdOrCtrl+N', enabled: true });
  expect(await item(page, 'view.sidebar')).toMatchObject({ menu: 'View', accelerator: 'CmdOrCtrl+\\' });
  // a bare key stays the page's: as a menu accelerator it would take typing away from every field
  expect((await item(page, 'help.shortcuts'))?.accelerator).toBeUndefined();
  // what cannot run now is in the menu, not enabled
  const themes = await Promise.all(['theme.system', 'theme.dark', 'theme.light'].map((id) => item(page, id)));
  expect(themes.filter((t) => t && !t.enabled)).toHaveLength(1);

  await page.evaluate(() => (window as unknown as Stand).__run!('nav.hardware'));
  await expect(page).toHaveURL(/#\/hardware$/);
  // the menus follow the screen: the Hardware screen's commands are in them now
  await expect.poll(async () => (await item(page, 'panel.inspector'))?.menu).toBe('View');
  // an id the registry does not know does nothing
  await page.evaluate(() => (window as unknown as Stand).__run!('no.such.command'));
  await expect(page).toHaveURL(/#\/hardware$/);
});

test('a key the page answered is not run a second time by the menu’s accelerator', async ({ page }) => {
  await stand(page);
  await home(page);
  const rail = page.getByRole('complementary', { name: 'Sidebar' });
  const before = await rail.evaluate((el) => el.classList.contains('rail'));
  // the shell reports the accelerator of the same key press at once: the sidebar toggles once, not twice
  await page.evaluate(() => {
    window.dispatchEvent(new KeyboardEvent('keydown', { key: '\\', code: 'Backslash', ctrlKey: !/mac/i.test(navigator.userAgent), metaKey: /mac/i.test(navigator.userAgent), bubbles: true }));
    (window as unknown as Stand).__run!('view.sidebar');
  });
  await expect.poll(() => rail.evaluate((el) => el.classList.contains('rail'))).toBe(!before);
  // later, the menu item itself works
  await page.waitForTimeout(200);
  await page.evaluate(() => (window as unknown as Stand).__run!('view.sidebar'));
  await expect.poll(() => rail.evaluate((el) => el.classList.contains('rail'))).toBe(before);
});

test('the native window background follows the theme on screen', async ({ page }) => {
  await page.emulateMedia({ colorScheme: 'dark' });
  await stand(page);
  await page.goto('#/settings/appearance');
  const last = () => page.evaluate(() => (window as unknown as Stand).__seen.themes.at(-1));
  const ground = () => page.evaluate(() => getComputedStyle(document.documentElement).getPropertyValue('--c-bg').trim().toLowerCase());
  await expect.poll(async () => (await last())?.[0]).toBe('dark');
  expect((await last())![1].toLowerCase()).toBe(await ground());
  await page.getByRole('radio', { name: /Light/ }).click();
  await expect.poll(async () => (await last())?.[0]).toBe('light');
  expect((await last())![1].toLowerCase()).toBe(await ground());
  // "System" follows the OS, and the shell hears of it when the OS changes
  await page.getByRole('radio', { name: /System/ }).click();
  await expect.poll(async () => (await last())?.[0]).toBe('dark');
  await page.emulateMedia({ colorScheme: 'light' });
  await expect.poll(async () => (await last())?.[0]).toBe('light');
});

test('a title bar the page draws: three caption buttons, flush with the corner, that call the shell', async ({ page }) => {
  await stand(page, { captions: true, material: 'mica' });
  await home(page);
  expect(await page.evaluate(() => ({ ...document.documentElement.dataset }))).toMatchObject({ chrome: 'native', captions: 'page', material: 'mica' });
  const group = page.getByRole('group', { name: 'Window' });
  await expect(group.getByRole('button')).toHaveCount(3);
  const boxes = await group.getByRole('button').evaluateAll((els) => els.map((e) => { const r = e.getBoundingClientRect(); return { w: r.width, h: r.height, top: r.top, right: innerWidth - r.right, tab: (e as HTMLElement).tabIndex }; }));
  expect(boxes.map((b) => [b.w, b.h, b.top, b.tab])).toEqual([[46, 32, 0, -1], [46, 32, 0, -1], [46, 32, 0, -1]]);
  expect(boxes[2].right).toBe(0);
  // the toolbar's own buttons end before them
  const end = await page.locator('header.toolbar .trail').evaluate((el) => innerWidth - el.getBoundingClientRect().right);
  expect(end).toBeGreaterThanOrEqual(138);
  await group.getByRole('button', { name: 'Minimise' }).click();
  await group.getByRole('button', { name: 'Maximise' }).click();
  expect(await page.evaluate(() => (window as unknown as Stand).__seen.window)).toEqual(['minimize', 'maximize']);
  // the shell says the window is maximised: the middle button restores
  await page.evaluate(() => (window as unknown as Stand).__tell!({ maximized: true }));
  await expect(group.getByRole('button', { name: 'Restore' })).toBeVisible();
  await expect(page.locator('html')).toHaveAttribute('data-maximized', '');
  await page.evaluate(() => (window as unknown as Stand).__tell!({ maximized: false }));
  await expect(group.getByRole('button', { name: 'Maximise' })).toBeVisible();
  // close turns the system's red under the pointer, and stays reachable over a dialog
  await page.keyboard.press('Control+k');
  await expect(page.getByRole('dialog', { name: 'Command palette' })).toBeVisible();
  await group.getByRole('button', { name: 'Close' }).hover();
  await expect.poll(() => group.getByRole('button', { name: 'Close' }).evaluate((el) => getComputedStyle(el).backgroundColor)).toBe('rgb(196, 43, 28)');
  await group.getByRole('button', { name: 'Close' }).click();
  expect(await page.evaluate(() => (window as unknown as Stand).__seen.window.at(-1))).toBe('close');
  // Mica shows through the sidebar and the toolbar; the panes stay opaque
  expect(await bg(page, 'aside.sidebar')).toBe('rgba(0, 0, 0, 0)');
  expect(await bg(page, 'header.toolbar')).toBe('rgba(0, 0, 0, 0)');
  expect(await bg(page, '.app > .col')).not.toBe('rgba(0, 0, 0, 0)');
});

test.describe('macOS', () => {
  test.use({ userAgent: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko)', viewport: { width: 1440, height: 900 } });

  test('the window buttons have their room over the sidebar, also when it is a rail', async ({ page }) => {
    await stand(page, { material: 'vibrancy' });
    await home(page);
    expect(await page.evaluate(() => ({ ...document.documentElement.dataset }))).toMatchObject({ os: 'mac', chrome: 'native', titlebar: 'overlay', material: 'vibrancy' });
    // the sidebar's first row is the title bar: it drags the window and shows no brand under the buttons
    await expect(page.locator('aside.sidebar .head')).toHaveAttribute('data-tauri-drag-region', '');
    await expect(page.locator('aside.sidebar .brand')).toBeHidden();
    await expect(page.getByRole('group', { name: 'Window' })).toHaveCount(0);
    const lead = () => page.locator('header.toolbar .lead').evaluate((el) => el.getBoundingClientRect().left);
    expect(await lead()).toBeGreaterThanOrEqual(232);
    // as a rail the sidebar is 52 px wide and the buttons reach 68 px: the toolbar starts after them
    await page.getByRole('button', { name: 'Hide the sidebar' }).click();
    await expect(page.locator('aside.sidebar')).toHaveClass(/rail/);
    await expect.poll(lead).toBeGreaterThanOrEqual(76);
    // full screen has no window buttons, so no room is kept
    await page.evaluate(() => (window as unknown as Stand).__tell!({ fullscreen: true }));
    await expect.poll(lead).toBeLessThan(76);
    await page.evaluate(() => (window as unknown as Stand).__tell!({ fullscreen: false }));
    // vibrancy shows through the sidebar only
    expect(await bg(page, 'aside.sidebar')).toBe('rgba(0, 0, 0, 0)');
    expect(await bg(page, 'header.toolbar')).not.toBe('rgba(0, 0, 0, 0)');
    await page.getByRole('button', { name: 'Show the sidebar' }).click();
  });
});

test('a browser tab has none of it', async ({ page }) => {
  await home(page);
  const data = await page.evaluate(() => ({ ...document.documentElement.dataset }));
  expect(data.chrome).toBe('browser');
  for (const key of ['titlebar', 'captions', 'material', 'maximized']) expect(data[key]).toBeUndefined();
  await expect(page.getByRole('group', { name: 'Window' })).toHaveCount(0);
  await expect(page.locator('[data-tauri-drag-region]')).toHaveCount(0);
  expect(await bg(page, 'aside.sidebar')).not.toBe('rgba(0, 0, 0, 0)');
});

// The desktop app as it is (desktop/, docs/desktop.md): a Tauri window with its own native title bar and menus, that
// gives the page no hooks. It is a native window, and otherwise the page is the browser's.
test('the desktop app: recognised, with the system title bar dragging the window, and nothing else changed', async ({ page }) => {
  await page.addInitScript(() => ((window as unknown as { __TAURI_INTERNALS__: object }).__TAURI_INTERNALS__ = {}));
  await home(page);
  const data = await page.evaluate(() => ({ ...document.documentElement.dataset }));
  expect(data.chrome).toBe('native');
  for (const key of ['titlebar', 'captions', 'material', 'maximized']) expect(data[key]).toBeUndefined();
  await expect(page.locator('[data-tauri-drag-region]')).toHaveCount(0);
  await expect(page.getByRole('group', { name: 'Window' })).toHaveCount(0);
  await expect(page.locator('aside.sidebar .brand')).toBeVisible();
  // the routes its native menus and dropped files open
  for (const [route, view] of [['#/new', 'New project'], ['#/settings', 'Settings'], ['#/', 'Projects']] as const) {
    await page.goto(route);
    await expect(page.locator('header.toolbar')).toContainText(view);
  }
});
