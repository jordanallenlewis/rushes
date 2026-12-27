import { expect, test, type Page } from '@playwright/test';
import { THEMES } from '../../src/lib/tokens';

// The facelift's acceptance checks that need a browser: the theme, the command palette and the motion of popovers (each
// later step of the facelift adds its own checks here).

const rgb = (hex: string) => `rgb(${[1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)).join(', ')})`;
const BG = { dark: rgb(THEMES.dark.bg), light: rgb(THEMES.light.bg) };
const pageBg = (page: Page) => page.evaluate(() => getComputedStyle(document.documentElement).backgroundColor);

test.describe('theme', () => {
  for (const scheme of ['dark', 'light'] as const) {
    test(`with no setting the theme follows the system: ${scheme}`, async ({ page }) => {
      await page.emulateMedia({ colorScheme: scheme });
      await page.goto('');
      await expect(page.locator('article[data-take]').first()).toBeVisible();
      expect(await pageBg(page)).toBe(BG[scheme]);
      expect(await page.evaluate(() => document.documentElement.hasAttribute('data-theme'))).toBe(false);
      expect(await page.evaluate(() => getComputedStyle(document.body).color)).toBe(rgb(THEMES[scheme].text));
    });
  }

  test('System follows the OS switching while the page is open', async ({ page }) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await page.goto('');
    expect(await pageBg(page)).toBe(BG.dark);
    await page.emulateMedia({ colorScheme: 'light' });
    await expect.poll(() => pageBg(page)).toBe(BG.light);
  });

  test('the theme setting applies at once, with the keyboard too, and is kept', async ({ page }) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await page.goto('#/settings/appearance');
    const group = page.getByRole('radiogroup', { name: 'Theme' });
    await expect(group.getByRole('radio', { name: 'System' })).toBeChecked();
    // under 100 ms, no reload: the click handler has set the attribute before it returns
    const took = await page.evaluate(() => {
      const light = [...document.querySelectorAll<HTMLElement>('[role="radiogroup"][aria-labelledby="ap-theme"] [role="radio"]')].find((b) => b.textContent === 'Light')!;
      const t0 = performance.now();
      light.click();
      const bg = getComputedStyle(document.documentElement).backgroundColor;
      return { ms: performance.now() - t0, bg };
    });
    expect(took.bg).toBe(BG.light);
    expect(took.ms).toBeLessThan(100);
    await page.reload();
    await expect(group.getByRole('radio', { name: 'Light' })).toBeChecked();
    expect(await pageBg(page)).toBe(BG.light);
    // arrow keys move the choice: Light -> System -> Dark
    await group.getByRole('radio', { name: 'Light' }).focus();
    await page.keyboard.press('ArrowRight');
    await expect(group.getByRole('radio', { name: 'System' })).toBeFocused();
    await page.keyboard.press('ArrowRight');
    await expect(group.getByRole('radio', { name: 'Dark' })).toBeChecked();
    expect(await pageBg(page)).toBe(BG.dark);
    await page.emulateMedia({ colorScheme: 'light' });
    expect(await pageBg(page)).toBe(BG.dark); // an explicit choice wins over the OS
  });

  test('a chosen theme never flashes the other one while the page loads', async ({ page }) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await page.goto('');
    await page.evaluate(() => localStorage.setItem('rushes.theme', 'light'));
    // every frame from the first one: the colour the window is painted with
    await page.addInitScript(() => {
      const seen: string[] = [];
      (window as unknown as { __bg: string[] }).__bg = seen;
      const sample = () => {
        if (document.documentElement) seen.push(getComputedStyle(document.documentElement).backgroundColor);
        if (seen.length < 600) requestAnimationFrame(sample);
      };
      requestAnimationFrame(sample);
    });
    await page.reload();
    await expect(page.locator('article[data-take]').first()).toBeVisible();
    const seen = await page.evaluate(() => (window as unknown as { __bg: string[] }).__bg);
    expect(seen.length).toBeGreaterThan(0);
    expect(seen.filter((c) => c !== BG.light)).toEqual([]);
  });

  test('the page is themed before the app script runs: the stylesheet and theme.js alone', async ({ page }) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await page.goto('');
    await page.evaluate(() => localStorage.setItem('rushes.theme', 'light'));
    await page.route('**/assets/*.js', (route) => route.abort());
    await page.reload();
    expect(await page.evaluate(() => document.getElementById('app')!.childElementCount)).toBe(0); // the app did not start
    expect(await page.evaluate(() => document.documentElement.dataset.theme)).toBe('light');
    expect(await pageBg(page)).toBe(BG.light);
    await page.evaluate(() => localStorage.removeItem('rushes.theme'));
    await page.reload();
    expect(await pageBg(page)).toBe(BG.dark); // no setting: the system's, still with no app script
  });

  test('higher contrast and comfortable density are one switch each', async ({ page }) => {
    await page.goto('#/settings/appearance');
    const line = () => page.evaluate(() => getComputedStyle(document.documentElement).getPropertyValue('--c-line').trim());
    const before = await line();
    await page.getByRole('switch', { name: 'Higher contrast' }).click();
    expect(await line()).not.toBe(before);
    await page.getByRole('switch', { name: 'Higher contrast' }).click();
    expect(await line()).toBe(before);
    const size = () => page.evaluate(() => getComputedStyle(document.body).fontSize);
    expect(await size()).toBe('13px');
    await page.getByRole('radio', { name: 'Comfortable' }).click();
    expect(await size()).toBe('14px');
    await page.getByRole('radio', { name: 'Compact' }).click();
    expect(await size()).toBe('13px');
  });
});

const palette = (page: Page) => page.getByRole('dialog', { name: 'Command palette' });
const field = (page: Page) => page.getByRole('combobox', { name: 'Command' });
const rows = (page: Page) => palette(page).getByRole('option');
const decisions = (page: Page) => page.getByRole('region', { name: 'Decisions', exact: true });
const home = async (page: Page) => {
  await page.goto('');
  await expect(page.locator('article[data-take]').first()).toBeVisible();
};
const review = async (page: Page) => {
  await page.goto('#/take/sample-take/talking-head/review');
  await expect(decisions(page).locator('li.dec').first()).toBeVisible();
};

