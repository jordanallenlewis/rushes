import { expect, test, type Locator, type Page } from '@playwright/test';
import { faint, resetFeedback } from './util';

// Calm pages: what matters first is on the screen without scrolling, the rest is one clearly named press away, and
// everything a person could do before is still there.

const SIZES = [[1440, 900], [1024, 768], [390, 844]] as const;
const review = '#/take/sample-take/talking-head/review';

/** All of it is on the screen, and nothing (the phone's bottom bar, a footer) lies over its middle. */
async function onScreen(el: Locator): Promise<void> {
  await expect(el).toBeInViewport({ ratio: 1 });
  expect(await el.evaluate((node) => {
    const r = node.getBoundingClientRect();
    const at = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
    return !!at && (node.contains(at) || at.contains(node));
  })).toBe(true);
}
const touchable = (el: Locator) => el.evaluate((node) => { const r = node.getBoundingClientRect(); return { w: Math.round(r.width), h: Math.round(r.height) }; });

test.describe('Review on a phone', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });
  test.beforeEach(async ({ page }) => { await page.goto('#/'); await resetFeedback(page); await page.goto(review); });
  const button = (page: Page) => page.getByRole('button', { name: /^Picture tools/ });

  test('the video and the first decision with its answers are visible without scrolling', async ({ page }) => {
    const first = page.getByRole('region', { name: 'Decisions', exact: true }).locator('li.dec').first();
    await expect(first).toBeVisible();
    await onScreen(page.locator('.stage'));
    await onScreen(first);
    await onScreen(first.getByRole('button', { name: /^Keep/ }));
    await onScreen(first.getByRole('button', { name: /^Reject/ }));
    await onScreen(button(page));
    await expect(button(page)).toHaveAttribute('aria-expanded', 'false');
    for (const name of ['Arrange', 'Edit cuts', 'Add note', 'Look']) await expect(page.getByRole('button', { name, exact: true })).toBeHidden();
    await expect(page.getByRole('tablist', { name: 'Picture' })).toBeHidden();
  });

  test('one button opens every tool, the zoom, the versions, the note and the look', async ({ page }) => {
    await button(page).tap();
    await expect(button(page)).toHaveAttribute('aria-expanded', 'true');
    for (const name of ['Arrange', 'Edit cuts', 'Add note', 'Look']) await expect(page.getByRole('button', { name, exact: true })).toBeVisible();
    for (const name of ['Zoom out (-)', 'Zoom in (+)', /^Fit the picture/]) await expect(page.getByRole('button', { name })).toBeVisible();
    for (const name of ['Draft', 'Master', 'Before / after']) await expect(page.getByRole('tab', { name })).toBeVisible();
    await page.getByRole('button', { name: 'Look', exact: true }).tap();
    for (const name of [/Background blur/, /Skin evening/]) expect((await touchable(page.getByRole('slider', { name }))).h).toBeGreaterThanOrEqual(44);
    await page.getByRole('button', { name: 'Arrange', exact: true }).tap();
    // closed again, the button says that a tool is still on
    await button(page).tap();
    await expect(button(page)).toHaveAccessibleName('Picture tools, one is on');
    await expect(page.getByRole('button', { name: 'Arrange', exact: true })).toBeHidden();
  });

  test('a note started with the key or the palette opens the tools it is in', async ({ page }) => {
    await expect(page.locator('li.dec').first()).toBeVisible();
    await page.keyboard.press('n');
    await expect(page.getByLabel('Note at the playhead')).toBeFocused();
    await expect(button(page)).toHaveAttribute('aria-expanded', 'true');
  });

  test('a finger picks a timeline mark within 44 px of it, however thin it is drawn', async ({ page }) => {
    await expect(page.locator('.mark').first()).toBeAttached();
    const lane = page.locator('.lane.marks');
    await lane.scrollIntoViewIfNeeded();
    const box = (await lane.boundingBox())!;
    const rows = (await lane.getAttribute('class'))!.includes('two') ? 2 : 1;
    expect(box.height).toBeGreaterThanOrEqual(44 * rows);
    // a thin mark with nothing else of its row within reach
    const spot = await lane.evaluate((el) => {
      const l = el.getBoundingClientRect();
      const all = [...el.querySelectorAll<HTMLElement>('.mark')].map((m) => ({ id: m.dataset.mark!, r: m.getBoundingClientRect(), low: m.classList.contains('low') }));
      const m = all.find((a) => a.r.left > l.left + 24 && a.r.right < l.right - 24 && a.r.width <= 100)!;
      return { id: m.id, x: (m.r.left + m.r.right) / 2, y: m.low ? l.bottom - 3 : l.top + 3, drawn: m.r.height };
    });
    expect(spot.drawn).toBeLessThan(44);
    await page.touchscreen.tap(spot.x, spot.y);
    await expect(page.locator(`li.dec[data-id="${spot.id}"]`)).toHaveAttribute('aria-current', 'true');
  });
});

