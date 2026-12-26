import { lay } from './world';
import { expect, test, type Page } from '@playwright/test';
import { drawn } from './util';

// The keyboard focus never falls to the top of the page: a dialog gives it back to what opened it, a row that is gone to
// the next one, and when nothing is left it is in the page.
const RUN = { stage: 'publish', progress: 1, running: false, master: true, storyboard: true, updated: 1_760_000_000, stages: { done: 1, total: 1 }, title: null };
const take = (id: string) => ({ take: id, videos: [`${id}.mp4`], profiles: ['talking-head'], runs: [{ ...RUN, profile: 'talking-head', run_id: `r-${id}` }] });
const focused = (page: Page) => page.evaluate(() => { const e = document.activeElement as HTMLElement; return e === document.body ? 'body' : e.getAttribute('aria-label') ?? (e.innerText?.trim().split('\n')[0] || e.id || e.tagName); });

/** Three projects that can be renamed and deleted, whatever the mock has. */
async function three(page: Page) {
  let takes = ['alpha', 'beta', 'gamma'].map(take);
  await page.route(/\/api\/takes(\?|$)/, (route) => route.fulfill({ json: { ok: true, command: 'serve', data: takes, error: null, warnings: [] } }));
  await page.route(/\/api\/takes\/\w+\/delete$/, async (route) => {
    const name = new URL(route.request().url()).pathname.split('/').at(-2)!;
    const dry = route.request().postDataJSON().dry_run === true;
    if (!dry) takes = takes.filter((t) => t.take !== name);
    await route.fulfill({ json: { ok: true, command: 'serve', data: { take: name, projects: [{ profile: 'talking-head', name, bytes: 5e6, trash_id: 't' }], bytes: 5e6, dry_run: dry, permanent: false, hidden: false }, error: null, warnings: [] } });
  });
  await page.goto('#/');
  await expect(page.locator('article[data-take]')).toHaveCount(3);
}
const menu = async (page: Page, name: string, item: RegExp) => {
  await page.getByRole('button', { name: `More for ${name}` }).focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('menuitem').first()).toBeFocused();
  await page.getByRole('menuitem', { name: item }).press('Enter');
};

for (const layout of ['grid', 'list']) test(`renaming and deleting a project from its menu, ${layout}`, async ({ page }) => {
  await page.addInitScript((l) => localStorage.setItem('rushes.home.layout', l), layout);
  await three(page);
  // rename, by Escape and by Save
  await menu(page, 'beta', /^Rename/);
  await expect(page.getByRole('dialog', { name: 'Rename project' }).getByRole('textbox')).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('button', { name: 'More for beta' })).toBeFocused();
  // delete: the next project, then the one before, then the page
  for (const [gone, next] of [['beta', 'gamma'], ['gamma', 'alpha']]) {
    await menu(page, gone, /^Delete/);
    await page.getByRole('alertdialog').getByRole('button', { name: 'Delete project' }).press('Enter');
    await expect(page.locator(`article[data-take="${gone}"]`)).toHaveCount(0);
    await expect(page.getByRole('button', { name: `More for ${next}` })).toBeFocused();
  }
  await menu(page, 'alpha', /^Delete/);
  await page.getByRole('alertdialog').getByRole('button', { name: 'Delete project' }).press('Enter');
  await expect(page.locator('article[data-take]')).toHaveCount(0);
  await expect(page.locator('main')).toBeFocused();
});

test('renaming saves and keeps the place, also from the page of a project', async ({ page }) => {
  await page.goto('#/take/sample-take/talking-head/run');
  const more = page.getByRole('button', { name: 'More: cancel run, output folder, shortcuts' });
  await expect(page.locator('header.toolbar .cur')).toHaveAccessibleName(/, Ready\./); // the project is known
  await more.focus();
  await page.keyboard.press('Enter');
  await page.getByRole('menuitem', { name: 'Rename project' }).press('Enter');
  await page.getByRole('textbox', { name: 'Name' }).fill('Another name');
  await page.keyboard.press('Enter');
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(more).toBeFocused();
});

