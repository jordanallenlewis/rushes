import { expect, type Locator, type Page } from '@playwright/test';
import { open, SCREENS, STATES, type State } from './a11y-states';
import { ownServer as test } from './util';

// What a scan cannot see (#340): the way from a new project to the finished video by keyboard alone, a focus that can be
// seen everywhere and goes in the order of the page, a name for every stop, dialogs that keep the keyboard and give it
// back, text at 200 %, and less motion.

test.describe.configure({ mode: 'parallel' });

/** Where the keyboard is now: what it says of itself, whether its ring can be seen, and the part of the page it is in. */
interface Stop { id: number; name: string; role: string; ring: boolean; cut: number; hidden: boolean; part: string }
const stop = (page: Page): Promise<Stop | null> => page.evaluate(() => {
  const el = document.activeElement as HTMLElement | null;
  if (!el || el === document.body) return null;
  const ids = ((window as unknown as { __stops?: Map<Element, number> }).__stops ??= new Map());
  if (!ids.has(el)) ids.set(el, ids.size);
  const gold = (() => { const i = document.createElement('i'); i.style.color = 'var(--c-focus)'; document.body.append(i); const c = getComputedStyle(i).color; i.remove(); return c; })();
  const outlined = (e: Element, pseudo?: string) => { const s = getComputedStyle(e, pseudo); return s.outlineStyle !== 'none' && parseFloat(s.outlineWidth) >= 2; };
  // the ring is on the control, on the box a bare field stands in, or on the picture of a part; an edge that is dragged turns gold
  const holder = [el, el.closest('.field-box'), el.querySelector('.pic, span')].find((e) => e && outlined(e))
    ?? (['::before', '::after'].some((p) => outlined(el, p) || getComputedStyle(el, p).backgroundColor === gold) ? el : null);
  const thumb = el.matches('input[type="range"]') && getComputedStyle(el).outlineStyle === 'none'; // drawn on its knob, which a script cannot ask
  const palette = el.matches('[role="combobox"]') && !!el.closest('[role="dialog"]'); // the one control of the palette: its cursor shows
  // how much of the ring a pane that clips cuts off
  let cut = 0;
  if (holder) {
    const cs = getComputedStyle(holder);
    const out = outlined(holder) ? parseFloat(cs.outlineWidth) + parseFloat(cs.outlineOffset) : 0;
    const b = holder.getBoundingClientRect();
    for (let p = holder.parentElement; p; p = p.parentElement) {
      const ps = getComputedStyle(p), q = p.getBoundingClientRect();
      if (ps.overflowX !== 'visible') cut = Math.max(cut, q.left - (b.left - out), b.right + out - q.right);
      if (ps.overflowY !== 'visible') cut = Math.max(cut, q.top - (b.top - out), b.bottom + out - q.bottom);
      if (ps.position === 'fixed') break;
    }
  }
  const b = el.getBoundingClientRect();
  const over = document.elementsFromPoint(Math.min(innerWidth - 1, Math.max(0, b.x + b.width / 2)), Math.min(innerHeight - 1, Math.max(0, b.y + b.height / 2)));
  const top = over.find((e) => getComputedStyle(e).pointerEvents !== 'none');
  const land = el.closest('.skip-link, .sidebar, header.toolbar, main, .side, .notices, [role="dialog"], [role="alertdialog"], dialog') ?? document.body;
  const named = [el.getAttribute('aria-label'), ...(el.getAttribute('aria-labelledby') ?? '').split(' ').map((id) => (id ? document.getElementById(id)?.textContent : '')), ...[...((el as HTMLInputElement).labels ?? [])].map((l) => l.textContent), el.innerText, el.getAttribute('title'), el.getAttribute('placeholder')];
  return {
    id: ids.get(el)!, name: (named.find((n) => n?.trim()) ?? '').trim().replace(/\s+/g, ' ').slice(0, 60), role: el.getAttribute('role') ?? el.tagName.toLowerCase(),
    // a dialog without a control is itself what has the focus cut: Math.round(cut * 10) / 10,
    ring: !!holder || thumb || palette || el.matches('[role="dialog"]'), cut: Math.round(cut * 10) / 10,
    // another element lies over its middle (a card, a menu that stayed open): nobody sees where they are
    hidden: !!top && !el.contains(top) && !top.contains(el) && !el.parentElement?.contains(top),
    part: land.className?.toString().split(' ').find((c) => !c.startsWith('svelte')) || land.tagName.toLowerCase(),
  };
});