test.describe('command palette', () => {
  test('Ctrl+K opens it with the focus in its field; Ctrl+K or Escape closes it and the focus goes back', async ({ page }) => {
    await home(page);
    const card = page.locator('article[data-take] button').first();
    await card.focus();
    await page.keyboard.press('Control+k');
    await expect(palette(page)).toBeVisible();
    await expect(field(page)).toBeFocused();
    await page.keyboard.press('Control+k');
    await expect(palette(page)).toBeHidden();
    await expect(card).toBeFocused();
    await page.keyboard.press('Control+k');
    await expect(field(page)).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(palette(page)).toBeHidden();
    await expect(card).toBeFocused();
  });

  test('typing filters, the arrows move, Enter runs the command', async ({ page }) => {
    await home(page);
    await page.keyboard.press('Control+k');
    expect(await rows(page).count()).toBeGreaterThan(8);
    await field(page).fill('theme');
    await expect(rows(page)).toHaveCount(2); // dark and light: "follow the system" is the setting now, so it is not offered
    await expect(rows(page).first()).toHaveAttribute('aria-selected', 'true');
    await page.keyboard.press('ArrowDown');
    await expect(rows(page).nth(1)).toHaveAttribute('aria-selected', 'true');
    await page.keyboard.press('ArrowDown'); // wraps
    await expect(rows(page).first()).toHaveAttribute('aria-selected', 'true');
    await field(page).fill('settings');
    await expect(rows(page).first()).toContainText('Settings');
    await expect(rows(page).first().locator('kbd')).toHaveText('Ctrl+,');
    await page.keyboard.press('Enter');
    await expect(palette(page)).toBeHidden();
    await expect(page).toHaveURL(/#\/settings$/);
    // the shortcut the row showed does the same
    await home(page);
    await page.keyboard.press('Control+,');
    await expect(page).toHaveURL(/#\/settings$/);
  });

  test('a command is found by another word for it, and the row says which', async ({ page }) => {
    await home(page);
    await page.keyboard.press('Control+k');
    await field(page).fill('preferences');
    await expect(rows(page).first()).toHaveText(/Settings \(preferences\)/);
    await field(page).fill('zzzz');
    await expect(rows(page)).toHaveCount(0);
    await expect(palette(page).getByRole('status')).toHaveText('Nothing matches “zzzz”.');
  });

  test('a theme command changes the theme and is then no longer offered', async ({ page }) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await home(page);
    await page.keyboard.press('Control+k');
    await field(page).fill('light mode');
    await expect(rows(page).first()).toHaveText(/Theme: light \(light mode\)/);
    await page.keyboard.press('Enter');
    expect(await pageBg(page)).toBe(BG.light);
    await page.keyboard.press('Control+k');
    await field(page).fill('theme');
    await expect(rows(page)).toHaveCount(2);
    await expect(rows(page).filter({ hasText: 'Theme: light' })).toHaveCount(0);
    await rows(page).filter({ hasText: 'Theme: follow the system' }).click();
    expect(await pageBg(page)).toBe(BG.dark);
    expect(await page.evaluate(() => document.documentElement.hasAttribute('data-theme'))).toBe(false); // System: no fixed theme
  });

  test('about seven rows show and the eighth is cut in half; rows are 36 px', async ({ page }) => {
    await home(page);
    await page.keyboard.press('Control+k');
    await expect(rows(page).first()).toBeVisible();
    await page.waitForTimeout(250); // the enter animation scales the box: measure it at rest
    const box = (await palette(page).boundingBox())!;
    expect(box.width).toBe(640);
    expect(Math.round(box.y)).toBe(180); // 18vh of the 1000 px window
    const m = await palette(page).getByRole('listbox').evaluate((ul) => {
      const list = ul.getBoundingClientRect();
      const lis = [...ul.querySelectorAll('li')].map((li) => li.getBoundingClientRect());
      return { h: lis[0].height, shown: lis.reduce((n, r) => n + Math.max(0, Math.min(r.bottom, list.bottom) - Math.max(r.top, list.top)) / r.height, 0) };
    });
    expect(m.h).toBe(36);
    expect(m.shown).toBeGreaterThanOrEqual(7.4);
    expect(m.shown).toBeLessThanOrEqual(7.6);
    // the selection stays in view at the far end
    await page.keyboard.press('ArrowUp');
    await expect(rows(page).last()).toHaveAttribute('aria-selected', 'true');
    await expect(rows(page).last()).toBeInViewport({ ratio: 1 });
  });

  test('# lists the projects and opens one; Ctrl+P starts there', async ({ page }) => {
    await page.goto('#/settings/appearance');
    await expect(page.getByRole('radiogroup', { name: 'Theme' })).toBeVisible();
    await page.keyboard.press('Control+p');
    await expect(field(page)).toHaveValue('#');
    await expect(rows(page).filter({ hasText: 'obs-take' })).toHaveCount(1);
    await field(page).pressSequentially('obs');
    await expect(rows(page)).toHaveCount(1);
    await page.keyboard.press('Enter');
    await expect(page).toHaveURL(/#\/(take\/obs-take\/|new\/obs-take)/);
  });

  test('@ on the Review screen jumps to a decision by its words', async ({ page }) => {
    await review(page);
    await page.keyboard.press('Control+k');
    await field(page).fill('@piece 2');
    await expect(rows(page).first()).toContainText('Piece 2');
    await page.keyboard.press('Enter');
    await expect(decisions(page).locator('li.dec[aria-current="true"]')).toContainText('Piece 2');
    // off the Review screen there are no decisions to list
    await home(page);
    await page.keyboard.press('Control+k');
    await field(page).fill('@');
    await expect(palette(page).getByRole('status')).toHaveText('Nothing to list here.');
  });

  test('? is help: its rows lead to the other modes and the shortcut sheet', async ({ page }) => {
    await home(page);
    await page.keyboard.press('Control+k');
    await field(page).fill('?');
    await rows(page).filter({ hasText: 'Jump to a project' }).click();
    await expect(field(page)).toHaveValue('#');
    await expect(field(page)).toBeFocused();
    await field(page).fill('?short');
    await page.keyboard.press('Enter');
    await expect(page.getByRole('dialog', { name: 'Keyboard shortcuts' })).toBeVisible();
  });

  test('the view that is open lists its commands first, and only those that can run now', async ({ page }) => {
    await review(page);
    await page.keyboard.press('Control+k');
    await expect(rows(page).first()).toHaveAttribute('data-command', /^review\./);
    const ids = () => rows(page).evaluateAll((els) => els.map((e) => e.getAttribute('data-command')));
    expect(await ids()).not.toContain('review.undo'); // nothing to undo yet
    expect(await ids()).not.toContain('palette.toggle');
    await page.keyboard.press('Escape');
    await decisions(page).locator('li.dec').first().getByRole('button', { name: /^Keep/ }).click();
    await expect(decisions(page)).toContainText('1 kept');
    await page.keyboard.press('Control+k');
    expect(await ids()).toContain('review.undo');
    await field(page).fill('undo');
    await page.keyboard.press('Enter');
    await expect(decisions(page)).toContainText('0 kept');
  });

  test('single keys typed in the palette are text, not shortcuts', async ({ page }) => {
    await home(page);
    await page.keyboard.press('Control+k');
    await page.keyboard.type('n?g');
    await expect(field(page)).toHaveValue('n?g');
    await expect(page).not.toHaveURL(/#\/new/);
    await expect(page.getByRole('dialog', { name: 'Keyboard shortcuts' })).toHaveCount(0);
  });

  for (const path of ['', '#/settings', '#/hardware', '#/profiles', '#/take/sample-take/talking-head/run', '#/take/sample-take/talking-head/review', '#/take/sample-take/talking-head/outputs']) {
    test(`every button that names a command has it in the registry: ${path || 'home'}`, async ({ page }) => {
      await page.goto(path);
      await expect(page.locator('#app button').first()).toBeVisible();
      // Review can keep streaming video while every command is already available.
      if (path.endsWith('/review')) await expect(page.locator('.viewer .ctrl')).toBeVisible();
      else await page.waitForLoadState('networkidle').catch(() => undefined);
      const named = await page.locator('#app [data-command]:visible:not([disabled], [aria-disabled="true"])').evaluateAll((els) => [...new Set(els.map((e) => e.getAttribute('data-command')!))]);
      await page.keyboard.press('Control+k');
      await expect(rows(page).first()).toBeVisible();
      const listed = await rows(page).evaluateAll((els) => els.map((e) => e.getAttribute('data-command')));
      // the shortcut sheet lists every command with a key, also the few the palette leaves out (its own toggle)
      await page.keyboard.press('Escape');
      await page.keyboard.press('Shift+?');
      const sheet = page.getByRole('dialog', { name: 'Keyboard shortcuts' });
      await expect(sheet).toBeVisible();
      listed.push(...(await sheet.locator('[data-command]').evaluateAll((els) => els.map((e) => e.getAttribute('data-command')))));
      expect(named.length).toBeGreaterThan(2);
      expect(named.filter((id) => !listed.includes(id))).toEqual([]);
    });
  }

  test('opening and filtering paint in under 50 ms', async ({ page }) => {
    await review(page);
    // the best of three: a busy machine can delay one frame; the work itself is what is measured
    const measure = () =>
      page.evaluate(async () => {
        const frame = () => new Promise<void>((r) => requestAnimationFrame(() => r()));
        const key = () => window.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, bubbles: true, cancelable: true }));
        let t0 = performance.now();
        key();
        await frame();
        const open = performance.now() - t0;
        const opened = !!document.querySelector('[role="dialog"][aria-label="Command palette"] [role="option"]');
        const input = document.querySelector<HTMLInputElement>('[role="combobox"]')!;
        const before = document.querySelectorAll('[role="option"]').length;
        t0 = performance.now();
        input.value = 'keep';
        input.dispatchEvent(new Event('input', { bubbles: true }));
        await frame();
        const filter = performance.now() - t0;
        const after = document.querySelectorAll('[role="option"]').length;
        key();
        return { open, filter, opened, before, after };
      });
    const runs = [];
    for (let i = 0; i < 3; i++) {
      runs.push(await measure());
      await expect(palette(page)).toHaveCount(0);
    }
    expect(runs.every((r) => r.opened && r.after < r.before && r.after > 0)).toBe(true);
    expect(Math.min(...runs.map((r) => r.open))).toBeLessThan(50);
    expect(Math.min(...runs.map((r) => r.filter))).toBeLessThan(50);
  });
});

// two frames on: a transition first holds its starting frame with a zero-length animation, then starts the real one
const box = async (page: Page, selector: string) => (await page.locator(selector).first().boundingBox())!;