test('the "?" window gives the focus back, also when it was opened with the key', async ({ page }) => {
  await page.goto('#/');
  await drawn(page);
  const sheet = page.getByRole('dialog', { name: 'Keyboard shortcuts' });
  // nothing had the focus: the page itself gets it
  await page.keyboard.press('?');
  await expect(sheet).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(sheet).toHaveCount(0);
  await expect(page.locator('main')).toBeFocused();
  // a button had it
  const open = page.getByRole('button', { name: 'Open', exact: true }).first();
  await open.focus();
  await page.keyboard.press('?');
  await expect(sheet).toBeFocused();
  await page.keyboard.press('Tab');
  await page.keyboard.press('Tab');
  await expect(sheet.getByRole('button', { name: 'Close' })).toBeFocused(); // it does not leave the window
  await page.keyboard.press('Enter');
  await expect(open).toBeFocused();
  // opened by its own button
  const button = page.locator('.sidebar [data-command="help.shortcuts"]');
  await button.press('Enter');
  await expect(sheet).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(button).toBeFocused();
});

test('duplicating a style goes to its row, and discarding it back to the one it came from', async ({ page }) => {
  await page.goto('#/profiles/talking-head');
  await page.getByRole('button', { name: 'Duplicate to edit' }).press('Enter');
  await expect(page.getByRole('button', { name: 'Save as…' })).toBeVisible();
  await expect(page.locator('.prow.on .pick')).toBeFocused();
  await expect(page.locator('.prow.on')).toContainText('Not saved');
  // the window that saves it gives the focus back
  await page.getByRole('button', { name: 'Save as…' }).press('Enter');
  await expect(page.getByRole('dialog')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('button', { name: 'Save as…' })).toBeFocused();
  await page.getByRole('button', { name: 'Discard' }).press('Enter');
  await expect(page.locator('.prow.on .pick')).toBeFocused();
  await expect(page.locator('.prow.on')).toContainText('Talking head');
  // a phone has one field instead of the list
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole('button', { name: 'Duplicate to edit' }).press('Enter');
  await expect(page.getByRole('button', { name: 'Save as…' })).toBeVisible();
  await expect(page.locator('main')).toBeFocused();
});

test('the picture at full size and the palette give it back', async ({ page }) => {
  await page.goto('#/take/sample-take/talking-head/outputs');
  await page.locator('[data-output]', { hasText: 'Contact sheet' }).click();
  const single = page.getByRole('button', { name: 'Peek: Contact sheet at full size' });
  await single.press('Enter');
  await expect(page.getByRole('dialog', { name: /^Peek/ })).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(single).toBeFocused();
  await page.reload();
  await expect(page.locator('.orow').first()).toBeVisible();
  await page.keyboard.press('Control+k');
  await expect(page.getByRole('combobox')).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog', { name: 'Command palette' })).toHaveCount(0);
  await expect.poll(() => focused(page)).not.toBe('body');
});

test('"Skip to content" is the first Tab stop on every page and lands in the page', async ({ page }) => {
  const P = '#/take/sample-take/talking-head';
  for (const hash of ['#/', '#/new', '#/profiles', '#/styles', '#/hardware', '#/settings/general', `${P}/run`, `${P}/review`, `${P}/outputs`, `${P}/storyboard`]) {
    await page.goto('about:blank');
    if (hash.endsWith('storyboard')) await lay(page, { board: 'made' });
    await page.goto(hash);
    await drawn(page);
    if (hash.endsWith('storyboard')) await expect(page.locator('.board')).toBeVisible();
    await expect(page.locator('.toolbar')).toBeVisible();
    await page.waitForTimeout(300);
    const skip = page.getByRole('link', { name: 'Skip to content' });
    // the page for a new project starts in its name: there the link is the stop before everything else
    if (hash === '#/new') { await skip.focus(); expect(await page.evaluate(() => document.querySelector('a[href], button, input') === document.activeElement)).toBe(true); }
    else await page.keyboard.press('Tab');
    await expect(skip, hash).toBeFocused();
    expect((await skip.boundingBox())!.x).toBeGreaterThanOrEqual(0);
    const url = page.url();
    await page.keyboard.press('Enter');
    expect(page.url()).toBe(url);
    const inside = () => page.evaluate(() => { const e = document.activeElement!; return !!e.closest('#content') && e !== document.body && !e.closest('.toolbar, .sidebar'); });
    expect(await inside(), hash).toBe(true);
    await page.keyboard.press('Tab');
    expect(await inside(), `${hash}: the next stop`).toBe(true);
  }
});

test('one key alone never opens a new project', async ({ page }) => {
  for (const hash of ['#/', '#/take/sample-take/talking-head/run']) {
    await page.goto(hash);
    await drawn(page);
    await page.waitForTimeout(300);
    const url = page.url();
    await page.keyboard.press('n');
    await page.waitForTimeout(150);
    expect(page.url()).toBe(url);
  }
  await page.keyboard.press('Control+n');
  await expect(page).toHaveURL(/#\/new$/);
});