test.describe('New project, the last step', () => {
  for (const [width, height] of SIZES) {
    test(`the choices and Start are visible without scrolling at ${width} x ${height}`, async ({ browser }, info) => {
      const phone = width === 390;
      const context = await browser.newContext({ baseURL: info.project.use.baseURL, viewport: { width, height }, hasTouch: phone, isMobile: phone });
      const page = await context.newPage();
      await page.goto('#/new/sample-take');
      await page.getByRole('button', { name: 'Continue' }).click();
      await expect(page.getByRole('heading', { name: 'Ready to start' })).toBeVisible();
      const rows = page.locator('.summary > div');
      await expect(rows.locator('dt')).toHaveText(['Project', 'Footage', 'Profile', 'How often to ask', 'Co-pilot']);
      for (const row of await rows.all()) await onScreen(row);
      await onScreen(page.getByRole('button', { name: 'Start run' }));
      if (phone) for (const b of await page.locator('.summary button, .summary select').all()) expect((await touchable(b)).h).toBeGreaterThanOrEqual(44);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
      await context.close();
    });
  }

  test('with a storyboard to make, both ways to start are on the phone screen', async ({ page }) => {
    await page.route('**/api/contract', async (r) => {
      const got = await (await r.fetch()).json();
      got.data.serve.capabilities.storyboard = true;
      await r.fulfill({ json: got });
    });
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto('#/new/sample-take');
    await page.getByRole('button', { name: 'Continue' }).click();
    await onScreen(page.getByRole('button', { name: 'Start run' }));
    await onScreen(page.getByRole('button', { name: 'Make storyboard' }));
  });

  test('every choice can be changed from the list, and Continue comes straight back to it', async ({ page }) => {
    await page.goto('#/new/sample-take');
    await page.getByRole('button', { name: 'Continue' }).click();
    const ready = page.getByRole('heading', { name: 'Ready to start' });
    await expect(ready).toBeVisible();

    await page.getByRole('button', { name: 'Change the profile' }).click();
    await page.getByRole('radio', { name: /Screen tutorial/ }).check();
    await page.getByRole('button', { name: 'Continue' }).click();
    await expect(ready).toBeFocused();
    await expect(page.locator('.summary')).toContainText('Screen tutorial');

    await page.getByRole('button', { name: 'Change the footage' }).click();
    await expect(page.getByRole('heading', { name: 'Add footage' })).toBeFocused();
    await page.getByRole('button', { name: 'Continue' }).click();
    await expect(ready).toBeFocused();

    await page.getByRole('button', { name: 'Change how often to ask' }).click();
    await page.locator('summary', { hasText: 'How often to ask Guided' }).click();
    await page.getByRole('radio', { name: 'Hands-off' }).click();
    await page.keyboard.press('Escape');
    await page.getByRole('button', { name: 'Continue' }).click();
    await expect(page.locator('.summary')).toContainText(/How often to ask\s*Hands-off/);

    await page.getByRole('button', { name: 'Change the project name' }).click();
    await expect(page.getByRole('heading', { name: 'Name your project' })).toBeFocused();
    await expect(page.getByLabel('Project name')).toHaveValue('sample-take');
    await expect(page.getByText('Another name makes a new, empty folder. The footage stays in sample-take.')).toBeVisible();
    await page.getByRole('button', { name: 'Keep this name' }).click();
    await expect(ready).toBeFocused();
    await expect(page.getByRole('combobox', { name: /Co-pilot/ })).toBeVisible();
  });
});