test.describe('app shell', () => {
  test.use({ viewport: { width: 1920, height: 1080 } });

  test('the inverted L: sidebar 232, toolbar 44, inspector 320, status bar 28, and no website nav', async ({ page }) => {
    await review(page);
    const sidebar = await box(page, 'aside.sidebar');
    const toolbar = await box(page, 'header.toolbar');
    const inspector = await box(page, 'aside.inspector');
    const status = await box(page, 'footer.statusbar');
    expect(sidebar).toMatchObject({ x: 0, y: 0, width: 232, height: 1080 });
    expect(toolbar).toMatchObject({ x: 232, y: 0, width: 1920 - 232, height: 44 });
    expect(inspector.width).toBe(320);
    expect(inspector.x + inspector.width).toBe(1920);
    expect(inspector.y).toBe(44 + (await box(page, '.status-strip')).height);
    expect(status).toMatchObject({ x: 232, y: 1080 - 28, height: 28 });
    // one tonal step: the sidebar is the window's background, the content sits on the surface above it
    const fill = (sel: string) => page.locator(sel).first().evaluate((el) => getComputedStyle(el).backgroundColor);
    expect(await fill('aside.sidebar')).toBe(rgb(THEMES.dark.bg));
    expect(await fill('header.toolbar')).toBe(rgb(THEMES.dark.surface));
    // the old site-style header is gone; Docs lives under Help
    await expect(page.locator('header.toolbar').getByRole('link', { name: 'Docs' })).toHaveCount(0);
    await expect(page.locator('header.toolbar').getByRole('link', { name: 'Settings' })).toHaveCount(0);
    await page.getByRole('button', { name: 'Help', exact: true }).click();
    await expect(rows(page).filter({ hasText: 'Documentation' })).toHaveCount(1);
  });

  test('the toolbar: breadcrumbs lead back, the views are one segmented control, keys 1 2 3 switch', async ({ page }) => {
    await review(page);
    const bar = page.locator('header.toolbar');
    const tabs = bar.getByRole('tablist', { name: 'Views of this project' });
    await expect(tabs.getByRole('tab')).toHaveText(['Run', 'Review', 'Outputs']);
    await expect(tabs.getByRole('tab', { name: 'Review' })).toHaveAttribute('aria-selected', 'true');
    expect((await tabs.getByRole('tab', { name: 'Review' }).boundingBox())!.height).toBe(24); // inside the 28 px control
    expect((await tabs.boundingBox())!.height).toBe(28);
    // centred in the toolbar
    const t = (await tabs.boundingBox())!;
    const b = (await bar.boundingBox())!;
    expect(Math.abs(t.x + t.width / 2 - (b.x + b.width / 2))).toBeLessThanOrEqual(1);
    await page.keyboard.press('1');
    await expect(page).toHaveURL(/\/run$/);
    await expect(tabs.getByRole('tab', { name: 'Run' })).toHaveAttribute('aria-selected', 'true');
    await page.keyboard.press('3');
    await expect(page).toHaveURL(/\/outputs$/);
    await expect(bar.getByTestId('project-name')).toHaveText('Welcome to the sample take');
    await bar.getByRole('link', { name: 'Projects' }).click();
    await expect(page.locator('article[data-take]').first()).toBeVisible();
    await expect(bar.getByRole('tablist')).toHaveCount(0);
  });

  test('the sidebar folds to a 52 px rail with Ctrl+\\ and the choice is kept', async ({ page }) => {
    await home(page);
    expect((await box(page, 'aside.sidebar')).width).toBe(232);
    await page.keyboard.press('Control+\\');
    await expect.poll(async () => (await box(page, 'aside.sidebar')).width).toBe(52);
    await expect(page.locator('aside.sidebar').getByRole('link', { name: 'Projects', exact: true })).toBeVisible(); // icons stay, with names for a screen reader
    await page.reload();
    await expect(page.locator('article[data-take]').first()).toBeVisible();
    expect((await box(page, 'aside.sidebar')).width).toBe(52);
    await page.getByRole('button', { name: 'Show the sidebar' }).click();
    await expect.poll(async () => (await box(page, 'aside.sidebar')).width).toBe(232);
  });

  test('a narrow window gets the rail by itself; the toggle opens the sidebar for now', async ({ page }) => {
    await page.setViewportSize({ width: 1200, height: 900 });
    await home(page);
    expect((await box(page, 'aside.sidebar')).width).toBe(52);
    await page.getByRole('button', { name: 'Show the sidebar' }).click();
    await expect.poll(async () => (await box(page, 'aside.sidebar')).width).toBe(232);
    await page.setViewportSize({ width: 1920, height: 1080 });
    await expect.poll(async () => (await box(page, 'aside.sidebar')).width).toBe(232);
    expect(await page.evaluate(() => localStorage.getItem('rushes.sidebar'))).toBeNull(); // nothing was chosen for wide windows
  });

  test('the sidebar lists recent projects with their state and opens one', async ({ page }) => {
    await home(page);
    const recent = page.getByRole('list', { name: 'Recent projects' });
    await expect(recent.getByRole('link', { name: /obs-take/ })).toHaveCount(1); // other files add projects to the shared mock
    const sample = recent.getByRole('link', { name: /Welcome to the sample take/ });
    await expect(sample).toHaveAccessibleName(/, (Ready|Running|Needs review|Stopped|Part done)/);
    await sample.click();
    await expect(page).toHaveURL(/#\/take\/sample-take\/talking-head\/(run|review)$/);
    await expect(sample).toHaveAttribute('aria-current', 'page');
    // rows are 28 px with 13 px text
    const row = await sample.evaluate((el) => ({ h: el.getBoundingClientRect().height, fs: getComputedStyle(el).fontSize, radius: getComputedStyle(el).borderRadius }));
    expect(row).toEqual({ h: 28, fs: '13px', radius: '5px' });
  });

  test('the inspector closes with Ctrl+Alt+I, per view, and its width goes from 280 to 420', async ({ page }) => {
    await review(page);
    await expect(page.locator('aside.inspector')).toBeVisible();
    await page.keyboard.press('Control+Alt+i');
    await expect(page.locator('aside.inspector')).toBeHidden();
    await page.keyboard.press('1');
    await expect(page).toHaveURL(/\/run$/);
    await expect(page.locator('aside.inspector')).toBeVisible(); // the Run view keeps its own
    await page.keyboard.press('2');
    await expect(page.locator('aside.inspector')).toBeHidden();
    await page.reload();
    await expect(decisions(page).locator('li.dec').first()).toBeVisible();
    await expect(page.locator('aside.inspector')).toBeHidden();
    await page.getByRole('button', { name: 'Show the inspector' }).click();
    const edge = page.getByRole('separator', { name: 'Width of the inspector' });
    await edge.focus();
    await page.keyboard.press('Home');
    expect((await box(page, 'aside.inspector')).width).toBe(420);
    await page.keyboard.press('End');
    expect((await box(page, 'aside.inspector')).width).toBe(280);
    await page.keyboard.press('ArrowLeft');
    expect((await box(page, 'aside.inspector')).width).toBe(290);
    // dragging the edge: 100 px to the left would pass 420, so it stops there
    const e = (await edge.boundingBox())!;
    await page.mouse.move(e.x + e.width / 2, 400);
    await page.mouse.down();
    await page.mouse.move(e.x + e.width / 2 - 300, 400, { steps: 5 });
    await page.mouse.up();
    expect((await box(page, 'aside.inspector')).width).toBe(420);
    await edge.dblclick();
    expect((await box(page, 'aside.inspector')).width).toBe(320);
  });

  test('the run line says what the project is doing and the footer gives up to three shortcuts', async ({ page }) => {
    await review(page);
    const bar = page.locator('footer.statusbar');
    await expect(page.locator('.status-strip h1')).toHaveText(/Ready|Running|Stopped|Waiting for you|Paused/);
    await expect(bar.getByRole('list', { name: 'Shortcuts' }).getByRole('listitem')).toHaveText(['SpacePlay', 'AKeep', 'RReject']);
    await page.keyboard.press('1');
    await expect(bar.getByRole('list', { name: 'Shortcuts' }).getByRole('listitem').first()).toHaveText('SpacePreview');
    expect(await bar.getByRole('listitem').count()).toBeLessThanOrEqual(3);
    await home(page);
    await expect(bar).toHaveCount(0); // no shortcuts or message on this page
    // nothing in the status bar is the only way to do something: it has no controls at all
    await expect(bar.locator('button, a, input, select')).toHaveCount(0);
  });

  test('Tasks at the foot of the sidebar opens the runs that are going', async ({ page }) => {
    await home(page);
    const tasks = page.getByRole('button', { name: /^Tasks/ });
    await tasks.click();
    const pop = page.getByRole('dialog', { name: 'Background tasks' });
    await expect(pop).toBeVisible();
    await expect(pop).toContainText(/Nothing is running|Running|Finished today/);
    await page.keyboard.press('Escape');
    await expect(pop).toBeHidden();
    await expect(tasks).toBeFocused();
  });

  test('the page says where it runs: the platform, a browser tab, and whether its window has the focus', async ({ page }) => {
    await home(page);
    const data = await page.evaluate(() => ({ ...document.documentElement.dataset }));
    expect(data.os).toMatch(/^(mac|windows|linux)$/);
    expect(data.chrome).toBe('browser');
    // a desktop shell announces itself before the page's scripts run; nothing else in the UI asks about a window
    await page.addInitScript(() => ((window as unknown as { __RUSHES_SHELL__: object }).__RUSHES_SHELL__ = { overlayTitleBar: true }));
    await page.reload();
    await expect(page.locator('article[data-take]').first()).toBeVisible();
    expect(await page.evaluate(() => ({ chrome: document.documentElement.dataset.chrome, titlebar: document.documentElement.dataset.titlebar }))).toEqual({ chrome: 'native', titlebar: 'overlay' });
    expect(await page.locator('header.toolbar').getAttribute('data-tauri-drag-region')).toBe('');
  });
});

const durations = (page: Page, selector: string) =>
  page.evaluate(async (sel) => {
    for (let i = 0; i < 2; i++) await new Promise<void>((r) => requestAnimationFrame(() => r()));
    const el = document.querySelector(sel);
    return el ? el.getAnimations().map((a) => Number(a.effect!.getComputedTiming().duration)) : null;
  }, selector);
interface Key { key: string; ctrlKey?: boolean; shiftKey?: boolean }
const keydown = (page: Page, init: Key) =>
  page.evaluate((i) => void (document.activeElement ?? document.body).dispatchEvent(new KeyboardEvent('keydown', { bubbles: true, cancelable: true, ...i })), init);

test.describe('review', () => {
  test.use({ viewport: { width: 1920, height: 1080 } });

  test('the viewer is at least 960 px wide beside the inspector and 1240 px without it', async ({ page }) => {
    await review(page);
    const stage = page.locator('.stage');
    await expect(page.getByRole('complementary', { name: 'Run assistant' })).toBeVisible();
    expect((await stage.boundingBox())!.width).toBeGreaterThanOrEqual(960);
    expect((await decisions(page).boundingBox())!.width).toBe(360);
    await page.keyboard.press('Control+Alt+i');
    await expect(page.getByRole('complementary', { name: 'Run assistant' })).toBeHidden();
    await expect.poll(async () => (await stage.boundingBox())!.width).toBeGreaterThanOrEqual(1240);
    // the picture has a poster, so the pane is never an empty black box while the video loads: the video's start, not its
    // end, and only until the video itself is there
    await expect(page.locator('.stage video')).not.toHaveAttribute('poster');
    await page.route('**/media/sample-take/talking-head/master*', () => {}); // it never loads
    await page.reload();
    await expect(page.locator('.stage video')).toHaveAttribute('poster', /live\/render\/0\.jpg/);
  });

  test('few boxes: at most 30 bordered elements, none nested more than two deep, 5 radii, 4 button heights', async ({ page }) => {
    await review(page);
    const census = await page.evaluate(() => {
      const shown = (el: Element) => {
        const r = el.getBoundingClientRect();
        const cs = getComputedStyle(el);
        return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.display !== 'none';
      };
      const clear = (c: string) => c === 'transparent' || /rgba?\([^)]*,\s*0\)$/.test(c) || /\/\s*0\)$/.test(c);
      const bordered = (el: Element) => {
        const cs = getComputedStyle(el);
        return (['Top', 'Right', 'Bottom', 'Left'] as const).some((s) => parseFloat(cs[`border${s}Width`]) > 0 && cs[`border${s}Style`] !== 'none' && !clear(cs[`border${s}Color`]));
      };
      const all = [...document.querySelectorAll('#app *')].filter(shown);
      const boxes = all.filter(bordered);
      const depth = (el: Element) => { let n = 0; for (let a = el.parentElement; a; a = a.parentElement) if (boxes.includes(a)) n++; return n; };
      const radii = new Set(all.map((el) => getComputedStyle(el).borderTopLeftRadius).filter((r) => r !== '0px'));
      const heights = new Set([...document.querySelectorAll('#app .btn')].filter(shown).map((el) => Math.round(el.getBoundingClientRect().height)));
      return { bordered: boxes.length, deepest: Math.max(0, ...boxes.map(depth)), radii: [...radii], heights: [...heights] };
    });
    expect(census.bordered).toBeLessThanOrEqual(30);
    expect(census.deepest).toBeLessThanOrEqual(2);
    expect(census.radii.length).toBeLessThanOrEqual(5);
    expect(census.heights.length).toBeLessThanOrEqual(4);
    expect(await page.locator('.btn.primary:visible').count()).toBeLessThanOrEqual(1);
  });

  test('a row is 52 px with a state bar; its buttons show on the row you are on; each decision is listed once', async ({ page }) => {
    await review(page);
    const row = decisions(page).locator('li.dec').nth(3);
    expect((await row.boundingBox())!.height).toBe(52);
    // the six filters are one row of chips
    const tabs = await decisions(page).getByRole('tab').evaluateAll((els) => els.map((e) => Math.round(e.getBoundingClientRect().top)));
    expect(tabs).toHaveLength(6);
    expect(new Set(tabs).size).toBe(1);
    expect(await row.locator('.acts').evaluate((el) => getComputedStyle(el).opacity)).toBe('0');
    await row.hover();
    await expect.poll(() => row.locator('.acts').evaluate((el) => getComputedStyle(el).opacity)).toBe('1');
    expect((await row.getByRole('button', { name: /^Keep/ }).boundingBox())!.height).toBe(24);
    // outside the inspector a decision is in the DOM once, and the agent's "Worth a look" is a filter, not a second list
    const twice = await page.evaluate(() => {
      const ids = [...document.querySelectorAll('[data-id]')].filter((el) => !el.closest('.inspector')).map((el) => el.getAttribute('data-id'));
      return ids.filter((id, i) => ids.indexOf(id) !== i);
    });
    expect(twice).toEqual([]);
    await page.getByRole('tab', { name: 'Agent', exact: true }).click();
    await expect(page.getByRole('log', { name: 'Conversation with the agent' })).toBeVisible();
    await expect(page.getByRole('region', { name: 'Worth a look' })).toHaveCount(0);
  });

  test('Unsure lists what the agent was unsure of; the inspector says how sure, why, and what it turned down', async ({ page }) => {
    await review(page);
    await decisions(page).getByRole('tab', { name: /^Unsure/ }).click();
    const rows = decisions(page).locator('li.dec');
    await expect(rows).toHaveCount(1);
    await expect(rows.first()).toContainText('unsure');
    await expect(rows.first()).toHaveAttribute('aria-current', 'true');
    const item = page.getByLabel('Selected decision');
    await expect(item.getByRole('heading')).toHaveText('Camera zoom');
    await expect(item.getByRole('meter', { name: 'How sure the agent was' })).toHaveAttribute('aria-valuenow', '62');
    await expect(item).toContainText('Unsure · 62%');
    await expect(item).toContainText('to make a long pause feel shorter.');
    await expect(item.getByRole('button', { name: 'Use this instead' })).toBeVisible();
    await expect(item.locator('.pair .btn.primary')).toHaveCount(0);
    await item.getByRole('button', { name: 'Reject', exact: true }).click();
    await expect(item.getByRole('button', { name: 'Rejected', exact: true })).toHaveAttribute('aria-pressed', 'true');
    await expect(page.locator('.btn.primary:visible')).toHaveText(/Apply 1 change/);
    await item.getByRole('button', { name: 'Keep', exact: true }).click();
    await expect(item.getByRole('button', { name: 'Kept', exact: true })).toHaveAttribute('aria-pressed', 'true');
    await expect(decisions(page).getByRole('tab', { name: /^Worth a look/ })).toContainText('2');
    await expect(decisions(page).getByRole('tab', { name: /^Unsure/ })).toContainText('1');
  });

  test('ten decisions kept or rejected from the keyboard in under 15 s, and the focus stays in the list', async ({ page }) => {
    await review(page);
    const started = Date.now();
    await page.keyboard.press('ArrowDown');
    const inList = () => page.evaluate(() => !!document.activeElement?.closest('[aria-label="Decisions"]'));
    expect(await inList()).toBe(true);
    for (let i = 0; i < 10; i++) {
      await page.keyboard.press(i % 3 === 2 ? 'r' : 'a');
      expect(await inList()).toBe(true);
    }
    await expect(decisions(page)).toContainText('7 kept · 3 rejected');
    expect(Date.now() - started).toBeLessThan(15_000);
    // the selection moved on to a row that is still open, and Enter on it seeks there
    const current = decisions(page).locator('li.dec[aria-current="true"]');
    await expect(current).toHaveAttribute('data-state', 'open');
    await expect(current.locator('button.body')).toBeFocused();
    // U takes the last answer back
    await page.keyboard.press('u');
    await expect(decisions(page)).toContainText(/(6 kept · 3 rejected|7 kept · 2 rejected)/);
    // the toolbar's primary counts what Apply will act on (the rejects), and is off when there is nothing
    await expect(page.getByRole('button', { name: /^Apply \d+ changes?$/ })).toBeEnabled();
  });

  test('the list stays while the decisions are read again: a key pressed meanwhile acts, and the focus is kept', async ({ page }) => {
    const gate = () => {
      let open = () => {};
      return { shut: new Promise<void>((done) => (open = done)), open: () => open() };
    };
    const [cut, second] = [gate(), gate()];
    let shown = false;
    // the page asks for the decisions again once it knows the cut: that comes only after the list is there
    await page.route('**/data/edl*', async (route) => { await cut.shut; await route.continue(); });
    await page.route('**/review-pack*', async (route) => { if (shown) await second.shut; await route.continue(); });
    await review(page);
    shown = true;
    const asked = page.waitForRequest('**/review-pack*');
    cut.open();
    await asked;
    const row = decisions(page).locator('li.dec[aria-current="true"] button.body');
    await page.keyboard.press('ArrowDown');
    await expect(row).toBeFocused();
    const again = page.waitForResponse('**/review-pack*');
    second.open();
    await again;
    await page.keyboard.press('ArrowDown');
    await expect(row).toBeFocused();
  });

  test('Apply is off with the reason while nothing is pending; N puts the caret in the note bar, D in the agent’s one box', async ({ page }) => {
    await review(page);
    const apply = page.getByRole('button', { name: 'Apply', exact: true });
    await expect(apply).toBeDisabled();
    await expect(apply).toHaveAttribute('title', /Nothing to apply yet/);
    await page.keyboard.press('n');
    await expect(page.getByLabel('Note at the playhead')).toBeFocused();
    await page.keyboard.press('Escape');
    await page.keyboard.press('d');
    await expect(page.getByLabel('Message to Rushes')).toBeFocused();
    await expect(page.getByRole('radio', { name: 'Direct' })).toHaveCount(0);
    await expect(page.getByLabel('Note at the playhead')).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'Add note', exact: true })).toBeVisible();
    expect((await page.locator('.ctrl').boundingBox())!.height).toBe(40);
  });

  test('two timelines and one playhead: the overview moves the detail, and its height can be changed', async ({ page }) => {
    await review(page);
    const tl = page.getByRole('region', { name: 'Timeline' });
    expect((await tl.boundingBox())!.height).toBe(200);
    expect((await page.getByTestId('overview').boundingBox())!.height).toBe(28);
    const heights = await tl.locator('.lane').evaluateAll((els) => els.map((e) => Math.round(e.getBoundingClientRect().height)));
    expect(heights).toEqual([63, 24, 44]);
    await expect(tl.locator('.lane.pins')).toHaveCount(0);
    await expect(tl.locator('.marks .mark').first()).toHaveCSS('font-size', '12px');
    expect(await tl.locator('.marks .mark').evaluateAll(els => els.every(e => e.getBoundingClientRect().height >= 20))).toBe(true);
    await expect(tl.locator('.word-tick').first()).toBeAttached();
    await expect(tl.locator('.words i').first()).toBeAttached();
    expect(await tl.locator('.words i').evaluateAll(els => els.every(e => e.textContent?.trim() && e.scrollWidth <= e.clientWidth))).toBe(true);
    expect(await tl.locator('.lab').first().evaluate((el) => Math.round(el.getBoundingClientRect().width))).toBe(88);
    // one playhead element, as tall as both timelines
    await expect(tl.getByTestId('playhead')).toHaveCount(1);
    const head = (await tl.getByTestId('playhead').boundingBox())!;
    const over = (await page.getByTestId('overview').boundingBox())!;
    const last = (await tl.locator('.lane.marks').boundingBox())!;
    expect(head.width).toBe(2); // in the text colour, so it is heavier than a cut line (1 px)
    expect(head.y).toBeLessThanOrEqual(over.y);
    expect(head.y + head.height).toBeGreaterThanOrEqual(last.y + last.height - 1);
    // a click on the overview moves the playhead there and the detail window with it
    const window0 = await tl.locator('.detail').getAttribute('data-t0');
    await page.mouse.click(over.x + over.width * 0.8, over.y + over.height / 2);
    await expect.poll(() => tl.locator('.detail').getAttribute('data-t0')).not.toBe(window0);
    const port = (await page.getByTestId('viewport').boundingBox())!;
    const now = (await tl.getByTestId('playhead').boundingBox())!;
    expect(now.x).toBeGreaterThan(port.x);
    expect(now.x).toBeLessThan(port.x + port.width);
    expect(Math.abs(now.x - (over.x + over.width * 0.8))).toBeLessThan(2);
    // the edge between the viewer and the timelines: the minimum leaves space for both rows
    const grip = page.getByRole('separator', { name: 'Height of the timelines' });
    await grip.focus();
    await page.keyboard.press('Shift+ArrowUp');
    expect((await tl.boundingBox())!.height).toBe(240);
    await page.keyboard.press('Home');
    expect((await tl.boundingBox())!.height).toBe(360);
    await page.keyboard.press('End');
    expect((await tl.boundingBox())!.height).toBe(157);
    await expect(grip).toHaveAttribute('aria-valuenow', '157');
    await page.keyboard.press('ArrowUp');
    expect((await tl.boundingBox())!.height).toBe(167);
    await expect(tl.locator('.lane.marks')).toBeInViewport({ ratio: 1 });
    await grip.dblclick();
    expect((await tl.boundingBox())!.height).toBe(200);
  });

  test('skimming shows the moment you point at; the playhead and its timecode stay', async ({ page }) => {
    await review(page);
    const video = page.locator('.stage video');
    await expect.poll(() => video.evaluate((v: HTMLVideoElement) => v.readyState)).toBeGreaterThan(0);
    const code = await page.getByTestId('timecode').innerText();
    const before = await video.evaluate((v: HTMLVideoElement) => v.currentTime);
    await page.keyboard.press('s');
    await page.locator('.view-menu summary').click();
    await expect(page.getByRole('button', { name: 'Skim' })).toHaveAttribute('aria-pressed', 'true');
    const lane = (await page.locator('.lane.wave').boundingBox())!;
    await page.mouse.move(lane.x + lane.width * 0.6, lane.y + lane.height / 2);
    await page.mouse.move(lane.x + lane.width * 0.62, lane.y + lane.height / 2);
    await expect.poll(() => video.evaluate((v: HTMLVideoElement) => v.currentTime)).toBeGreaterThan(before + 3);
    expect(await page.getByTestId('timecode').innerText()).toBe(code);
    await expect(page.locator('.tl .skim')).toBeVisible();
    // pointing away puts the picture back on the playhead
    await page.mouse.move(lane.x + lane.width * 0.5, lane.y - 300);
    await expect.poll(() => video.evaluate((v: HTMLVideoElement) => v.currentTime)).toBeLessThan(before + 0.5);
    expect(await page.getByTestId('timecode').innerText()).toBe(code);
  });
});