/** Press Tab until the focus is on `to`; on the way every stop has to show itself. */
async function tabTo(page: Page, to: Locator, most = 80): Promise<void> {
  await expect(to).toBeVisible();
  for (let i = 0; i < most; i++) {
    if (await to.evaluate((el) => el === document.activeElement)) return;
    await page.keyboard.press('Tab');
    const s = await stop(page);
    if (s) expect(s.ring, `the focus shows on “${s.name}”`).toBe(true);
  }
  throw new Error(`Tab does not reach ${to}`);
}
const lost = (page: Page) => page.evaluate(() => !document.activeElement || document.activeElement === document.body);

test.describe('by keyboard alone', () => {
  test.use({ viewport: SCREENS.desk, serverFlags: ['--speed', '60', '--signoff', '--cam-corner', '--new-runs-finish'] });
  test.beforeEach(async ({ page }) => page.emulateMedia({ reducedMotion: 'reduce' })); // a ring is there at once

  test('from a new project to the finished video and its file', async ({ page }) => {
    test.setTimeout(120_000);
    await page.addInitScript(() => {
      (window as unknown as { __pointer: number }).__pointer = 0;
      for (const kind of ['pointerdown', 'mousedown', 'touchstart']) addEventListener(kind, () => { (window as unknown as { __pointer: number }).__pointer++; }, true);
    });
    const asked = page.waitForEvent('filechooser', { timeout: 60_000 }); // from the start: the browser has to know before the window opens
    await page.goto('#/');
    await expect(page.locator('article[data-take]').first()).toBeVisible();

    // the first stop is the way past the sidebar
    await page.keyboard.press('Tab');
    const skip = page.getByRole('button', { name: 'Skip to the page' });
    await expect(skip).toBeFocused();
    await expect(skip).toHaveCSS('opacity', '1');
    await page.keyboard.press('Enter');
    await expect(page.locator('main')).toBeFocused();

    // a new project: its name, its footage, its choices, start
    await tabTo(page, page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'New project' }));
    await page.keyboard.press('Enter');
    await tabTo(page, page.getByLabel('Project name'));
    await page.keyboard.type('by-keyboard');
    await page.keyboard.press('Enter');
    await expect(page.getByRole('heading', { name: 'Add footage' })).toBeFocused();
    const choose = page.getByRole('button', { name: 'Choose files' });
    await tabTo(page, choose);
    await page.keyboard.press('Enter');
    await (await asked).setFiles({ name: 'take.mp4', mimeType: 'video/mp4', buffer: Buffer.alloc(4096) });
    await expect(page.getByTestId('take-files')).toContainText('take.mp4');
    const next = page.getByRole('button', { name: 'Continue' });
    await expect(next).toBeEnabled();
    await tabTo(page, next);
    await page.keyboard.press('Enter');
    await expect(page.getByRole('heading', { name: 'Choose how this project runs' })).toBeFocused();
    const profiles = page.getByRole('radio');
    await tabTo(page, profiles.first());
    await page.keyboard.press('ArrowDown'); // the arrows go through the profiles, Tab goes past them
    await expect(profiles.nth(1)).toBeChecked();
    await page.keyboard.press('ArrowUp');
    await expect(profiles.first()).toBeChecked();
    await tabTo(page, next);
    await page.keyboard.press('Space');
    await expect(page.getByRole('heading', { name: 'Ready to start' })).toBeFocused();
    await tabTo(page, page.getByRole('button', { name: 'Start run' }));
    await page.keyboard.press('Enter');

    // the run: the page has the focus, and its name was said
    await expect(page).toHaveURL(/#\/take\/by-keyboard\/talking-head\/run$/);
    await expect.poll(() => lost(page)).toBe(false);
    await expect(page.getByTestId('page-said')).toContainText('Rushes');
    const review = page.locator('.status-strip').getByRole('button', { name: 'Review' });
    await expect(review).toBeVisible({ timeout: 60_000 });
    await tabTo(page, review);
    await page.keyboard.press('Enter');

    // the review: keep the first decision, reject one, and use the change
    await expect(page).toHaveURL(/\/review$/);
    const rows = page.getByRole('region', { name: 'Decisions', exact: true }).locator('li.dec');
    await expect(rows.first()).toBeVisible();
    await expect.poll(() => lost(page)).toBe(false);
    await expect(page.getByTestId('page-said')).toHaveText(/^Review\. /);
    await tabTo(page, rows.nth(0).getByRole('button', { name: /^Keep / }));
    await page.keyboard.press('Space'); // Space presses the button that has the focus; it does not start the video
    await expect(rows.nth(0)).toHaveAttribute('data-state', 'kept');
    expect(await page.locator('.stage video').evaluate((v: HTMLVideoElement) => v.paused)).toBe(true);
    const caption = rows.filter({ hasText: 'Caption' }).first();
    await tabTo(page, caption.getByRole('button', { name: /^Reject / }));
    await page.keyboard.press('Enter');
    await expect(caption).toHaveAttribute('data-state', 'rejected');
    const apply = page.getByRole('button', { name: /^Apply 1 change/ });
    await tabTo(page, apply, 200);
    await page.keyboard.press('Enter');
    await expect.poll(async () => ((await (await page.request.get('api/runs', { headers: { Authorization: 'Bearer e2e' } })).json()).data as { state: string }[]).filter((r) => r.state === 'done').length, { timeout: 60_000 }).toBe(2);

    // the outputs: the arrow keys go through the tabs, Space plays, and the video is saved as a file
    const tabs = page.getByRole('tablist', { name: 'Views of this project' });
    await tabTo(page, tabs.getByRole('tab', { selected: true }), 200);
    await page.keyboard.press('End');
    await expect(tabs.getByRole('tab', { name: 'Outputs' })).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(page).toHaveURL(/\/outputs$/);
    const video = page.locator('.outputs video');
    await expect(video).toBeVisible();
    await tabTo(page, page.getByRole('button', { name: 'Play', exact: true }));
    await page.keyboard.press('Space');
    await expect.poll(() => video.evaluate((v: HTMLVideoElement) => v.paused)).toBe(false);
    await page.keyboard.press('Space');
    await tabTo(page, page.getByRole('button', { name: 'Export…' }));
    await page.keyboard.press('Enter');
    await expect(page.getByRole('menu', { name: 'Quick export' }).getByRole('menuitem').first()).toBeFocused();
    const [file] = await Promise.all([page.waitForEvent('download'), page.keyboard.press('Enter')]);
    expect(file.suggestedFilename()).toBe('master.mp4');
    expect(await page.evaluate(() => (window as unknown as { __pointer: number }).__pointer), 'nothing was pointed at').toBe(0);
  });

  test('a cut is moved with the arrow keys, and what it did is said', async ({ page }) => {
    await page.goto('#/take/sample-take/talking-head/review');
    await expect(page.locator('li.dec').first()).toBeVisible();
    await tabTo(page, page.getByRole('button', { name: 'Skip the decisions' }));
    await page.keyboard.press('Enter');
    await tabTo(page, page.getByRole('button', { name: 'Edit cuts' }), 10); // past the list in one step
    await page.keyboard.press('Space');
    const edge = page.getByRole('button', { name: 'Drag the end of piece 1' });
    await tabTo(page, edge);
    await page.keyboard.press('ArrowLeft');
    await expect(page.getByTestId('cut-said')).toHaveText(/^Piece 1 ends 0\.10 s earlier/);
    await page.keyboard.press('Shift+ArrowLeft');
    await expect(page.getByTestId('cut-said')).toHaveText(/^Piece 1 ends 0\.60 s earlier/);
    await expect(edge).toBeFocused();
    await page.keyboard.press('Escape'); // taken back: nothing changed
    await expect(page.getByTestId('cut-said')).toHaveText('Taken back');
    await expect(page.getByRole('button', { name: 'Apply', exact: true })).toBeDisabled();
    const next = page.getByRole('button', { name: 'Drag the start of piece 5' });
    for (let i = 0; i < 12; i++) await page.keyboard.press('Shift+Tab'); // back past the handles, to the playhead
    await tabTo(page, page.getByRole('slider', { name: 'Playhead' }));
    for (let i = 0; i < 3; i++) await page.keyboard.press('Shift+ArrowRight');
    await tabTo(page, next);
    for (let i = 0; i < 3; i++) await page.keyboard.press('Shift+ArrowLeft'); // out over what the cut removed there
    await page.keyboard.press('Enter');
    await expect(next).toBeFocused();
    await expect(page.getByRole('button', { name: /^Apply 1 change/ })).toBeEnabled();
  });

  test('a part the cut left out says why, and comes back, with the keyboard', async ({ page }) => {
    await page.goto('#/take/sample-take/talking-head/review');
    await expect(page.locator('li.dec').first()).toBeVisible();
    await tabTo(page, page.getByRole('button', { name: 'Skip the decisions' }));
    await page.keyboard.press('Enter');
    await tabTo(page, page.getByRole('button', { name: 'Source time' }));
    await page.keyboard.press('Enter');
    const gone = page.getByRole('group', { name: 'The whole take' }).getByRole('button', { name: /^Left out: / });
    await page.keyboard.press('Shift+Tab');
    await expect(gone.first()).toBeFocused();
    await page.keyboard.press('ArrowRight');
    await page.keyboard.press('ArrowRight');
    await expect(gone.nth(2)).toBeFocused();
    await page.keyboard.press('Enter');
    const why = page.getByRole('dialog', { name: 'Left out of the video' });
    await expect(why.getByRole('button', { name: 'Bring it back' })).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(why).toHaveCount(0);
    await expect(gone.nth(2)).toBeFocused();
    await page.keyboard.press('Enter');
    await page.keyboard.press('Enter');
    await expect(page.getByRole('button', { name: /^Apply 1 change/ })).toBeEnabled();
    expect(await lost(page)).toBe(false);
  });

  test('the camera is made larger and smaller with the arrow keys', async ({ page }) => {
    await page.goto('#/take/sample-take/talking-head/review');
    await expect(page.locator('li.dec').first()).toBeVisible();
    await tabTo(page, page.getByRole('button', { name: 'Skip the decisions' }));
    await page.keyboard.press('Enter');
    await tabTo(page, page.getByRole('button', { name: 'Arrange' }));
    await page.keyboard.press('Space');
    const size = page.getByRole('button', { name: /^Resize camera/ });
    for (let i = 0; i < 30 && !(await size.evaluate((el) => el === document.activeElement)); i++) await page.keyboard.press('Shift+Tab');
    await expect(size).toBeFocused();
    const width = async () => Number(/(\d+)%/.exec((await size.getAttribute('aria-label'))!)![1]);
    const before = await width();
    await page.keyboard.press('ArrowUp');
    await expect.poll(width).toBe(before + 2);
    await page.keyboard.press('ArrowDown');
    await expect.poll(width).toBe(before);
  });
});