test('Escape closes the pairing dialog from every control and gives the focus back', async ({ page }) => {
  await page.goto('#/hardware');
  const open = page.getByRole('button', { name: 'Add device' });
  const dialog = page.getByRole('dialog', { name: 'Add device' });
  await open.click();
  const count = await dialog.locator('a[href], button:not([disabled]), input:not([disabled])').count();
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
  await expect(open).toBeFocused();
  expect(count).toBeGreaterThan(3);
  for (let i = 0; i < count; i++) {
    await open.click();
    await dialog.locator('a[href], button:not([disabled]), input:not([disabled])').nth(i).focus();
    await page.keyboard.press('Escape');
    await expect(dialog).toHaveCount(0);
  }
  // also after a press on its plain text, when no control has the focus
  await open.click();
  await dialog.locator('p').first().click();
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
});

// Text only, twice as large: a name of ours (a button, a device, a page) wraps instead of being cut.
const LABELS: [string, string, string[]][] = [
  ['the sidebar', '#/settings', ['.sidebar nav > .row .txt']],
  ['the devices', '#/hardware', ['.drow .name', '.drow .kind', '.drow .meter .num', '.drow .temp', '.drow .warn', '.toolbar .c']],
  ['the outputs', '#/take/sample-take/talking-head/outputs', ['.olist .name']],
  ['the profiles', '#/profiles', ['.pick .name', '.status .state']],
  ['the decision counts', review, ['.dl .tally', '.dl .filters button']],
  ['the shortcuts', '#/settings/shortcuts', ['.srow .title']],
];
for (const [what, path, selectors] of LABELS) {
  test(`text at 200 % does not cut ${what}`, async ({ page }) => {
    for (const width of [1440, 390]) {
      await page.setViewportSize({ width, height: 900 });
      await page.goto('#/');
      await page.goto(path);
      await expect(page.locator(selectors[0]).first()).toBeAttached();
      await page.waitForTimeout(600);
      const cut = await page.evaluate((list) => {
        const all = [...document.querySelectorAll<HTMLElement>('body, body *')].filter((e) => !(e instanceof SVGElement));
        const was = all.map((e) => [parseFloat(getComputedStyle(e).fontSize), parseFloat(getComputedStyle(e).lineHeight)]);
        all.forEach((e, i) => { e.style.setProperty('font-size', `${was[i][0] * 2}px`, 'important'); if (was[i][1]) e.style.setProperty('line-height', `${was[i][1] * 2}px`, 'important'); });
        return [...document.querySelectorAll<HTMLElement>(list.join(','))].filter((e) => e.checkVisibility() && e.clientWidth > 1)
          .filter((e) => e.scrollWidth > e.clientWidth + 1 || (getComputedStyle(e).overflowY !== 'visible' && e.scrollHeight > e.clientHeight + 4))
          .map((e) => e.textContent!.trim());
      }, selectors);
      expect(cut, `${what} at ${width}`).toEqual([]);
    }
  });
}

