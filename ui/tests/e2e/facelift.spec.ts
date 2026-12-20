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
    await page.goto('#/settings');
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
    await page.goto('#/settings');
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
    await page.goto('#/settings');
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
    await decisions(page).locator('li.dec').first().getByRole('button', { name: /^Approve/ }).click();
    await expect(decisions(page)).toContainText('1 approved');
    await page.keyboard.press('Control+k');
    expect(await ids()).toContain('review.undo');
    await field(page).fill('undo');
    await page.keyboard.press('Enter');
    await expect(decisions(page)).toContainText('0 approved');
  });

  test('single keys typed in the palette are text, not shortcuts', async ({ page }) => {
    await home(page);
    await page.keyboard.press('Control+k');
    await page.keyboard.type('n?g');
    await expect(field(page)).toHaveValue('n?g');
    await expect(page).not.toHaveURL(/#\/new/);
    await expect(page.getByRole('dialog', { name: 'Keyboard shortcuts' })).toHaveCount(0);
  });

  for (const path of ['', '#/settings', '#/take/sample-take/talking-head/run', '#/take/sample-take/talking-head/review', '#/take/sample-take/talking-head/outputs']) {
    test(`every button that names a command has it in the registry: ${path || 'home'}`, async ({ page }) => {
      await page.goto(path);
      await expect(page.locator('#app button').first()).toBeVisible();
      await page.waitForLoadState('networkidle').catch(() => undefined);
      const named = await page.locator('#app [data-command]:visible:not([disabled])').evaluateAll((els) => [...new Set(els.map((e) => e.getAttribute('data-command')!))]);
      await page.keyboard.press('Control+k');
      await expect(rows(page).first()).toBeVisible();
      const listed = await rows(page).evaluateAll((els) => els.map((e) => e.getAttribute('data-command')));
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
const durations = (page: Page, selector: string) =>
  page.evaluate(async (sel) => {
    for (let i = 0; i < 2; i++) await new Promise<void>((r) => requestAnimationFrame(() => r()));
    const el = document.querySelector(sel);
    return el ? el.getAnimations().map((a) => Number(a.effect!.getComputedTiming().duration)) : null;
  }, selector);
interface Key { key: string; ctrlKey?: boolean; shiftKey?: boolean }
const keydown = (page: Page, init: Key) =>
  page.evaluate((i) => void (document.activeElement ?? document.body).dispatchEvent(new KeyboardEvent('keydown', { bubbles: true, cancelable: true, ...i })), init);

test.describe('motion', () => {
  const cases: { name: string; selector: string; open: Key; close: Key }[] = [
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