// A run that is going, shown to the page without the mock starting one (the files that start runs own the mock's run
// folder): its place in /api/runs, its event stream, and the time each step took the last time.
const STEPS = { ingest: 10, picture: 60, graphics: 20, render: 10 };
const envelope = (data: unknown) => ({ rushes_json: 1, command: 'mock', ok: true, data, error: null, warnings: [] });
interface FakeRun { run_id: string; state: string; take: string; profile: string; started: number; ended: number | null; events_run: string | null; last_event: null }
async function fakeRuns(page: Page, take: string, list: () => FakeRun[]) {
  const t0 = Date.now() / 1000 - 30;
  await page.route(/\/api\/runs(\?|$)/, (route) => route.fulfill({ json: envelope(list()) }));
  await page.route(new RegExp(`/api/takes/${take}/status`), (route) =>
    route.fulfill({ json: envelope({ schema: 'rushes.status/1', take, profile: 'talking-head', stages: Object.fromEntries(Object.entries(STEPS).map(([name, secs]) => [name, { status: 'done', secs }])) }) }));
  await page.routeWebSocket(new RegExp(`/api/events/${take}`), (socket) => {
    const events = [
      { type: 'run_start', stage: null, stages: Object.keys(STEPS), take, profile: 'talking-head', outdir: '.' },
      { type: 'start', stage: 'ingest', layer: 'source', index: 0, of: 4 },
      { type: 'done', stage: 'ingest', cache: 'miss', secs: 10 },
      { type: 'start', stage: 'picture', layer: 'picture', index: 1, of: 4 },
      { type: 'progress', stage: 'picture', fraction: 0.5, piece: null, pieces: null, message: null },
    ];
    events.forEach((event, seq) => socket.send(JSON.stringify({ schema: 'rushes.event/1', run: 'fake-events', seq, t: t0 + seq, ...event })));
  });
  return t0;
}
const going = (take: string, started: number, over: Partial<FakeRun> = {}): FakeRun => ({ run_id: `fake-${take}`, state: 'running', take, profile: 'talking-head', started, ended: null, events_run: 'fake-events', last_event: null, ...over });