test.describe('New project, a profile that asks less than usual', () => {
  for (const [width, height] of SIZES) {
    test(`says so in the list, and one press takes the usual level, at ${width} x ${height}`, async ({ browser }, info) => {
      const phone = width === 390;
      const context = await browser.newContext({ baseURL: info.project.use.baseURL, viewport: { width, height }, hasTouch: phone, isMobile: phone, colorScheme: 'dark' });
      const page = await context.newPage();
      await page.route('**/api/profiles', async (r) => {
        const got = await (await r.fetch()).json();
        got.data = got.data.map((p: { name: string }) => ({ ...p, level: 'hands-off' }));
        await r.fulfill({ json: got });
      });
      await page.goto('#/new/sample-take');
      await page.getByRole('button', { name: 'Continue' }).click();
      const row = page.locator('.summary > div').filter({ hasText: 'How often to ask' });
      await expect(row).toContainText('Hands-off');
      await expect(row).toContainText('This profile starts hands-off. You usually work guided.');
      await expect(row.getByRole('button', { name: 'Change how often to ask' })).toBeVisible();
      for (const each of await page.locator('.summary > div').all()) await onScreen(each);
      await onScreen(page.getByRole('button', { name: 'Start run' }));
      if (phone) for (const b of await row.getByRole('button').all()) expect((await touchable(b)).h).toBeGreaterThanOrEqual(44);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
      expect(await faint(page.locator('main'))).toEqual([]);
      if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/new-lowered-${width}.png` });
      await row.getByRole('button', { name: 'Work guided' }).click();
      await expect(row).toContainText('Guided');
      await expect(row).not.toContainText('This profile starts');
      if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/new-${width}.png` });
      await context.close();
    });
  }
});