// What the keyboard and the mouse do one after the other, and what a closing dialog or a disabled button leaves behind.
test.describe('keyboard and mouse together', () => {
  test.use({ viewport: SCREENS.desk });
  const REVIEW = '#/take/sample-take/talking-head/review';
  const rows = (page: Page) => page.locator('li.dec');
  const review = async (page: Page) => { await page.goto(REVIEW); await expect(rows(page).first()).toBeVisible(); };
  const more = (page: Page) => page.getByRole('button', { name: 'More: cancel run, output folder, shortcuts' });
  const current = (page: Page) => page.locator('li.dec.current').getAttribute('data-id');

  test('the keys are the page’s as soon as the shortcut sheet closes, and its own key closes it', async ({ page }) => {
    await review(page);
    await page.keyboard.press('ArrowDown');
    await page.keyboard.press('?');
    const sheet = page.getByRole('dialog', { name: 'Keyboard shortcuts' });
    await expect(sheet).toBeVisible();
    await page.keyboard.press('Escape');
    await page.keyboard.press('n');
    await page.keyboard.type('more air here');
    await expect(page.getByLabel('Note at the playhead')).toHaveValue('more air here');
    await expect(page.locator('li.dec:not([data-state="open"])')).toHaveCount(0);
    await page.keyboard.press('Escape');
    await page.locator('main').focus();
    await page.keyboard.press('?');
    await expect(sheet).toBeVisible();
    await page.keyboard.press('?');
    await expect(sheet).toHaveCount(0);
  });

  test('after a click on a tab the arrows are the view’s', async ({ page }) => {
    await page.goto('#/take/sample-take/talking-head/run');
    await page.getByRole('tab', { name: 'Review' }).click();
    await expect(rows(page).first()).toBeVisible();
    const before = await current(page);
    await page.keyboard.press('ArrowDown');
    await expect.poll(() => current(page)).not.toBe(before);
    await expect(page).toHaveURL(/review$/);
  });

  test('an edge the keys carry is not lost to the mouse', async ({ page }) => {
    await review(page);
    await page.getByRole('button', { name: 'Edit cuts' }).click();
    const head = page.getByRole('slider', { name: 'Playhead' });
    await head.focus();
    for (let i = 0; i < 3; i++) await page.keyboard.press('Shift+ArrowRight');
    await page.getByRole('button', { name: 'Drag the start of piece 5' }).focus();
    for (let i = 0; i < 3; i++) await page.keyboard.press('Shift+ArrowLeft');
    const said = await page.getByTestId('cut-said').textContent();
    expect(said).toMatch(/Enter puts it here/);
    const lane = (await page.locator('.lane.wave').boundingBox())!;
    await page.mouse.move(lane.x + 60, lane.y + 10);
    await page.mouse.move(lane.x + 90, lane.y + 12);
    await expect(page.locator('.handle.moved')).toHaveCount(1); // still where the keys carried it
    await page.mouse.click(lane.x + 90, lane.y + 12); // going on puts it down
    await expect(page.getByRole('button', { name: /^Apply 1 change/ })).toBeEnabled();
  });

  test('the menu of a fresh review takes the focus, keeps it after Undo, and Space presses in it', async ({ page }) => {
    await review(page);
    await more(page).focus();
    await page.keyboard.press('Enter');
    const item = page.getByRole('menuitem');
    await expect(item.filter({ hasText: 'History of the edit' }).or(item.filter({ hasText: 'Run again' })).first()).toBeFocused(); // Undo and Redo cannot be used
    await page.keyboard.press('Escape');
    await expect(page.getByRole('menu')).toHaveCount(0);
    await expect(more(page)).toBeFocused();
    await page.locator('main').focus();
    await page.keyboard.press('ArrowDown');
    await page.keyboard.press('r');
    await more(page).focus();
    await page.keyboard.press('Enter');
    await expect(item.filter({ hasText: 'Undo' })).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(item.filter({ hasText: 'Undo' })).toBeDisabled();
    await expect.poll(() => page.evaluate(() => document.activeElement?.getAttribute('role'))).toBe('menuitem');
    await page.keyboard.press('Escape');
    // opened with the mouse, Space still presses the entry the arrows are on
    await more(page).click();
    await page.keyboard.press('End');
    await page.keyboard.press('ArrowUp');
    await expect(item.filter({ hasText: 'Keyboard shortcuts' })).toBeFocused();
    await page.keyboard.press('Space');
    await expect(page.getByRole('dialog', { name: 'Keyboard shortcuts' })).toBeVisible();
    expect(await page.locator('.stage video').evaluate((v: HTMLVideoElement) => v.paused)).toBe(true);
  });

  test('a click on the words in a menu does not close it', async ({ page }) => {
    await review(page);
    await more(page).click();
    await page.locator('summary', { hasText: 'How often to ask' }).click();
    await page.keyboard.press('Tab');
    await page.getByText('Hands-off never stops.').click();
    await expect(page.getByRole('menu')).toBeVisible();
  });

  test('another run of the project takes the focus and is said', async ({ page }) => {
    await page.goto('#/take/sample-take/talking-head/run');
    const runs = page.getByRole('button', { name: /^Run: Talking head/ });
    await runs.focus();
    await page.keyboard.press('Enter');
    await page.keyboard.press('ArrowDown');
    await page.keyboard.press('Enter');
    await expect(page).toHaveURL(/screen-tutorial\/run$/);
    await expect.poll(() => lost(page)).toBe(false);
    await expect(page.getByTestId('page-said')).not.toHaveText('');
  });

  test.describe('while a run goes', () => {
    test.use({ serverFlags: ['--speed', '0.5', '--signoff', '--cam-corner'] });
    test('Pause keeps the focus, and is Resume', async ({ page }) => {
      await open(page, STATES.find((s) => s.name === 'run, going')!);
      const strip = page.locator('.status-strip');
      await strip.getByRole('button', { name: 'Pause' }).focus();
      await page.keyboard.press('Enter');
      await expect(strip.getByRole('button', { name: 'Resume' })).toBeFocused();
      await page.keyboard.press('Enter');
      await expect(strip.getByRole('button', { name: 'Pause' })).toBeFocused();
    });
  });

  test('on the storyboard the focus goes along with the part, and Space plays', async ({ page }) => {
    await open(page, STATES.find((s) => s.name === 'storyboard')!);
    const part = page.locator('button.part');
    await part.first().focus();
    await page.keyboard.press('ArrowRight');
    await page.keyboard.press('ArrowRight');
    await expect(part.nth(2)).toBeFocused();
    await expect(part.nth(2)).toHaveAttribute('aria-current', 'true');
    await page.keyboard.press('Space');
    await expect(page.locator('[data-command="board.play"]')).toHaveAccessibleName('Pause');
  });

  for (const [width, times] of [[1000, 2], [390, 1]] as const) {
    test(`the list of runs is inside the window at ${width} px and ${times * 100} % text, and gives the focus back`, async ({ page }) => {
      await page.setViewportSize({ width, height: 800 });
      await textSize(page, times);
      await page.goto('#/take/sample-take/talking-head/run');
      await more(page).click();
      await page.getByRole('menuitem', { name: /^Change profile/ }).click();
      const list = page.getByRole('listbox', { name: 'Runs of this project' });
      const box = (await list.boundingBox())!;
      expect(box.x).toBeGreaterThanOrEqual(0);
      expect(box.x + box.width).toBeLessThanOrEqual(width);
      await page.keyboard.press('Escape');
      await expect(list).toHaveCount(0);
      await expect(more(page)).toBeFocused();
    });
  }

  test('larger text leaves the picture its room: the inspector waits, and a high timeline is not higher', async ({ page }) => {
    await page.setViewportSize({ width: 1600, height: 950 });
    await textSize(page, 1.25);
    await page.addInitScript(() => localStorage.setItem('rushes.timeline.height', '360'));
    await review(page);
    await expect(page.locator('.side.open')).toHaveCount(0); // it would lie over the picture
    expect((await page.locator('.tl').boundingBox())!.height).toBeLessThanOrEqual(362);
  });
});