test.describe('run', () => {
  test.use({ viewport: { width: 1920, height: 1080 } });
  const open = async (page: Page) => {
    let t0 = 0;
    t0 = await fakeRuns(page, 'sample-take', () => [going('sample-take', t0)]);
    await page.goto('#/take/sample-take/talking-head/run');
    await expect(page.locator('.phases [aria-current]')).toBeVisible();
  };

  test('the run heading reports only the active work and weighted progress', async ({ page }) => {
    await open(page);
    const strip = page.locator('.status-strip');
    await expect(strip.locator('h1')).toHaveText('Planning the picture');
    await expect(strip.locator('.eta')).toBeVisible();
    await expect(strip.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '40');
    await expect(strip.getByRole('button', { name: 'Pause' })).toBeVisible();
  });

  test('the compact phases open from the keyboard without hiding the timeline', async ({ page }) => {
    await open(page);
    await expect(page.locator('.phases button')).toHaveCount(3);
    const phase = page.locator('.phases [aria-current]');
    await phase.press('Enter');
    const steps = page.getByRole('region', { name: 'Picture and sound' });
    await expect(steps).toContainText('Planning the picture');
    await expect(page.locator('.scrub')).toBeInViewport();
    await phase.press('Space');
    await expect(steps).toBeHidden();
  });

  test('dark mode: nothing on the run screen is blue or purple; colour is only gold and danger', async ({ page }) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await open(page);
    await page.locator('.phases button').first().click(); // the steps and the lanes too
    await expect(page.locator('.run-view section .step').first()).toBeVisible();
    const media = await page.getByLabel('Video preview').boundingBox();
    const shot = (await page.screenshot()).toString('base64');
    const found = await page.evaluate(async ({ png, skip }) => {
      const bitmap = await createImageBitmap(new Blob([Uint8Array.from(atob(png), (c) => c.charCodeAt(0))], { type: 'image/png' }));
      const canvas = new OffscreenCanvas(bitmap.width, bitmap.height);
      const ctx = canvas.getContext('2d')!;
      ctx.drawImage(bitmap, 0, 0);
      const { data, width, height } = ctx.getImageData(0, 0, bitmap.width, bitmap.height);
      const lin = (v: number) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
      const lch = (r: number, g: number, b: number) => {
        const [R, G, B] = [lin(r / 255), lin(g / 255), lin(b / 255)];
        const l = Math.cbrt(0.4122214708 * R + 0.5363325363 * G + 0.0514459929 * B);
        const m = Math.cbrt(0.2119034982 * R + 0.6806995451 * G + 0.1073969566 * B);
        const s = Math.cbrt(0.0883024619 * R + 0.2817188376 * G + 0.6299787005 * B);
        const A = 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s;
        const Bb = 0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s;
        return { c: Math.hypot(A, Bb), h: (Math.atan2(Bb, A) * 180 / Math.PI + 360) % 360 };
      };
      // the hues that are allowed to carry colour, read from the tokens themselves
      const probe = new OffscreenCanvas(1, 1).getContext('2d')!;
      const allowed = ['--c-you', '--c-danger'].map((name) => {
        probe.fillStyle = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
        probe.fillRect(0, 0, 1, 1);
        const [r, g, b] = probe.getImageData(0, 0, 1, 1).data;
        return lch(r, g, b).h;
      });
      const apart = (a: number, b: number) => Math.min(Math.abs(a - b), 360 - Math.abs(a - b));
      let coloured = 0; let stray = 0; let cool = 0; let example = '';
      for (let y = 0; y < height; y += 2) {
        for (let x = 0; x < width; x += 2) {
          if (skip && x >= skip.x && x < skip.x + skip.width && y >= skip.y && y < skip.y + skip.height) continue;
          const i = (y * width + x) * 4;
          const { c, h } = lch(data[i], data[i + 1], data[i + 2]);
          if (c <= 0.03) continue;
          coloured++;
          if (h > 200 && h < 340) cool++;
          if (!allowed.some((hue) => apart(hue, h) <= 30)) { stray++; example ||= `${x},${y} rgb(${data[i]}, ${data[i + 1]}, ${data[i + 2]}) hue ${Math.round(h)}`; }
        }
      }
      return { coloured, stray, cool, example };
    }, { png: shot, skip: media });
    expect(found.example).toBe('');
    expect(found.cool).toBe(0);
    expect(found.stray).toBe(0);
  });
});