// Studio polish: nothing arrives late and pushes the page, the focus ring is whole, and a small control is pressed
// on 40 px.
test.describe('nothing jumps, and what is small is easy to hit', () => {
  test.use({ viewport: { width: 1440, height: 900 } });
  const run = '#/take/sample-take/talking-head/run';

  /** What moved while the page loaded, as "what [its words]: x,y -> x,y", for the parts of the page named by `within`. */
  async function jumps(page: Page, hash: string, within: string): Promise<string[]> {
    await page.addInitScript(() => {
      const w = window as unknown as { __moved: { node: Node | null; from: string; to: string }[] };
      w.__moved = [];
      const at = (r: DOMRect) => `${Math.round(r.x * 10) / 10},${Math.round(r.y * 10) / 10}`; // a tenth: a rounded pixel hides what moved
      new PerformanceObserver((list) => {
        for (const e of list.getEntries() as unknown as { hadRecentInput: boolean; sources: { node: Node | null; previousRect: DOMRect; currentRect: DOMRect }[] }[]) {
          if (!e.hadRecentInput) for (const s of e.sources) w.__moved.push({ node: s.node, from: at(s.previousRect), to: at(s.currentRect) });
        }
      }).observe({ type: 'layout-shift', buffered: true });
    });
    // The first visit notes what this server can do. The account row is noted last, once the shared styles have answered:
    // a reload before that finds nothing noted, and then a row does arrive late.
    await page.goto(hash);
    await expect(page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Hardware' })).toBeVisible();
    await expect(page.locator('.sidebar').getByTestId('account-entry')).toBeVisible(); // its place is kept from the next visit on
    await page.reload();
    await expect(page.getByTestId('version')).toBeVisible();
    await page.waitForTimeout(600);
    return page.evaluate((sel) => (window as unknown as { __moved: { node: Node | null; from: string; to: string }[] }).__moved.flatMap((m) => {
      const el = m.node instanceof Element ? m.node : m.node?.parentElement;
      const y = (p: string) => Math.round(Number(p.split(',')[1])); // what counts is a line that goes up or down; x says why
      return el?.closest(sel) && y(m.from) !== y(m.to) ? [`${el.className} [${el.textContent!.trim().slice(0, 30)}]: ${m.from} -> ${m.to}`] : [];
    }), within);
  }

  test('the sidebar and the project list are in their place from the first picture', async ({ page }) => {
    expect(await jumps(page, '#/', '.sidebar, main.home, .display')).toEqual([]);
  });

  test('the project list says nothing about the server before the server has answered', async ({ page }) => {
    // the list came before the answer to "what can you do": for that moment the page said new projects cannot be made here
    let answer = () => {};
    const held = new Promise<void>((done) => { answer = done; });
    await page.route(/\/api\/contract/, async (route) => { await held; await route.continue(); });
    await page.goto('#/');
    await expect(page.locator('article[data-take]').first()).toBeVisible();
    await expect(page.locator('.cap-note')).toHaveCount(0);
    answer();
    await expect(page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'New project' })).toBeVisible();
    await expect(page.locator('.cap-note')).toHaveCount(0);
  });

  // #1094: the folder's name under a project is set in a second font. When that came late, the line went up by 1 px.
  test('a line of the project list does not move when its font comes late', async ({ page }) => {
    await page.route(/jetbrains.*woff2/, async (r) => { await new Promise((done) => setTimeout(done, 500)); await r.continue(); });
    await page.goto('#/', { waitUntil: 'commit' }); // the load event waits for the font: the first look has to come before it
    const line = page.locator('article[data-take="sample-take"] .meta');
    const tops = () => line.evaluate((el) => [...el.childNodes].filter((n) => n.textContent!.trim()).map((n) => { const range = document.createRange(); range.selectNodeContents(n); return range.getBoundingClientRect().y; }));
    await line.waitFor();
    const first = await tops();
    await page.evaluate(() => document.fonts.load('12px "JetBrains Mono Variable"'));
    await page.waitForTimeout(700);
    expect(await tops()).toEqual(first);
  });

  test('the project list does not move, and claims nothing, when the server says late what it can do', async ({ page }) => {
    await page.goto('#/'); // the first visit notes what this server can do
    await expect(page.locator('article[data-take]').first()).toBeVisible();
    await page.route('**/api/contract', async (r) => { await new Promise((done) => setTimeout(done, 800)); await r.continue(); });
    await page.reload();
    const card = page.locator('article[data-take]').first();
    await card.waitFor();
    const y = (await card.boundingBox())!.y;
    await expect(page.getByText('Creating projects is not available')).toHaveCount(0);
    await page.waitForTimeout(1200);
    expect((await card.boundingBox())!.y).toBe(y);
  });

  test('the parts and rows of the settings do not move when the server has answered', async ({ page }) => {
    expect(await jumps(page, '#/settings', '.sidebar, .set-row, .part, .rows')).toEqual([]);
  });

  /** The part of the focus ring of `el` that a scrolling or clipping parent cuts off, in px (0: the ring is whole). */
  const ringCut = (el: Locator) => el.evaluate((node) => {
    const cs = getComputedStyle(node);
    const out = parseFloat(cs.outlineWidth) + parseFloat(cs.outlineOffset);
    if (cs.outlineStyle === 'none' || parseFloat(cs.outlineWidth) < 2) return 99;
    const r = node.getBoundingClientRect();
    let cut = 0;
    for (let p = node.parentElement; p; p = p.parentElement) {
      const pc = getComputedStyle(p);
      const b = p.getBoundingClientRect();
      if (pc.overflowX !== 'visible') cut = Math.max(cut, b.left - (r.left - out), r.right + out - b.right);
      if (pc.overflowY !== 'visible') cut = Math.max(cut, b.top - (r.top - out), r.bottom + out - b.bottom);
    }
    return Math.max(0, Math.round(cut * 10) / 10);
  });
  async function tabTo(page: Page, el: Locator): Promise<void> {
    for (let i = 0; i < 60 && !(await el.evaluate((n) => n === document.activeElement)); i++) await page.keyboard.press('Tab');
    await expect(el).toBeFocused();
    expect(await el.evaluate((n) => n.matches(':focus-visible'))).toBe(true);
  }

  test('the focus ring is whole in the sidebar and on the filters of the project list', async ({ page }) => {
    await page.goto('#/');
    for (const el of [page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Projects' }), page.getByRole('button', { name: 'Help', exact: true }), page.getByTestId('version'), page.locator('button.chip').first(), page.locator('button.chip').nth(3)]) {
      await tabTo(page, el);
      expect(await ringCut(el), await el.innerText()).toBe(0);
    }
  });

  test('the focus ring is whole on the steps and the main action over the picture', async ({ page }) => {
    await page.goto(run);
    for (const el of [page.locator('.run-view .top .btn.primary'), page.locator('.phases button').first(), page.locator('.phases button').last()]) {
      await tabTo(page, el);
      expect(await ringCut(el), await el.innerText()).toBe(0);
    }
  });

  /** Is `el` what a press lands on, `dx` and `dy` px from its middle? */
  const hit = (el: Locator, dx: number, dy: number) => el.evaluate((node, [x, y]) => {
    const r = node.getBoundingClientRect();
    const at = document.elementFromPoint(r.left + r.width / 2 + x, r.top + r.height / 2 + y);
    return at === node || node.contains(at);
  }, [dx, dy]);

  test('a toolbar button, a tab and a switch are pressed on 40 px, and never on their neighbour', async ({ page }) => {
    await page.goto(run);
    const side = page.getByRole('button', { name: 'Hide the sidebar' });
    const bell = page.getByRole('button', { name: 'Notices' });
    for (const el of [side, bell]) for (const [dx, dy] of [[0, -19], [0, 19], [-19, 0], [19, 0]]) expect(await hit(el, dx, dy), `${dx},${dy}`).toBe(true);
    // the button beside the bell keeps all of its own 28 px
    const more = page.getByRole('button', { name: 'More: cancel run, output folder, shortcuts' });
    for (const dx of [-13, 13]) expect(await hit(more, dx, 0)).toBe(true);
    const tab = page.getByRole('tablist', { name: 'Views of this project' }).getByRole('tab', { name: 'Review' });
    for (const dy of [-19, 19]) expect(await hit(tab, 0, dy)).toBe(true);
    await page.goto('#/settings');
    const sw = page.getByRole('switch', { name: 'Sidebar as icons' });
    for (const [dx, dy] of [[0, -19], [0, 19], [-19, 0], [19, 0]]) expect(await hit(sw, dx, dy), `${dx},${dy}`).toBe(true);
    await page.mouse.click(...(await sw.boundingBox().then((b) => [b!.x + b!.width / 2, b!.y - 10] as const)));
    await expect(sw).toHaveAttribute('aria-checked', 'true');
  });

  test('keep and reject are pressed on 40 px of their row, each on its own half', async ({ page }) => {
    await page.goto('#/');
    await resetFeedback(page);
    await page.goto(review);
    const row = page.getByRole('region', { name: 'Decisions', exact: true }).locator('li.dec').nth(1);
    await row.hover();
    const keep = row.getByRole('button', { name: /^Keep / });
    const reject = row.getByRole('button', { name: /^Reject / });
    for (const dy of [-19, 19]) { expect(await hit(keep, 0, dy)).toBe(true); expect(await hit(reject, 0, dy)).toBe(true); }
    expect(await hit(keep, 11, 0)).toBe(true); // its own edge beside Reject stays its own
    expect(await hit(reject, -11, 0)).toBe(true);
  });

  test('a time in a sentence of the agent is one kind of link, and the numbers of a headline keep their width', async ({ page }) => {
    await page.goto(run);
    const time = page.locator('.msg p > button.time').first();
    await expect(time).toBeVisible();
    // it stands in the line of text: no padding of its own, no taller than the line
    expect(await time.evaluate((n) => { const p = n.parentElement!; return [getComputedStyle(n).paddingLeft, Math.round(n.getBoundingClientRect().left - p.getBoundingClientRect().left), n.getBoundingClientRect().height <= parseFloat(getComputedStyle(p).lineHeight)]; })).toEqual(['0px', 0, true]);
    expect(await page.locator('.run-view h1').first().evaluate((n) => getComputedStyle(n).fontVariantNumeric)).toBe('tabular-nums');
  });

  test('a link that looks like a button has a button’s pointer', async ({ page }) => {
    await page.goto('#/settings');
    const link = page.getByRole('link', { name: 'Read the docs' });
    const button = page.getByRole('button', { name: 'Show exactly what' });
    expect(await link.evaluate((n) => getComputedStyle(n).cursor)).toBe(await button.evaluate((n) => getComputedStyle(n).cursor));
    const rows = await page.locator('.sidebar .row').evaluateAll((all) => [...new Set(all.map((n) => getComputedStyle(n).cursor))]);
    expect(rows).toEqual(['pointer']);
  });
});