// Every dialog over the page: Tab goes round inside it, Escape closes it, and the focus is somewhere afterwards.
const DIALOGS = ['projects, rename', 'projects, delete', 'run, where steps run', 'run, a question first', 'outputs, a picture at full size', 'hardware, add a device', 'profiles, save as', 'styles, get one', 'styles, report one', 'the command palette', 'the keyboard shortcuts', 'the navigation of a phone'];
for (const name of DIALOGS) {
  const state = STATES.find((s) => s.name === name)!;
  test.describe(() => {
    test.use({ viewport: SCREENS[state.only ?? 'desk'], ...(state.flags ? { serverFlags: state.flags } : {}) });
    test(`${name}: the dialog keeps the keyboard and gives it back`, async ({ page }) => {
      await page.emulateMedia({ reducedMotion: 'reduce' });
      await open(page, state);
      const dialog = page.locator('[aria-modal="true"]');
      await expect(dialog).toBeVisible();
      const inside = () => dialog.evaluate((el) => el.contains(document.activeElement));
      await expect.poll(inside).toBe(true);
      // Tab reaches every control in it that can be used
      const count = await dialog.evaluate((el) => [...el.querySelectorAll<HTMLElement>('a[href], button, input, select, textarea, summary')].filter((c) => c.tabIndex >= 0 && !c.matches(':disabled') && c.checkVisibility()).length);
      const seen = new Set<number>();
      for (let i = 0; i < count + 2; i++) {
        await page.keyboard.press('Tab');
        expect(await inside(), `after ${i + 1} times Tab`).toBe(true);
        const s = await stop(page);
        if (s) seen.add(s.id);
      }
      expect(seen.size).toBeGreaterThanOrEqual(Math.max(1, count));
      await page.keyboard.press('Shift+Tab');
      expect(await inside()).toBe(true);
      await page.keyboard.press('Escape');
      await expect(dialog).toHaveCount(0);
      await expect.poll(() => lost(page), 'the focus is on something again').toBe(false);
    });
  });
}