test.describe('background tasks', () => {
  test.use({ viewport: { width: 1920, height: 1080 } });

  test('Ctrl+9 lists a run started from another project within a second: phase, bar, times, pause and cancel', async ({ page }) => {
    let list: FakeRun[] = [];
    let t0 = 0;
    t0 = await fakeRuns(page, 'obs-take', () => list);
    const posts: string[] = [];
    await page.route(/\/api\/runs\/fake-obs-take\/(pause|resume|cancel)$/, (route) => {
      const action = route.request().url().split('/').pop()!;
      posts.push(action);
      list = [going('obs-take', t0, action === 'cancel' ? { state: 'cancelled', ended: Date.now() / 1000 } : { state: action === 'pause' ? 'paused' : 'running' })];
      return route.fulfill({ json: envelope(list[0]) });
    });
    await review(page);
    const pop = page.getByRole('dialog', { name: 'Background tasks' });
    // the run starts in the other project; the popover is asked for the moment after
    list = [going('obs-take', t0)];
    await page.keyboard.press('Control+9');
    const row = pop.locator('.task[data-run="fake-obs-take"]');
    await expect(row).toBeVisible({ timeout: 1000 });
    await expect.poll(async () => (await pop.boundingBox())!.width).toBe(360); // once it has come in
    expect((await row.boundingBox())!.height).toBe(48);
    await expect(row.locator('.meta')).toHaveText('Picture and sound · Planning the picture');
    await expect(row.locator('.time')).toHaveText(/^\d:\d\d · (about \d+ min|under 1 min) left$/);
    const bar = row.getByRole('progressbar');
    await expect(bar).toHaveAttribute('aria-valuenow', '40'); // 10 s of 100 done, and half of the 60 s step
    expect(await bar.evaluate((el) => el.getBoundingClientRect().height)).toBe(2);
    // the sidebar counts it too
    await expect(page.getByRole('button', { name: 'Tasks: 1 running' })).toBeVisible();

    await row.getByRole('button', { name: /^Pause / }).click();
    await expect(row).toHaveAttribute('data-state', 'paused');
    await row.getByRole('button', { name: /^Resume / }).click();
    await expect(row).toHaveAttribute('data-state', 'running');
    // cancel asks first, in the row; Escape takes the question back and leaves the popover open
    await row.getByRole('button', { name: /^Cancel / }).click();
    await expect(row).toContainText('Cancel this run?');
    await page.keyboard.press('Escape');
    await expect(row).not.toContainText('Cancel this run?');
    await expect(pop).toBeVisible();
    await row.getByRole('button', { name: /^Cancel / }).click();
    await row.getByRole('button', { name: 'Cancel run' }).click();
    expect(posts).toEqual(['pause', 'resume', 'cancel']);
    // over, it stays in the list for the day
    await expect(row).toHaveAttribute('data-state', 'cancelled');
    await expect(row).toContainText(/Cancelled just now/);
    await expect(row.getByRole('button', { name: 'Outputs' })).toHaveCount(0);
    await page.keyboard.press('Escape');
    await expect(pop).toBeHidden();
  });

  test('a run that finished today stays listed with Review and Outputs', async ({ page }) => {
    const now = Date.now() / 1000;
    await fakeRuns(page, 'obs-take', () => [going('sample-take', now - 400, { state: 'done', ended: now - 300 }), going('obs-take', now - 2 * 86400, { state: 'done', ended: now - 86400 - 60 })]);
    await home(page);
    await page.getByRole('button', { name: /^Tasks/ }).click();
    const pop = page.getByRole('dialog', { name: 'Background tasks' });
    await expect(pop.locator('.task')).toHaveCount(1);
    const row = pop.locator('.task[data-run="fake-sample-take"]');
    await expect(row).toContainText('Finished 5 min ago');
    await expect(row.getByRole('button', { name: 'Outputs' })).toBeVisible();
    await row.getByRole('button', { name: 'Review' }).click();
    await expect(page).toHaveURL(/\/take\/sample-take\/talking-head\/review$/);
    await expect(pop).toBeHidden();
  });
});

// Step 6: the project list and the first run.
const fakeTake = (i: number, over: Record<string, unknown> = {}) => ({
  take: `take-${String(i).padStart(2, '0')}`, path: `take-${i}`, videos: ['take.mp4'], profiles: ['talking-head'],
  runs: [{ profile: 'talking-head', outdir: 'run', status: 'done', master: true, draft: false, running: null, updated: 1_700_000_000 - i * 3600 }], ...over,
});
const fakeTakes = (page: Page, takes: unknown[]) => page.route(/\/api\/takes(\?|$)/, (route) => route.fulfill({ json: envelope(takes) }));

test.describe('home', () => {
  test.use({ viewport: { width: 1920, height: 1080 } });

  test('the page head has 24 px filters and New project as the one primary', async ({ page }) => {
    await home(page);
    await expect(page.locator('.page-head .display')).toBeVisible();
    const chips = page.getByRole('group', { name: 'Show' }).getByRole('button');
    await expect(chips).toHaveText([/^All$/, /^Running/, /^Needs review/, /^Done/]);
    expect((await chips.first().boundingBox())!.height).toBe(24);
    await expect(page.locator('.btn.primary')).toHaveCount(1);
    await expect(page.locator('.page-head .btn.primary')).toHaveText('New project');
    await expect(page.locator('.page-head .btn.primary')).toHaveAttribute('data-command', 'project.new');
    const state = page.locator('article[data-take] .state').first();
    expect(await state.evaluate((el) => { const s = getComputedStyle(el); return [s.borderTopWidth, s.backgroundColor, s.fontSize]; })).toEqual(['0px', 'rgba(0, 0, 0, 0)', '12px']);
  });

  test('the grid uses 420 px or wider cards with the actions directly under the facts', async ({ page }) => {
    await fakeTakes(page, [1, 2, 3, 4, 5, 6, 7].map((i) => fakeTake(i)));
    await page.goto('');
    const cards = page.locator('[data-layout="grid"] article[data-take]');
    await expect(cards).toHaveCount(7);
    const tops = await cards.evaluateAll((els) => els.map((el) => Math.round(el.getBoundingClientRect().top)));
    expect(tops.filter((t) => t === tops[0]).length).toBe(3);
    for (const card of await cards.all()) {
      expect((await card.boundingBox())!.width).toBeGreaterThanOrEqual(420);
      const facts = (await card.locator('.meta').boundingBox())!;
      const actions = (await card.locator('.actions').boundingBox())!;
      expect(facts.height).toBe(16);
      expect(actions.y - facts.y - facts.height).toBeGreaterThanOrEqual(8);
      expect(actions.y - facts.y - facts.height).toBeLessThanOrEqual(12);
      expect(actions.height).toBe(28);
    }
    expect(await cards.first().evaluate((el) => { const s = getComputedStyle(el); return [s.borderTopWidth, s.borderTopLeftRadius]; })).toEqual(['0px', '8px']);
    expect(await cards.first().locator('h2').evaluate((el) => { const s = getComputedStyle(el); return [s.fontSize, s.fontWeight]; })).toEqual(['15px', '600']);
  });

  test('from eight projects on the list is 56 px rows, at least fourteen without scrolling, with a 80 by 45 picture', async ({ page }) => {
    await fakeTakes(page, Array.from({ length: 18 }, (_, i) => fakeTake(i + 1)));
    await page.goto('');
    const rows = page.locator('[data-layout="list"] article[data-take]');
    await expect(rows).toHaveCount(18);
    const boxes = await rows.evaluateAll((els) => els.map((el) => { const b = el.getBoundingClientRect(); return { h: b.height, bottom: b.bottom }; }));
    expect(new Set(boxes.map((b) => b.h))).toEqual(new Set([56]));
    const floor = page.viewportSize()!.height;
    expect(boxes.filter((b) => b.bottom <= floor).length).toBeGreaterThanOrEqual(14);
    const thumb = (await rows.first().locator('.thumb').boundingBox())!;
    expect([thumb.width, thumb.height]).toEqual([80, 45]);
    // the actions of a row show on the row that is pointed at or holds the focus
    const actions = rows.nth(2).locator('.actions');
    await expect(actions).toHaveCSS('opacity', '0');
    await rows.nth(2).hover();
    await expect(actions).toHaveCSS('opacity', '1');
    await page.mouse.move(0, 0);
    await rows.nth(2).getByRole('button', { name: 'Open', exact: true }).focus();
    await expect(actions).toHaveCSS('opacity', '1');
  });

  test('review comes first and each project state has a different mark even without colour', async ({ page }) => {
    const run = fakeTake(1).runs[0];
    await fakeTakes(page, [fakeTake(1), fakeTake(2, { runs: [] }),
      fakeTake(3, { runs: [{ ...run, status: 'failed', master: false }] }),
      fakeTake(4, { runs: [{ ...run, status: 'partial', draft: true, master: false }] })]);
    await page.goto('');
    const cards = page.locator('article[data-take]');
    await expect(cards).toHaveCount(4);
    await expect(cards.first()).toHaveAttribute('data-state', 'review');
    await expect(cards.first().getByTestId('project-status')).toHaveCSS('font-weight', '600');
    const shapes = await cards.locator('.state .mark').evaluateAll(marks => marks.map(mark =>
      mark.querySelector('path')?.getAttribute('d') ?? getComputedStyle(mark.querySelector('i')!).borderTopWidth));
    expect(new Set(shapes).size).toBe(4);
  });

  test('filters, the order and the layout: the layout chosen stays after a reload', async ({ page }) => {
    await fakeTakes(page, [fakeTake(1), fakeTake(2, { runs: [{ profile: 'talking-head', outdir: 'run', status: 'partial', master: false, draft: true, running: null }] }), fakeTake(3, { runs: [] })]);
    await page.goto('');
    const cards = page.locator('article[data-take]');
    await expect(cards).toHaveCount(3);
    await page.getByRole('button', { name: /^Needs review/ }).click();
    await expect(cards).toHaveCount(1);
    await expect(cards.first()).toHaveAttribute('data-take', 'take-02');
    await page.getByRole('button', { name: /^Running/ }).click();
    await expect(page.getByText('No project is in this state.')).toBeVisible();
    await page.getByRole('button', { name: 'Show all' }).click();
    await expect(cards).toHaveCount(3);
    await page.getByLabel('Sort by').selectOption('name');
    await expect(cards.first()).toHaveAttribute('data-take', 'take-01');
    await expect(page.locator('[data-layout="grid"]')).toBeVisible();
    await page.getByRole('group', { name: 'Layout' }).getByRole('button', { name: 'List' }).click();
    await expect(page.locator('[data-layout="list"]')).toBeVisible();
    await page.reload();
    await expect(page.locator('[data-layout="list"]')).toBeVisible();
    await expect(page.getByRole('group', { name: 'Layout' }).getByRole('button', { name: 'List' })).toHaveAttribute('aria-pressed', 'true');
  });

  test('the picture skims: frames change under the pointer, with a line where it is', async ({ page }) => {
    await home(page);
    const thumb = page.locator('article[data-take="sample-take"] .thumb');
    const b = (await thumb.boundingBox())!;
    await page.mouse.move(b.x + b.width * 0.15, b.y + b.height / 2);
    await expect(thumb).toHaveAttribute('data-skim', /\d+/);
    const early = await thumb.getAttribute('data-skim');
    const first = await thumb.locator('img.skim').getAttribute('src');
    await page.mouse.move(b.x + b.width * 0.9, b.y + b.height / 2);
    await expect(thumb).not.toHaveAttribute('data-skim', early!);
    expect(await thumb.locator('img.skim').getAttribute('src')).not.toBe(first);
    const line = (await thumb.locator('.line').boundingBox())!;
    expect(line.width).toBe(1);
    expect(Math.abs(line.x - (b.x + b.width * 0.9))).toBeLessThan(2);
    expect(await page.locator('video').count()).toBe(0); // pictures only: no video is opened
    await page.mouse.move(0, 0);
    await expect(thumb.locator('img.skim')).toHaveCount(0);
  });

  test('Ctrl+A selects every project that ran, Escape stops; Select is in the list options', async ({ page }) => {
    await home(page);
    await page.keyboard.press('Control+a');
    const bar = page.getByRole('region', { name: 'Selected projects' });
    await expect(bar).toContainText(/\d selected/);
    await expect(page.getByRole('checkbox', { name: /^Select / }).first()).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(bar).toHaveCount(0);
    await page.getByRole('button', { name: 'List options' }).click();
    await page.getByRole('menuitem', { name: 'Select' }).click();
    await expect(bar).toContainText('Select projects to delete');
    await bar.getByRole('button', { name: 'Cancel' }).click();
    await expect(bar).toHaveCount(0);
  });
});