/**
 * The words and controls that are cut off, pushed out of the window or laid outside their button. `dots`: a long name
 * that ends in dots is no fault (as at the usual size); without it every word has to be there.
 */
const cutOff = (page: Page, dots = false): Promise<string[]> => page.evaluate((dots) => {
  const out = new Set<string>();
  if (document.documentElement.scrollWidth > innerWidth) out.add(`the page scrolls sideways by ${document.documentElement.scrollWidth - innerWidth} px`);
  const scrolls = (s: string) => /auto|scroll/.test(s);
  for (const el of document.querySelectorAll<HTMLElement>('body *')) {
    if (el instanceof SVGElement || !el.checkVisibility({ visibilityProperty: true, opacityProperty: true })) continue;
    // left out: what is drawn to scale (the timeline's strip), and what only a screen reader reads
    if (el.closest('.sr-only, .sr, [aria-hidden="true"], .skip-link, .tl .strip, video')) continue;
    if (![...el.childNodes].some((n) => n.nodeType === 3 && n.textContent!.trim())) continue;
    const box = el.getBoundingClientRect();
    if (box.width < 2 || box.height < 4) continue;
    const say = (what: string) => out.add(`${what}: <${el.tagName.toLowerCase()} class="${[...el.classList].filter((c) => !c.startsWith('svelte')).join(' ')}"> ${el.textContent!.trim().replace(/\s+/g, ' ').slice(0, 50)}`);
    const cs = getComputedStyle(el);
    if (dots && [el, el.parentElement!].some((e) => getComputedStyle(e).textOverflow === 'ellipsis')) continue;
    if (cs.overflowX !== 'visible' && !scrolls(cs.overflowX) && el.scrollWidth > el.clientWidth + 1) say('cut at its side');
    if (cs.overflowY !== 'visible' && !scrolls(cs.overflowY) && el.scrollHeight > el.clientHeight + 3) say('cut below');
    const range = document.createRange();
    range.selectNodeContents(el);
    for (const hidden of el.querySelectorAll('.sr-only')) range.setEndBefore(hidden);
    const text = range.getBoundingClientRect();
    const control = el.closest('button, .btn, summary')?.getBoundingClientRect();
    if (control && text.height && (text.top < control.top - 3 || text.bottom > control.bottom + 3 || text.right > control.right + 3 || text.left < control.left - 3)) say('outside its button');
    let reached = false; // a pane that scrolls sideways or down brings it back
    for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
      const ps = getComputedStyle(p), q = p.getBoundingClientRect();
      if (scrolls(ps.overflowX)) { reached = true; break; }
      if (ps.overflowX !== 'visible' && text.right > q.right + 3) { say('cut by the pane beside it'); reached = true; break; }
      if (scrolls(ps.overflowY)) break;
      if (ps.overflowY !== 'visible' && text.bottom > q.bottom + 4) { say('cut by the pane under it'); reached = true; break; }
      if (ps.position === 'fixed') break;
    }
    if (!reached && (text.right > innerWidth + 3 || text.left < -3)) say('outside the window');
  }
  return [...out];
}, dots);
/** Words that stay small although somebody asked for text twice as large: the smallest text here is 11 px, so 22 px then. */
const stillSmall = (page: Page): Promise<string[]> => page.evaluate(() => [...new Set([...document.querySelectorAll<HTMLElement>('body *')]
  .filter((el) => !(el instanceof SVGElement) && el.checkVisibility() && [...el.childNodes].some((n) => n.nodeType === 3 && n.textContent!.trim()) && !el.closest('.screen')) // .screen: the captions of the video itself
  .filter((el) => parseFloat(getComputedStyle(el).fontSize) < 21.9)
  .map((el) => `${getComputedStyle(el).fontSize}: ${el.textContent!.trim().replace(/\s+/g, ' ').slice(0, 40)}`))]);
/** The text size somebody sets in the browser (its usual 16 px is 1). */
async function textSize(page: Page, times: number): Promise<void> {
  const cdp = await page.context().newCDPSession(page);
  await cdp.send('Page.enable');
  await cdp.send('Page.setFontSizes', { fontSizes: { standard: 16 * times, fixed: Math.round(13 * times) } });
}

/** Tab from the first stop to the last: what is wrong with the focus on the way, and what moves although it should not. */
async function walk(page: Page, state: State): Promise<string[]> {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.addInitScript(() => {
    const smooth = ((window as unknown as { __smooth: string[] }).__smooth = []);
    for (const [proto, name] of [[Element.prototype, 'scrollTo'], [Element.prototype, 'scrollBy'], [Element.prototype, 'scrollIntoView'], [window, 'scrollTo']] as const) {
      const was = (proto as unknown as Record<string, (...a: unknown[]) => void>)[name];
      (proto as unknown as Record<string, unknown>)[name] = function (this: unknown, ...a: unknown[]) { if ((a[0] as { behavior?: string } | undefined)?.behavior === 'smooth') (smooth as string[]).push(name); return was.apply(this, a); };
    }
  });
  await open(page, state);
  const wrong: string[] = [];
  const parts: string[] = [];
  const seen = new Set<number>();
  for (let i = 0, tops = 0; i < 260 && tops < 2; i++) {
    await page.keyboard.press('Tab');
    const s = await stop(page);
    if (!s) { tops++; parts.push('|'); continue; } // past the last stop, and round to the first
    if (seen.has(s.id)) break;
    seen.add(s.id);
    if (!s.name) wrong.push(`no name: ${s.role} in ${s.part}`);
    if (!s.ring) wrong.push(`no ring to see: ${s.role} “${s.name}”`);
    if (s.cut > 1.5) wrong.push(`its ring is cut by ${s.cut} px: ${s.role} “${s.name}”`);
    if (s.hidden) wrong.push(`something lies over it: ${s.role} “${s.name}”`);
    if (parts.at(-1) !== s.part) parts.push(s.part);
  }
  expect(seen.size).toBeGreaterThan(0);
  // the sidebar, the toolbar, the page, the pane beside it: each is gone through once, in one go
  const round = parts.join(' ').split('|').map((p) => p.trim().split(' ').filter(Boolean));
  for (const part of ['sidebar', 'toolbar', 'main', 'side']) {
    const times = round.flat().filter((p) => p === part).length;
    if (times > (round.length > 1 ? 2 : 1)) wrong.push(`the focus comes back to the ${part}: ${parts.join(' > ')}`);
  }
  const moving = await page.evaluate(() => document.getAnimations().filter((a) => a.playState === 'running' && Number(a.effect?.getComputedTiming().activeDuration ?? 0) > 20).map((a) => `it moves: ${(a.effect as KeyframeEffect).target?.className}`));
  const smooth = await page.evaluate(() => (window as unknown as { __smooth: string[] }).__smooth.map((n) => `it glides: ${n}`));
  return [...new Set([...wrong, ...moving, ...smooth])];
}