test.describe('first run', () => {
  test.use({ viewport: { width: 1920, height: 1080 } });
  const sheetOf = (page: Page) => page.getByRole('dialog', { name: 'Set up Rushes' });
  const tabTo = async (page: Page, name: string) => {
    for (let i = 0; i < 30; i++) {
      await page.keyboard.press('Tab');
      if (await page.evaluate((n) => document.activeElement?.textContent?.trim() === n, name)) return;
    }
    throw new Error(`Tab never reached ${name}`);
  };

  test('the sheet is at most 720 by 520 over the list, with one primary and switches for the devices', async ({ page }) => {
    await page.goto('#/setup');
    const sheet = sheetOf(page);
    await expect(sheet.getByRole('switch').first()).toBeVisible();
    await expect.poll(async () => (await sheet.boundingBox())!.width).toBe(720);
    const b = (await sheet.boundingBox())!;
    expect(b.height).toBe(520);
    expect([Math.round(b.x), Math.round(b.y)]).toEqual([600, 280]);
    expect(await sheet.evaluate((el) => getComputedStyle(el).borderTopLeftRadius)).toBe('12px');
    expect((await sheet.locator('.side').boundingBox())!.width).toBe(240);
    await expect(page.locator('.btn.primary')).toHaveCount(1);
    await expect(sheet.locator('.btn.primary')).toHaveText('Continue');
    await expect(sheet.getByRole('navigation', { name: 'Setup steps' }).getByRole('listitem')).toHaveText([/Hardware/, /AI/, /Footage/]);
    await expect(sheet.locator('input[type="checkbox"], input[type="radio"]')).toHaveCount(0);
    for (const row of await sheet.locator('.device .row').all()) expect((await row.boundingBox())!.height).toBe(40);
    expect(await page.locator('.app').evaluate((el) => el.hasAttribute('inert'))).toBe(true); // the list behind is out of reach
    // the skip is a quiet text button at the bottom left
    const skip = (await sheet.getByRole('button', { name: 'Skip setup' }).boundingBox())!;
    expect(skip.x).toBeLessThan(b.x + 240);
    expect(skip.y).toBeGreaterThan(b.y + 520 - 60);
  });

  test('the device rows are there within 300 ms of the reply', async ({ page }) => {
    await page.route(/\/api\/hardware$/, async (route) => { await new Promise((r) => setTimeout(r, 500)); await route.continue(); });
    const reply = page.waitForResponse(/\/api\/hardware$/);
    await page.goto('#/setup');
    await expect(sheetOf(page).getByLabel("Looking at this computer's hardware")).toBeVisible(); // detection starts with the sheet
    await reply;
    await expect(sheetOf(page).locator('.device .row').first()).toBeVisible({ timeout: 300 });
  });

  test('the whole first run works with Tab, Space and Enter', async ({ page }) => {
    await page.goto('#/setup');
    const sheet = sheetOf(page);
    const title = sheet.getByRole('heading', { level: 2 });
    await expect(sheet.getByRole('switch').first()).toBeVisible();
    await expect(title).toBeFocused();
    await page.keyboard.press('Tab');
    const gpu = sheet.getByRole('switch').first();
    await expect(gpu).toBeFocused();
    const before = await gpu.getAttribute('aria-checked');
    await page.keyboard.press('Space');
    await expect(gpu).not.toHaveAttribute('aria-checked', before!);
    await page.keyboard.press('Space');
    await expect(gpu).toHaveAttribute('aria-checked', before!);
    await page.keyboard.press('n'); // a bare key is not a command while the sheet is open
    await expect(page).toHaveURL(/#\/setup$/);
    await tabTo(page, 'Continue');
    await page.keyboard.press('Enter');
    await expect(title).toHaveText('Choose an AI service, or none');
    await expect(title).toBeFocused();
    await expect(sheet.locator('[data-service="none"]')).toBeVisible(); // "No AI" is a row like the others
    await tabTo(page, 'Continue');
    await page.keyboard.press('Enter');
    await expect(title).toHaveText('Add your footage');
    expect((await sheet.getByTestId('setup-drop').boundingBox())!.height).toBe(160);
    await expect(sheet.getByRole('button', { name: 'or try the example project' })).toBeVisible();
    // Tab stays in the sheet
    for (let i = 0; i < 12; i++) {
      await page.keyboard.press('Tab');
      expect(await page.evaluate(() => !!document.activeElement?.closest('[role="dialog"]'))).toBe(true);
    }
    await tabTo(page, 'Continue');
    await page.keyboard.press('Enter');
    await expect(page).toHaveURL(/#\/new$/);
    expect(await page.locator('.app').evaluate((el) => el.hasAttribute('inert'))).toBe(false);
  });

  test('Escape closes the sheet and the list is back', async ({ page }) => {
    await page.goto('#/setup');
    await expect(sheetOf(page).getByRole('switch').first()).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(sheetOf(page)).toBeHidden();
    await expect(page).toHaveURL(/#\/$/);
    await expect(page.locator('article[data-take]').first()).toBeVisible();
    await expect(page).toHaveTitle('Projects · Rushes');
  });
});

// Step 7: outputs.
test.describe('outputs', () => {
  test.use({ viewport: { width: 1920, height: 1080 } });
  const open = async (page: Page) => {
    await page.goto('#/take/sample-take/talking-head/outputs');
    await expect(page.getByRole('navigation', { name: 'Outputs' }).getByRole('button').first()).toBeVisible();
  };
  const row = (page: Page, name: RegExp) => page.getByRole('navigation', { name: 'Outputs' }).getByRole('button', { name });

  test('a 280 px list of 44 px rows beside the preview; one primary; no rows of bordered icon buttons', async ({ page }) => {
    await open(page);
    expect((await box(page, 'nav.olist')).width).toBe(280);
    const heights = await page.locator('nav.olist .orow:visible').evaluateAll((els) => els.map((el) => el.getBoundingClientRect().height));
    expect(heights.length).toBeGreaterThanOrEqual(6);
    expect(new Set(heights)).toEqual(new Set([44]));
    await expect(page.locator('nav.olist .orow .size').first()).toHaveText(/\d (KB|MB|GB)$/);
    await expect(page.locator('.btn.primary')).toHaveCount(1);
    await expect(page.locator('.btn.primary')).toHaveText('Export…');
    // the transport is the one Review uses: 40 px, with the timecode and a scrubber
    expect((await box(page, 'section.pane .ctrl')).height).toBe(40);
    await expect(page.locator('section.pane video[controls]')).toHaveCount(0);
    await expect(page.locator('section.pane').getByRole('slider', { name: 'Position' })).toBeVisible();
    // no button of the view is a 44 px bordered square, alone or in a row of three
    const squares = await page.locator('.outputs button, .outputs a').evaluateAll((els) => els.filter((el) => { const b = el.getBoundingClientRect(); const s = getComputedStyle(el); return b.width === 44 && b.height === 44 && parseFloat(s.borderTopWidth) > 0 && s.borderTopColor !== 'rgba(0, 0, 0, 0)'; }).length);
    expect(squares).toBe(0);
    // the inspector's Item tab says what the file is
    const item = page.getByRole('tabpanel');
    await expect(item).toContainText('master.mp4');
    await expect(item).toContainText('talking-head/out'); // the folder's name, not the full path
  });

  test('export, reveal and copy the path from the keyboard', async ({ page, context }) => {
    await context.grantPermissions(['clipboard-read', 'clipboard-write']);
    await open(page);
    await row(page, /^Master/).focus();
    await page.keyboard.press('ArrowDown');
    await page.keyboard.press('ArrowUp');
    await expect(row(page, /^Master/)).toBeFocused();
    await page.keyboard.press('Control+e');
    const menu = page.getByRole('menu', { name: 'Quick export' });
    await expect(menu.getByRole('menuitem')).toHaveText([/YouTube/, /Shorts \/ vertical/, /ProRes master.*soon/, /H\.264 small.*soon/]);
    await expect(menu.getByRole('menuitem', { name: /YouTube/ })).toBeFocused();
    await expect(menu.getByRole('menuitem', { name: /ProRes master/ })).toHaveAttribute('aria-disabled', 'true');
    const [saved] = await Promise.all([page.waitForEvent('download'), page.keyboard.press('Enter')]);
    expect(saved.suggestedFilename()).toBe('master.mp4');
    await expect(menu).toHaveCount(0);
    await page.keyboard.press('Control+e');
    await page.keyboard.press('Escape');
    await expect(menu).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'Export…' })).toBeFocused();

    const opened = page.waitForRequest((r) => r.method() === 'POST' && /\/api\/takes\/sample-take\/open$/.test(new URL(r.url()).pathname));
    await page.keyboard.press('Control+Shift+r');
    expect((await opened).postDataJSON()).toMatchObject({ what: 'out' });
    await page.keyboard.press('Control+Shift+c');
    await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toMatch(/out[\\/]master\.mp4$/);
  });

  test('thumbnails: three across with the result under each, and Space peeks in under 100 ms', async ({ page }) => {
    await open(page);
    await row(page, /^Master/).focus();
    for (let i = 0; i < 12 && !(await row(page, /^Thumbnails/).getAttribute('aria-current')); i++) await page.keyboard.press('ArrowDown');
    await expect(row(page, /^Thumbnails/)).toBeFocused();
    const tiles = page.locator('.grid3 .th');
    await expect(tiles).toHaveCount(3);
    const tops = await tiles.evaluateAll((els) => els.map((el) => Math.round(el.getBoundingClientRect().top)));
    expect(new Set(tops).size).toBe(1);
    expect(await tiles.first().evaluate((el) => getComputedStyle(el).borderTopLeftRadius)).toBe('8px');
    await expect(page.locator('.grid3 .gate.bad')).toHaveText('Fails contrast');
    // how long from the key to the picture being in the page
    await page.evaluate(() => {
      const w = window as unknown as { peekMs?: number };
      let t0 = 0;
      addEventListener('keydown', (e) => { if (e.key === ' ') t0 = performance.now(); }, { capture: true });
      new MutationObserver(() => { if (t0 && w.peekMs === undefined && document.querySelector('.peek img')) w.peekMs = performance.now() - t0; }).observe(document.body, { childList: true, subtree: true });
    });
    await page.keyboard.press('Space');
    const peek = page.getByRole('dialog', { name: /^Peek: thumbnail_1/ });
    await expect(peek).toBeVisible();
    expect(await page.evaluate(() => (window as unknown as { peekMs: number }).peekMs)).toBeLessThan(100);
    await page.keyboard.press('ArrowRight');
    await expect(page.getByRole('dialog', { name: /^Peek: thumbnail_2/ })).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page.locator('.peek')).toHaveCount(0);
  });

  test('a row can be dragged out as a file', async ({ page }) => {
    await open(page);
    const data = await row(page, /^Master/).evaluate((el) => {
      const dt = new DataTransfer();
      el.dispatchEvent(new DragEvent('dragstart', { dataTransfer: dt, bubbles: true, cancelable: true }));
      return { download: dt.getData('DownloadURL'), link: dt.getData('text/uri-list'), draggable: (el as HTMLElement).draggable };
    });
    expect(data.draggable).toBe(true);
    expect(data.download).toMatch(/^video\/mp4:master\.mp4:http/);
    expect(data.link).toContain('master.mp4');
  });

  test('the words are text with a Copy that shows when a part is pointed at; a failed check opens the list', async ({ page }) => {
    await page.route(/\/api\/takes\/sample-take\/qa(\?|$)/, (route) => route.fulfill({ json: envelope({ gates: { loudness: true, no_os_chrome: false }, pass: false }) }));
    await open(page);
    await row(page, /^Title, description, tags/).click();
    const field = page.locator('.field').first();
    const copy = field.getByRole('button', { name: 'Copy the title' });
    await expect(copy).toHaveCSS('opacity', '0');
    await field.hover();
    await expect(copy).toHaveCSS('opacity', '1');
    const checks = page.locator('details.checks');
    await expect(checks.locator('summary')).toHaveText('1 of 2 checks passed');
    expect(await checks.evaluate((el) => (el as HTMLDetailsElement).open)).toBe(true);
    await expect(checks.locator('li.failed')).toContainText('no_os_chrome');
  });
});

test.describe('motion', () => {
  const cases: { name: string; selector: string; open: Key; close: Key }[] = [
    { name: 'the tasks popover', selector: '[role="dialog"][aria-label="Background tasks"]', open: { key: '9', ctrlKey: true }, close: { key: 'Escape' } },
    { name: 'the command palette', selector: '[role="dialog"][aria-label="Command palette"]', open: { key: 'k', ctrlKey: true }, close: { key: 'k', ctrlKey: true } },
    { name: 'the shortcut sheet', selector: '[role="dialog"][aria-label="Keyboard shortcuts"]', open: { key: '?', shiftKey: true }, close: { key: 'Escape' } },
  ];
  for (const c of cases) {
    test(`${c.name} enters in 180 ms and leaves in 120 ms`, async ({ page }) => {
      await home(page);
      await keydown(page, c.open);
      await expect(page.locator(c.selector)).toHaveCount(1);
      const enter = await durations(page, c.selector);
      expect(enter).toHaveLength(1);
      expect(Math.abs(enter![0] - 180)).toBeLessThanOrEqual(20);
      await page.waitForTimeout(250);
      expect(await durations(page, c.selector)).toEqual([]); // settled: nothing keeps running
      // read the exit in the same task as the key: the element is gone 120 ms later
      const exit = await page.evaluate(
        async ({ sel, init }) => {
          (document.activeElement ?? document.body).dispatchEvent(new KeyboardEvent('keydown', { bubbles: true, cancelable: true, ...init }));
          for (let i = 0; i < 2; i++) await new Promise<void>((r) => requestAnimationFrame(() => r()));
          const el = document.querySelector(sel);
          return el ? el.getAnimations().map((a) => Number(a.effect!.getComputedTiming().duration)) : null;
        },
        { sel: c.selector, init: c.close },
      );
      expect(exit).toHaveLength(1);
      expect(Math.abs(exit![0] - 120)).toBeLessThanOrEqual(20);
      await expect(page.locator(c.selector)).toHaveCount(0);
    });
  }

  for (const how of ['the system', 'the setting'] as const) {
    test(`with reduced motion (${how}) nothing animates for longer than 0.01 ms`, async ({ page }) => {
      if (how === 'the system') await page.emulateMedia({ reducedMotion: 'reduce' });
      await page.goto('');
      if (how === 'the setting') {
        await page.evaluate(() => localStorage.setItem('rushes.motion', 'reduce'));
        await page.reload();
      }
      await expect(page.locator('article[data-take]').first()).toBeVisible();
      const longest = () =>
        page.evaluate(() => {
          const ms = (v: string) => Math.max(...v.split(',').map((x) => (x.trim().endsWith('ms') ? parseFloat(x) : parseFloat(x) * 1000)));
          let max = 0;
          for (const el of document.querySelectorAll('*')) {
            for (const pseudo of [undefined, '::before', '::after']) {
              const cs = getComputedStyle(el, pseudo);
              if (cs.animationName !== 'none') max = Math.max(max, ms(cs.animationDuration));
              max = Math.max(max, ms(cs.transitionDuration));
            }
          }
          for (const a of document.getAnimations()) max = Math.max(max, Number(a.effect!.getComputedTiming().duration));
          return max;
        });
      expect(await longest()).toBeLessThanOrEqual(0.01);
      await page.keyboard.press('Control+k');
      await expect(palette(page)).toBeVisible();
      expect(await longest()).toBeLessThanOrEqual(0.01);
      await page.keyboard.press('Escape');
      await expect(palette(page)).toHaveCount(0);
      await review(page);
      expect(await longest()).toBeLessThanOrEqual(0.01);
      if (how === 'the setting') await page.evaluate(() => localStorage.removeItem('rushes.motion'));
    });
  }
});