for (const state of STATES) {
  test.describe(() => {
    test.use({ viewport: SCREENS[state.only ?? 'desk'], ...(state.flags ? { serverFlags: state.flags } : {}) });

    test(`${state.name}: the focus is seen, in order, and every stop has a name; nothing moves with less motion`, async ({ page }) => {
      expect(await walk(page, state)).toEqual([]);
    });

    test(`${state.name}: with text at 200 % or the page at 200 % nothing is cut`, async ({ page }) => {
      await page.emulateMedia({ reducedMotion: 'reduce' });
      if (state.only !== 'phone') await page.setViewportSize({ width: 1440, height: 900 });
      await textSize(page, 2);
      await open(page, state);
      expect(await stillSmall(page), 'the text is twice as large').toEqual([]);
      expect(await cutOff(page), 'text twice as large').toEqual([]);
      // the page zoomed in to 200 %: the window has half its width and height
      if (state.only === 'phone') return;
      await textSize(page, 1);
      await page.setViewportSize({ width: 720, height: 450 });
      await expect.poll(() => page.evaluate(() => document.documentElement.dataset.text ?? 'usual')).toBe('usual');
      expect(await cutOff(page, true), 'the page at 200 %').toEqual([]);
    });
  });
}

// On a phone too, at the usual size and with text twice as large.
for (const state of STATES.filter((s) => s.only !== 'desk')) {
  test.describe(() => {
    test.use({ viewport: SCREENS.phone, hasTouch: true, isMobile: true, ...(state.flags ? { serverFlags: state.flags } : {}) });
    test(`${state.name}, on a phone: nothing is cut, also with text at 200 %`, async ({ page }) => {
      await page.emulateMedia({ reducedMotion: 'reduce' });
      await open(page, state);
      expect(await cutOff(page, true), 'at the usual size').toEqual([]);
      await textSize(page, 2);
      await page.evaluate(() => dispatchEvent(new Event('resize'))); // a phone tells a page nothing about it: the next turn or focus does
      await expect.poll(() => page.evaluate(() => document.documentElement.dataset.text)).toBe('large');
      expect(await stillSmall(page), 'the text is twice as large').toEqual([]);
      expect(await cutOff(page), 'text twice as large').toEqual([]);
    });
  });
}

// The same in a small window (a desk's window zoomed in): the pages stand in one column, with a bar at the foot.
const PAGES = ['projects, as cards', 'new project, choices', 'new project, start', 'storyboard, one part', 'run, finished', 'run, failed', 'review', 'review, picture tools', 'outputs, the video', 'hardware', 'profiles', 'styles, one style', 'settings, general', 'settings, shortcuts', 'setup, hardware'];
for (const name of PAGES) {
  const state = STATES.find((s) => s.name === name)!;
  test.describe(() => {
    test.use({ viewport: { width: 560, height: 700 }, ...(state.flags ? { serverFlags: state.flags } : {}) });
    test(`${name}, in a small window: the focus is seen and in order`, async ({ page }) => {
      expect(await walk(page, state)).toEqual([]);
    });
  });
}
