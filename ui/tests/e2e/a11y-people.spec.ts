import { expect, type Locator, type Page } from '@playwright/test';
import { open, SCREENS, STATES, type State } from './a11y-states';
import { ownServer as test, seekOverview } from './util';

// What a scan cannot see (#340): the way from a new project to the finished video by keyboard alone, a focus that can be
// seen everywhere and goes in the order of the page, a name for every stop, dialogs that keep the keyboard and give it
// back, text at 200 %, and less motion.

test.describe.configure({ mode: 'parallel' });

/** Notes every scroll that is asked to glide and every video that starts. Runs in the page before anything else. */
function watchGlides() {
  const smooth = ((window as unknown as { __smooth: string[] }).__smooth = []);
  const played = ((window as unknown as { __played: string[] }).__played = []) as string[];
  document.addEventListener('play', (e) => played.push((e.target as Element).getAttribute('aria-label') ?? (e.target as Element).className), true);
  for (const [proto, name] of [[Element.prototype, 'scrollTo'], [Element.prototype, 'scrollBy'], [Element.prototype, 'scrollIntoView'], [window, 'scrollTo']] as const) {
    const was = (proto as unknown as Record<string, (...a: unknown[]) => void>)[name];
    (proto as unknown as Record<string, unknown>)[name] = function (this: unknown, ...a: unknown[]) { if ((a[0] as { behavior?: string } | undefined)?.behavior === 'smooth') (smooth as string[]).push(name); return was.apply(this, a); };
  }
}

/** Where the keyboard is now: what it says of itself, whether its ring can be seen, and the part of the page it is in. */
interface Stop { id: number; name: string; role: string; ring: boolean; cut: number; hidden: boolean; part: string; more: string; knob: boolean; pale: number; x: number; y: number; w: number; h: number; round: boolean; panes: { id: number; x: number; y: number }[] }
const stop = (page: Page): Promise<Stop | null> => page.evaluate(() => {
  const el = document.activeElement as HTMLElement | null;
  if (!el || el === document.body) return null;
  const w = window as unknown as { __last?: Element };
  const round = !!w.__last && (!w.__last.checkVisibility() || !!(el.compareDocumentPosition(w.__last) & Node.DOCUMENT_POSITION_FOLLOWING)); // it stands earlier in the page than the stop before (a dialog went round), or its menu closed
  w.__last = el;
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
  // the ring against what it lies on: 21 where that is a picture, which has no one colour
  const canvas = document.createElement('canvas').getContext('2d', { willReadFrequently: true })!;
  const rgba = (c: string) => { canvas.clearRect(0, 0, 1, 1); canvas.fillStyle = c; canvas.fillRect(0, 0, 1, 1); return [...canvas.getImageData(0, 0, 1, 1).data]; };
  const light = (c: number[]) => { const [r, g, b] = c.map((v) => (v / 255 <= 0.03928 ? v / 255 / 12.92 : ((v / 255 + 0.055) / 1.055) ** 2.4)); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
  let pale = 21;
  const pseudo = holder && !outlined(holder) ? (['::before', '::after'] as const).find((p) => outlined(holder, p)) : undefined;
  if (holder && (outlined(holder) || pseudo)) {
    const cs = getComputedStyle(holder, pseudo);
    let under: HTMLElement | null = parseFloat(cs.outlineOffset) < 0 ? (holder as HTMLElement) : holder.parentElement;
    while (under && rgba(getComputedStyle(under).backgroundColor)[3] < 250) under = under.parentElement;
    const ring = rgba(cs.outlineColor);
    const [a, c] = [light(ring), light(under ? rgba(getComputedStyle(under).backgroundColor) : [0, 0, 0])].sort((p, q) => q - p);
    const h = holder.getBoundingClientRect();
    const picture = !!holder.querySelector('img, video') || document.elementsFromPoint(h.left + h.width / 2, h.bottom - 1).some((e) => e.matches('img, video, canvas'));
    if (ring[3] < 200) pale = 1; else if (!picture) pale = Math.round(((a + 0.05) / (c + 0.05)) * 10) / 10;
  }
  const b = el.getBoundingClientRect();
  const panes: { id: number; x: number; y: number }[] = []; // the panes that scroll it, from the nearest out, with how far each has scrolled
  for (let p = el.parentElement; p; p = p.parentElement) {
    if (p.scrollHeight <= p.clientHeight && p.scrollWidth <= p.clientWidth) continue;
    if (!ids.has(p)) ids.set(p, ids.size);
    panes.push({ id: ids.get(p)!, x: p.scrollLeft, y: p.scrollTop });
  }
  const over = document.elementsFromPoint(Math.min(innerWidth - 1, Math.max(0, b.x + b.width / 2)), Math.min(innerHeight - 1, Math.max(0, b.y + b.height / 2)));
  const top = over.find((e) => getComputedStyle(e).pointerEvents !== 'none');
  const parts = { skip: '.skip-link:not(main *)', dialog: '[role="dialog"], [role="alertdialog"], dialog', side: '.side', notices: '.notices', sidebar: '.sidebar', toolbar: 'header.toolbar', main: 'main', foot: '.phone-tabs, .tabbar' };
  const named = [el.getAttribute('aria-label'), ...(el.getAttribute('aria-labelledby') ?? '').split(' ').map((id) => (id ? document.getElementById(id)?.textContent : '')), ...[...((el as HTMLInputElement).labels ?? [])].map((l) => l.textContent), el.innerText, el.getAttribute('title'), el.getAttribute('placeholder')];
  return {
    id: ids.get(el)!, name: (named.find((n) => n?.trim()) ?? '').trim().replace(/\s+/g, ' ').slice(0, 60), role: el.getAttribute('role') ?? el.tagName.toLowerCase(),
    // a dialog without a control is itself what has the focus
    ring: !!holder || thumb || palette || el.matches('[role="dialog"]'), cut: Math.round(cut * 10) / 10,
    // another element lies over its middle (a card, a menu that stayed open): nobody sees where they are
    hidden: !!top && !el.contains(top) && !top.contains(el) && !el.parentElement?.contains(top),
    // what tells it from another of its name: its description, or the group it is a choice of
    more: [...(el.getAttribute('aria-describedby') ?? '').split(' ').map((id) => (id && document.getElementById(id)?.textContent) || ''), el.matches('[type="radio"], [role="radio"]') ? el.closest('fieldset, [role="radiogroup"]')?.querySelector('legend')?.textContent ?? el.closest('[role="radiogroup"]')?.getAttribute('aria-label') ?? '' : ''].join(' ').trim().slice(0, 60),
    knob: thumb, pale, x: b.x, y: b.y, w: b.width, h: b.height, round, panes,
    part: Object.entries(parts).find(([, q]) => el.closest(q))?.[0] ?? 'page',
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
/** Whatever a frame or two later still does something to the focus has done it. */
const frames = (page: Page) => page.evaluate(() => new Promise<void>((done) => { let n = 4; const next = () => (n-- ? requestAnimationFrame(next) : done()); next(); }));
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
    await expect(page.getByRole('navigation', { name: 'Main' }).locator('[aria-current="page"]')).toHaveText(/New project/);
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
    await expect(page.getByTestId('page-said')).toHaveAttribute('aria-live', 'polite');
    await expect(page.locator('.status-strip .say')).toHaveAttribute('aria-live', 'polite'); // what goes on is said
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
    await expect(page.getByTestId('cut-said')).toHaveAttribute('aria-live', 'polite');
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

  test('a shape is drawn on the picture with the arrow keys', async ({ page }) => {
    await open(page, STATES.find((x) => x.name === 'review, a mark on the picture')!);
    const layer = page.getByTestId('marks');
    for (let i = 0; i < 6 && !(await layer.evaluate((el) => el === document.activeElement)); i++) await page.keyboard.press('Shift+Tab');
    for (let i = 0; i < 20 && !(await layer.evaluate((el) => el === document.activeElement)); i++) await page.keyboard.press('Shift+Tab');
    await expect(layer).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(page.getByTestId('mark-said')).toHaveAttribute('aria-live', 'polite');
    await expect(page.getByTestId('mark-said')).toHaveText('circle, 40 % from the left, 40 % from the top, 20 % wide, 20 % high');
    await page.keyboard.press('ArrowRight');
    await page.keyboard.press('Shift+ArrowDown');
    await expect(page.getByTestId('mark-said')).toHaveText('circle, 42 % from the left, 40 % from the top, 20 % wide, 22 % high');
    await expect(layer.locator('ellipse.draft')).toHaveCount(1);
    await page.keyboard.press('Delete');
    await expect(layer.locator('.draft')).toHaveCount(0);
  });

  test('decisions at one second are told apart by name', async ({ page }) => {
    await open(page, STATES.find((x) => x.name === 'review')!);
    await expect(page.getByRole('button', { name: 'Keep Removed 0:12, 2 of 3' })).toHaveCount(1);
  });

  test('a name that cannot be says why at its field', async ({ page }) => {
    await open(page, STATES.find((x) => x.name === 'new project, a name that cannot be')!);
    const field = page.getByLabel('Project name');
    await expect(field).toHaveAttribute('aria-invalid', 'true');
    await expect(field).toHaveAccessibleDescription(/\S/);
    await expect(field).toBeFocused();
  });

  test('an arrow drawn with the keys points anywhere', async ({ page }) => {
    await open(page, STATES.find((x) => x.name === 'review, a mark on the picture')!);
    await page.getByRole('radio', { name: 'Arrow' }).click();
    await page.getByTestId('marks').focus();
    await page.keyboard.press('Enter');
    for (let i = 0; i < 15; i++) await page.keyboard.press('Shift+ArrowLeft');
    await expect(page.getByTestId('mark-said')).toHaveText('arrow, from 40 % across and 40 % down, to 30 % across and 60 % down');
    // and never at nothing
    for (let i = 0; i < 5; i++) await page.keyboard.press('Shift+ArrowRight');
    for (let i = 0; i < 12; i++) await page.keyboard.press('Shift+ArrowUp');
    await expect(page.getByTestId('mark-said')).not.toHaveText('arrow, from 40 % across and 40 % down, to 40 % across and 40 % down');
  });

  test('a graphic on the timeline is moved and made longer with the arrow keys', async ({ page }) => {
    await open(page, STATES.find((x) => x.name === 'review, layers on the timeline')!);
    const graphic = page.locator('[data-mark^="graphic:"]').first();
    await tabTo(page, graphic, 260);
    await page.keyboard.press('Shift+ArrowRight');
    await page.keyboard.press('ArrowUp');
    await expect(page.getByTestId('cut-said')).toHaveText(/ at 0:0\d\.\d+ for \d+\.\d s, Enter puts it here$/);
    await page.keyboard.press('Enter');
    await expect(graphic).toBeFocused();
    await expect(page.getByRole('button', { name: /^Apply 1 change/ })).toBeEnabled();
  });

  // What the keys carry is no change yet: Undo takes it back first, and whatever comes after goes on from where it is.
  const apply = (page: Page, n: number) => page.getByRole('button', { name: n ? new RegExp(`^Apply ${n} change`) : 'Apply', exact: !n });
  const edge = async (page: Page) => {
    await page.goto('#/take/sample-take/talking-head/review');
    await expect(page.locator('li.dec').first()).toBeVisible();
    await page.getByRole('button', { name: 'Edit cuts' }).click();
    const it = page.getByRole('button', { name: 'Drag the start of piece 5' });
    await page.getByRole('slider', { name: 'Playhead' }).focus();
    for (let i = 0; i < 3; i++) await page.keyboard.press('Shift+ArrowRight');
    await tabTo(page, it);
    return { it, carry: async () => { for (let i = 0; i < 4; i++) await page.keyboard.press('Shift+ArrowLeft'); }, nudge: () => page.keyboard.press('ArrowLeft'), what: 'edges' };
  };
  const layer = async (page: Page) => {
    await open(page, STATES.find((x) => x.name === 'review, layers on the timeline')!);
    const it = page.locator('[data-mark^="graphic:"]').first();
    await tabTo(page, it, 260);
    return { it, carry: () => page.keyboard.press('Shift+ArrowRight'), nudge: () => page.keyboard.press('ArrowRight'), what: 'time' };
  };
  const held = (page: Page) => expect(page.getByTestId('cut-said')).toHaveText(/Enter puts it here$/);
  for (const [name, start] of [['an edge', edge], ['a layer', layer]] as const) {
    test(`${name} the keys carry: Undo takes it back before it undoes a change, and nothing comes back`, async ({ page }) => {
      const { it, carry, nudge } = await start(page);
      await carry();
      await held(page);
      await page.keyboard.press('Control+z'); // nothing else to undo
      await expect(page.getByTestId('cut-said')).toHaveText('Taken back');
      await expect(it).toBeFocused();
      await page.keyboard.press('Tab');
      await expect(apply(page, 0)).toBeDisabled();
      await tabTo(page, it, 260);
      await carry();
      await page.keyboard.press('Enter');
      await expect(apply(page, 1)).toBeEnabled();
      await nudge();
      await held(page);
      await page.keyboard.press('Control+z'); // what is carried
      await expect(page.getByTestId('cut-said')).toHaveText('Taken back');
      await expect(apply(page, 1)).toBeEnabled();
      await page.keyboard.press('Control+z'); // the change
      await expect(apply(page, 0)).toBeDisabled();
      await page.keyboard.press('Tab');
      await page.keyboard.press('Tab');
      await expect(apply(page, 0)).toBeDisabled();
    });

    test(`${name} the keys carry is put down before it is saved, and is there after a reload`, async ({ page }) => {
      const { it, carry, what } = await start(page);
      await carry();
      await held(page);
      const saved = page.waitForRequest((r) => r.method() === 'POST' && /\/feedback(\?|$)/.test(r.url()));
      await page.keyboard.press('Control+s');
      expect(JSON.stringify(((await saved).postDataJSON() as { decisions: unknown[] }).decisions)).toContain(`"${what}"`);
      await expect(page.getByTestId('cut-said')).toHaveText('');
      await expect(page.getByText('Feedback saved').first()).toBeVisible();
      await expect(it).toBeFocused();
      await page.reload();
      await expect(apply(page, 1)).toBeEnabled();
    });
  }

  test('a key pressed while a layer is carried acts on the decision and the time it was pressed at', async ({ page }) => {
    const { it, carry } = await layer(page);
    const current = page.locator('li.dec.current');
    await page.locator('li.dec', { hasText: 'Removed' }).first().locator('.body').click();
    const id = await current.getAttribute('data-id');
    await tabTo(page, it, 260);
    await carry();
    await held(page);
    const time = page.getByRole('slider', { name: 'Playhead' });
    const at = await time.getAttribute('aria-valuetext');
    await page.keyboard.press('Control+s');
    await expect(apply(page, 1)).toBeEnabled();
    await expect(time).toHaveAttribute('aria-valuetext', at!);
    await it.focus();
    await carry();
    await page.keyboard.press('r');
    await expect(page.locator('li.dec[data-state="rejected"]')).toHaveCount(1);
    await expect(page.locator('li.dec[data-state="rejected"]')).toHaveAttribute('data-id', id!);
    await expect(apply(page, 2)).toBeEnabled();
  });

  test('Space plays on a layer, and Enter picks it', async ({ page }) => {
    const { it } = await layer(page);
    await page.keyboard.press('Space');
    await expect(page.locator('[data-command="review.play"]').first()).toHaveAccessibleName(/Pause/);
    await expect(it).toBeFocused();
    await page.keyboard.press('Space');
    await page.keyboard.press('Enter');
    await expect(it).toHaveClass(/current/);
  });

  test('Space plays on the edge of a piece and on a link, and Enter still follows the link', async ({ page }) => {
    const { it } = await edge(page);
    const plays = () => page.locator('.stage video').evaluate((v: HTMLVideoElement) => !v.paused);
    await page.keyboard.press('Space');
    await expect.poll(plays).toBe(true);
    await page.keyboard.press('Space');
    await expect.poll(plays).toBe(false);
    await expect(it).toBeFocused();
    await tabTo(page, page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Profiles' }), 260);
    await page.keyboard.press('Space');
    await expect.poll(plays).toBe(true);
    await page.keyboard.press('Enter');
    await expect(page).toHaveURL(/profiles/);
  });

  for (const by of ['Tab', 'the arrow keys', 'the arrow keys after a click']) test(`a list that gets shorter keeps the row in sight that ${by} led to`, async ({ page }) => {
    let answer = () => {};
    const asked = new Promise<void>((done) => { answer = done; });
    await page.route('**/feedback/apply*', async (r) => { await asked; await r.continue(); }); // what Apply would make again: a line over the list
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await open(page, STATES.find((x) => x.name === 'review, with a change')!);
    const under = () => page.evaluate(() => document.activeElement!.getBoundingClientRect().bottom - document.querySelector('.dl ol')!.getBoundingClientRect().bottom);
    await page.locator('li.dec .body').first()[by.endsWith('click') ? 'click' : 'focus']();
    // to a row that ends where the list ends
    for (let i = 0; i < 200 && !((await page.evaluate(() => !!document.activeElement?.closest('.dl ol'))) && (await under()) > -20); i++) await page.keyboard.press(by === 'Tab' ? 'Tab' : 'ArrowDown');
    expect(await page.evaluate(() => !!document.activeElement?.closest('.dl ol'))).toBe(true);
    expect(await under()).toBeLessThanOrEqual(0);
    answer();
    await expect(page.locator('.effect')).toBeVisible();
    await expect.poll(under).toBeLessThanOrEqual(0);
    // somebody who scrolls it away means to: a window made lower does not bring it back
    const list = page.locator('.dl ol');
    await list.hover();
    await page.mouse.wheel(0, -3000);
    await expect.poll(() => list.evaluate((el) => el.scrollTop)).toBe(0);
    await page.setViewportSize({ width: 1600, height: 900 });
    await frames(page);
    expect(await list.evaluate((el) => el.scrollTop)).toBe(0);
  });

  test('the menu bar of the window hears once that something is carried, not at every move of the mouse', async ({ page }) => {
    await page.addInitScript(() => { const w = window as unknown as Record<string, unknown>; w.__menus = 0; w.__RUSHES_SHELL__ = { setMenus: () => { (w.__menus as number)++; } }; });
    await edge(page);
    const sent = () => page.evaluate(() => (window as unknown as { __menus: number }).__menus);
    const grip = (await page.getByRole('button', { name: 'Drag the start of piece 5' }).boundingBox())!;
    const before = await sent();
    expect(before).toBeGreaterThan(0);
    await page.mouse.move(grip.x + grip.width / 2, grip.y + grip.height / 2);
    await page.mouse.down();
    await page.mouse.move(grip.x - 80, grip.y + grip.height / 2, { steps: 30 });
    await expect(page.locator('.handle.moved')).toHaveCount(1);
    expect(await sent() - before).toBeLessThanOrEqual(2);
    await page.mouse.up();
  });

  test('a list inside a page that scrolls stays where it was scrolled to when the page gets lower', async ({ page }) => {
    await page.goto('#/');
    await expect(page.locator('article[data-take]').first()).toBeVisible();
    await page.evaluate(() => {
      document.body.insertAdjacentHTML('beforeend', `<div id="outer" style="position:fixed;inset:0;height:600px;overflow:auto;z-index:300"><div style="height:200px"></div>
        <div id="inner" style="height:200px;overflow:auto"><button id="entry" style="display:block;height:40px">Entry</button><div style="height:900px"></div></div><div style="height:900px"></div></div>`);
      document.getElementById('entry')!.focus();
    });
    await frames(page);
    const top = (id: string) => page.evaluate((id) => document.getElementById(id)!.scrollTop, id);
    await page.evaluate(() => { document.getElementById('inner')!.scrollTop = 60; });
    await page.evaluate(() => { document.getElementById('outer')!.style.height = '500px'; });
    await frames(page);
    expect(await top('inner')).toBe(60);
    // in view in both, it stays in view
    await page.evaluate(() => { document.getElementById('inner')!.scrollTop = 0; });
    await page.evaluate(() => { document.getElementById('outer')!.style.height = '220px'; });
    await expect.poll(() => top('outer')).toBeGreaterThan(0);
  });

  test('Space plays on the grips of Arrange', async ({ page }) => {
    await page.goto('#/take/sample-take/talking-head/review');
    await expect(page.locator('li.dec').first()).toBeVisible();
    await page.getByRole('button', { name: 'Arrange' }).click();
    const plays = () => page.locator('.stage video').evaluate((v: HTMLVideoElement) => !v.paused);
    await page.keyboard.press('Tab');
    for (const grip of [/^Captions baseline/, /^Place camera/i, /^Resize camera/i, /^Frame the punch-in/]) {
      if (`${grip}`.includes('Frame')) { await seekOverview(page, 9); await page.keyboard.press('Tab'); } // a camera move is there
      await page.getByRole('button', { name: grip }).focus();
      await page.keyboard.press('Space');
      await expect.poll(plays, `${grip}`).toBe(true);
      await page.keyboard.press('Space');
      await expect.poll(plays).toBe(false);
    }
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
    await expect(sheet.and(page.locator(':focus-within'))).toHaveCount(0); // it may still be fading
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
    await page.keyboard.press('Shift+Tab');
    await page.keyboard.press('Tab'); // there with the keyboard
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

  test('an edge the keys carry can still be put down or taken back after a press on the camera', async ({ page }) => {
    await review(page);
    await page.getByRole('button', { name: 'Arrange' }).click();
    await page.getByRole('button', { name: 'Edit cuts' }).click();
    await page.getByRole('button', { name: 'Drag the end of piece 1' }).focus();
    await page.keyboard.press('Shift+Tab');
    await page.keyboard.press('Tab');
    await page.keyboard.press('Shift+ArrowLeft');
    await expect(page.getByTestId('cut-said')).toHaveText(/Enter puts it here$/);
    await page.getByRole('button', { name: /^Resize camera/ }).click();
    await page.keyboard.press('Escape');
    await expect(page.getByTestId('cut-said')).not.toHaveText(/Enter puts it here$/);
    await expect(page.locator('.handle.moved')).toHaveCount(0);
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
    await expect(page.getByRole('menu').locator(':focus')).toHaveCount(1);
    await page.keyboard.press('End');
    await page.keyboard.press('ArrowUp');
    await expect(item.filter({ hasText: 'Keyboard shortcuts' })).toBeFocused();
    await page.keyboard.press('Space');
    await expect(page.getByRole('dialog', { name: 'Keyboard shortcuts' })).toBeVisible();
    expect(await page.locator('.stage video').evaluate((v: HTMLVideoElement) => v.paused)).toBe(true);
  });

  test('Keyboard shortcuts from the menu has the focus and keeps it', async ({ page }) => {
    await review(page);
    await more(page).click();
    await page.getByRole('menuitem', { name: 'Keyboard shortcuts' }).click();
    const sheet = page.getByRole('dialog', { name: 'Keyboard shortcuts' });
    await expect(sheet).toBeVisible();
    await frames(page);
    await expect(sheet).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(sheet).toHaveCount(0);
    await expect(more(page)).toBeFocused();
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

  test('after a click on a layer, an edge or a left-out part the arrows are the page’s, and nothing is changed', async ({ page }) => {
    await open(page, STATES.find((x) => x.name === 'review, layers on the timeline')!);
    const unchanged = async () => { await page.locator('.toolbar .crumb').click(); await expect(page.getByRole('button', { name: /^Apply 1 change/ })).toHaveCount(0); };
    await page.locator('[data-mark^="graphic:"]').first().click();
    let before = await current(page);
    await page.keyboard.press('ArrowDown');
    await expect.poll(() => current(page)).not.toBe(before);
    await unchanged();
    await page.getByRole('button', { name: 'Edit cuts' }).click();
    const head = page.getByRole('slider', { name: 'Playhead' });
    await page.getByRole('button', { name: 'Drag the end of piece 1' }).click();
    const at = await head.getAttribute('aria-valuetext');
    await page.keyboard.press('ArrowRight');
    await expect(page.getByTestId('cut-said')).toHaveText('');
    await expect.poll(() => head.getAttribute('aria-valuetext')).not.toBe(at);
    await unchanged();
    await page.getByRole('button', { name: 'Source time' }).click();
    await page.getByRole('group', { name: 'The whole take' }).getByRole('button', { name: /^Left out: / }).nth(2).click();
    // over it a dialog keeps the keyboard; the note behind it does not take it
    await page.keyboard.press('Control+k');
    await expect(page.getByRole('combobox', { name: /command/i })).toBeFocused();
    await page.keyboard.press('Tab');
    await expect(page.getByRole('dialog', { name: 'Command palette' }).locator(':focus')).toHaveCount(1);
    await page.keyboard.press('Escape'); // the palette first, then the note
    await expect(page.getByRole('dialog', { name: 'Command palette' })).toHaveCount(0);
    await expect(page.getByRole('dialog', { name: 'Left out of the video' })).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog', { name: 'Left out of the video' })).toHaveCount(0);
    before = await current(page);
    await page.getByRole('group', { name: 'The whole take' }).getByRole('button', { name: /^Left out: / }).nth(1).click();
    await page.keyboard.press('Escape');
    before = await current(page);
    await page.keyboard.press('ArrowDown');
    await expect.poll(() => current(page)).not.toBe(before);
  });

  test('a shape drawn towards the upper left is made larger and smaller by the keys, and does not collapse', async ({ page }) => {
    await open(page, STATES.find((x) => x.name === 'review, a mark on the picture')!);
    const layer = page.getByTestId('marks');
    const box = (await layer.boundingBox())!;
    await page.mouse.move(box.x + box.width * 0.7, box.y + box.height * 0.7);
    await page.mouse.down();
    await page.mouse.move(box.x + box.width * 0.3, box.y + box.height * 0.4, { steps: 4 });
    await page.mouse.up();
    await layer.focus();
    await page.keyboard.press('Shift+ArrowRight');
    await expect(page.getByTestId('mark-said')).toHaveText(/^circle, (27|28|29) % from the left, (39|40|41) % from the top, (41|42|43) % wide, (29|30|31) % high$/);
  });

  test('a window made narrower or wider keeps the focus, what is open and how far a list has scrolled', async ({ page }) => {
    await page.setViewportSize({ width: 900, height: 900 });
    await review(page);
    const keep = rows(page).nth(14).getByRole('button', { name: /^Keep / });
    await keep.focus();
    const list = page.locator('.dl').first();
    const scrolled = () => list.evaluate((el) => Math.max(...[el, ...el.querySelectorAll('*')].map((x) => x.scrollTop)));
    expect(await scrolled()).toBeGreaterThan(0);
    for (const width of [850, 900]) {
      await page.setViewportSize({ width, height: 900 });
      await expect.poll(() => page.evaluate(() => { const [a, b] = ['.dl', '.viewer'].map((q) => document.querySelector(q)!); return !!(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING); })).toBe(width === 900);
      await expect(keep).toBeFocused();
      expect(await scrolled()).toBeGreaterThan(0);
    }
    await page.setViewportSize({ width: 1200, height: 900 });
    await page.goto('#/take/sample-take/talking-head/outputs');
    const checks = page.locator('.olist details.checks').last();
    await checks.locator('summary').click();
    await page.setViewportSize({ width: 1080, height: 900 });
    await expect.poll(() => page.evaluate(() => document.querySelector('.outputs')!.lastElementChild!.className)).toContain('olist');
    await expect(checks).toHaveAttribute('open', '');
    await expect(checks.locator('summary')).toBeFocused();
  });

  test('a dialog opened again while it fades away keeps the keyboard', async ({ page }) => {
    await review(page);
    const sheet = page.getByRole('dialog', { name: 'Keyboard shortcuts' });
    await page.keyboard.press('?');
    await expect(sheet).toBeVisible();
    await page.keyboard.press('Escape');
    await page.waitForFunction(() => !document.activeElement?.closest('[role="dialog"]')); // it starts to fade
    await page.keyboard.press('?');
    await expect(sheet).toBeVisible();
    await expect.poll(() => sheet.evaluate((el) => el.contains(document.activeElement))).toBe(true);
    await page.keyboard.press('ArrowDown');
    await page.keyboard.press('r');
    await expect(page.locator('li.dec:not([data-state="open"])')).toHaveCount(0);
  });

  test('larger text leaves the picture its room: the inspector waits, and a high timeline is not higher', async ({ page }) => {
    await page.setViewportSize({ width: 1600, height: 950 });
    await textSize(page, 1.25);
    await page.addInitScript(() => localStorage.setItem('rushes.timeline.height', '360'));
    await review(page);
    await expect(page.locator('.side.open')).toHaveCount(0); // it would lie over the picture
    expect((await page.locator('.tl').boundingBox())!.height).toBeLessThanOrEqual(362);
  });
});

test.describe('from the navigation of a phone', () => {
  test.use({ viewport: SCREENS.phone, hasTouch: true, isMobile: true });
  const from = async (page: Page, entry: string) => {
    await page.goto('#/');
    await page.getByRole('button', { name: 'Open navigation' }).tap();
    await page.getByRole('dialog', { name: 'Navigation' }).getByRole('button', { name: entry }).tap();
    await expect(page.getByRole('dialog', { name: 'Navigation' })).toHaveCount(0);
  };
  test('Help has the focus: what is typed is looked for, and Escape closes it', async ({ page }) => {
    await from(page, 'Help');
    const field = page.getByRole('combobox', { name: 'Command' });
    await expect(field).toBeVisible();
    await frames(page);
    await expect(field).toBeFocused();
    await page.keyboard.type('zoom');
    await expect(field).toHaveValue('?zoom');
    await page.keyboard.press('Escape');
    await expect(field).toHaveCount(0);
    expect(await lost(page)).toBe(false);
  });
  test('Keyboard shortcuts has the focus, and Escape closes it', async ({ page }) => {
    await from(page, 'Keyboard shortcuts');
    const sheet = page.getByRole('dialog', { name: 'Keyboard shortcuts' });
    await expect(sheet).toBeVisible();
    await frames(page);
    await expect(sheet).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(sheet).toHaveCount(0);
    expect(await lost(page)).toBe(false);
  });
  test('closed, the navigation gives the focus back', async ({ page }) => {
    await page.goto('#/');
    const button = page.getByRole('button', { name: 'Open navigation' });
    await button.tap();
    await expect(page.getByRole('dialog', { name: 'Navigation' })).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(button).toBeFocused();
  });
});

// Every dialog over the page: Tab goes round inside it, Escape closes it, and the focus is back on what opened it.
const button = (name: string | RegExp) => (p: Page) => p.getByRole('button', { name, exact: typeof name === 'string' }).first();
const page_ = (p: Page) => p.locator('main'); // opened with a shortcut, from nowhere: the page itself
const DIALOGS: Record<string, (p: Page) => Locator> = {
  'projects, rename': button(/^More for/), 'projects, delete': button(/^More for/), 'run, where steps run': button(/where steps run/), 'run, a question first': button(/^More: cancel run/),
  'outputs, a picture at full size': button(/^Thumbnail 1/), 'hardware, add a device': button('Add device'), 'profiles, save as': button('Save as…'), 'styles, get one': button('Get this style'),
  'styles, report one': button(/^Report the/), 'the command palette': page_, 'the keyboard shortcuts': page_, 'the navigation of a phone': button('Open navigation'), 'setup, hardware': page_,
};
for (const [name, opener] of Object.entries(DIALOGS)) {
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
      // the first start opens the setup once by itself on the project list, which lies behind it here
      if (name.startsWith('setup')) { await expect(page).toHaveURL(/#\/(setup)?$/); await page.waitForTimeout(300); if (await dialog.count()) await page.keyboard.press('Escape'); }
      await expect(dialog).toHaveCount(0);
      await expect(opener(page), 'the focus is back').toBeFocused();
    });
  });
}

// The pop-ups beside a button: Escape closes and gives the focus back, and one that Tab has left does not stay open.
const POPUPS: [string, (p: Page) => Locator, string][] = [
  ['review, sign-off', button(/^Signed/), '[role="dialog"][aria-label="Sign-off"]'], ['the background tasks', button(/^Tasks/), '.tasks-pop'], ['the notices', button(/^Notices/), '[role="dialog"][aria-label="Notices"]'],
  ['run, the other runs', button(/^Run: /), '[role="listbox"]'], ['outputs, export', button('Export…'), '[role="menu"]'], ['projects, one menu open', button(/^More for/), '[role="menu"]'], ['run, the menu', button(/^More: cancel run/), '[role="menu"]'],
];
for (const [name, opener, what] of POPUPS) {
  const state = STATES.find((s) => s.name === name)!;
  test.describe(() => {
    test.use({ viewport: SCREENS.desk, ...(state.flags ? { serverFlags: state.flags } : {}) });
    test(`${name}: Escape gives the focus back, and Tab leaves nothing open behind it`, async ({ page }) => {
      await page.emulateMedia({ reducedMotion: 'reduce' });
      await open(page, state);
      const pop = page.locator(what);
      await expect(opener(page), 'it says that it is open').toHaveAttribute('aria-expanded', 'true');
      for (let i = 0; i < 3 && (await pop.count()); i++) await page.keyboard.press('Escape'); // a part that is open inside it closes first
      await expect(pop).toHaveCount(0);
      await expect(opener(page)).toBeFocused();
      await expect(opener(page)).toHaveAttribute('aria-expanded', 'false');
      await page.keyboard.press('Enter');
      await expect(pop).toBeVisible();
      await expect.poll(() => pop.evaluate((el) => el.contains(document.activeElement))).toBe(true);
      if (what.includes('menu')) { // the arrows go through a menu
        const at = await page.evaluateHandle(() => document.activeElement);
        await page.keyboard.press('ArrowDown');
        await expect.poll(() => at.evaluate((el) => el !== document.activeElement && !!document.activeElement?.closest('[role="menu"]'))).toBe(true);
      }
      for (let i = 0; i < 25 && (await pop.evaluateAll((all) => all.some((el) => el.contains(document.activeElement)))); i++) await page.keyboard.press('Tab');
      await expect(pop).toHaveCount(0);
    });
  });
}

test.describe('less motion by the studio’s own switch', () => {
  test.use({ viewport: { width: 1000, height: 800 } });
  for (const reduce of [true, false]) {
    test(reduce ? 'nothing glides or fades' : 'and without it things do move, so the check means something', async ({ page }) => {
      await page.emulateMedia({ reducedMotion: 'no-preference' });
      await page.addInitScript(watchGlides);
      if (reduce) await page.addInitScript(() => localStorage.setItem('rushes.motion', 'reduce'));
      const glides = () => page.evaluate(() => (window as unknown as { __smooth: string[] }).__smooth.length);
      await page.setViewportSize({ width: 1000, height: 500 }); // the files lie under what they show
      await page.goto('#/take/sample-take/talking-head/outputs');
      await page.locator('.orow').last().click();
      await page.waitForTimeout(100);
      const outputs = await glides();
      const fade = await page.locator('.orow').first().evaluate((el) => { el.classList.add('btn'); return getComputedStyle(el).transitionDuration; });
      if (reduce) expect([outputs, fade]).toEqual([0, '0s']);
      else { expect(outputs).toBeGreaterThan(0); expect(fade).not.toBe('0s'); }
    });
  }
});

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
    if (el.closest('.sr-only, .sr, [aria-hidden="true"], .skip-link, .tl .strip, .tl .blk, video')) continue;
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
  // two texts in one place: nobody can read either. What lies on a layer of its own (a menu, a bar that stays) may cover the page
  const clear = (c: string) => c === 'transparent' || /, 0\)$|\/ 0\)$/.test(c);
  const layer = (el: Element) => { for (let p: Element | null = el; p && p !== document.body; p = p.parentElement) { const cs = getComputedStyle(p); if (/absolute|fixed|sticky/.test(cs.position) && !clear(cs.backgroundColor)) return p; } return null; };
  const texts: { r: DOMRect; el: Element; on: Element | null }[] = [];
  const nodes = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let n = nodes.nextNode(); n; n = nodes.nextNode()) {
    const el = n.parentElement!;
    if (!n.textContent!.trim() || !el.checkVisibility({ visibilityProperty: true, opacityProperty: true }) || el.closest('svg, .sr-only, .sr, .skip-link, .tl, video, option, script, style')) continue;
    const range = document.createRange(); range.selectNodeContents(n);
    for (const line of range.getClientRects()) {
      // only what its panes let through
      let [l, t, r, b] = [line.left, line.top, line.right, line.bottom];
      for (let p: Element | null = el; p && p !== document.body; p = p.parentElement) { const cs = getComputedStyle(p); if (cs.display === 'inline') continue; const q = p.getBoundingClientRect(); if (cs.overflowX !== 'visible') { l = Math.max(l, q.left); r = Math.min(r, q.right); } if (cs.overflowY !== 'visible') { t = Math.max(t, q.top); b = Math.min(b, q.bottom); } if (cs.position === 'fixed') break; }
      if (r - l > 3 && b - t > 6) texts.push({ r: new DOMRect(l, t, r - l, b - t), el, on: layer(el) });
    }
  }
  texts.sort((a, b) => a.r.top - b.r.top);
  texts.forEach((a, i) => {
    for (const b of texts.slice(i + 1)) {
      if (b.r.top > a.r.bottom) break;
      if (a.el === b.el || a.on !== b.on) continue;
      const [w, h] = [Math.min(a.r.right, b.r.right) - Math.max(a.r.left, b.r.left), Math.min(a.r.bottom, b.r.bottom) - Math.max(a.r.top, b.r.top)];
      if (w > 4 && h > Math.min(a.r.height, b.r.height) * 0.4) out.add(`over each other: “${a.el.textContent!.trim().slice(0, 40)}” and “${b.el.textContent!.trim().slice(0, 40)}”`);
    }
  });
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
  await page.addInitScript(watchGlides);
  await open(page, state);
  await expect(page.locator('.ba .skeleton')).toHaveCount(0); // two pictures that still load: the ring of their wipe lies on them
  await page.mouse.move(0, 0); // where the way here clicked last is not where a keyboard is
  const wrong: string[] = [];
  const parts: string[] = [];
  const seen = new Set<number>();
  const twins = new Map<string, number>();
  let last = await stop(page); // a dialog opened with one of its controls already
  if (last) { seen.add(last.id); parts.push(last.part); }
  for (let i = 0, tops = 0; i < 260 && tops < 2; i++) {
    await page.keyboard.press('Tab');
    const s = await stop(page);
    if (!s) { tops++; parts.push('|'); last = null; continue; } // past the last stop, and round to the first
    if (last?.id === s.id) continue; // the browser's own controls in a video: one element, many stops
    if (seen.has(s.id)) break;
    seen.add(s.id);
    if (s.cut > 1.5) { await frames(page); const again = await stop(page); if (again?.id === s.id) s.cut = again.cut; } // a pane that got smaller this moment is scrolled before it is drawn
    const twin = `${s.role} “${s.name}”${s.more && `, ${s.more}`} in ${s.part}`;
    if (s.name) twins.set(twin, (twins.get(twin) ?? 0) + 1);
    if (!s.name) wrong.push(`no name: ${s.role} in ${s.part}`);
    if (!s.ring) wrong.push(`no ring to see: ${s.role} “${s.name}”`);
    if (s.cut > 1.5) wrong.push(`its ring is cut by ${s.cut} px: ${s.role} “${s.name}”`);
    if (s.hidden) wrong.push(`something lies over it: ${s.role} “${s.name}”`);
    if (s.pale < 3) wrong.push(`its ring is too pale (${s.pale}:1): ${s.role} “${s.name}”`);
    if (s.knob) { // drawn on the knob, which a script cannot ask: the picture has to change
      const it = page.locator(':focus');
      const on = await it.screenshot();
      const here = await it.elementHandle();
      await here!.evaluate((el) => (el as HTMLElement).blur());
      if ((await page.locator('body').evaluate(() => true)) && on.equals(await here!.screenshot())) wrong.push(`no ring to see: ${s.role} “${s.name}”`);
      await here!.evaluate((el) => (el as HTMLElement).focus());
    }
    // from one stop to the next the eye goes on: to the right, down, or to the top of the column beside it
    if (last && last.part === s.part && !s.round) {
      // their places in the innermost pane that holds both, whatever has scrolled in between
      const both = s.panes.filter((p) => last!.panes.some((q) => q.id === p.id)).map((p) => p.id);
      const at = (z: Stop) => z.panes.filter((p) => both.includes(p.id)).reduce((o, p) => ({ ...o, x: o.x + p.x, y: o.y + p.y }), { x: z.x, y: z.y, w: z.w, h: z.h });
      const [a, b] = [at(last), at(s)];
      const above = b.y + b.h <= a.y + 4 && b.x < a.x + a.w - 4;
      const back = b.x + b.w <= a.x + 4 && Math.min(b.y + b.h, a.y + a.h) - Math.max(b.y, a.y) > Math.min(b.h, a.h) / 2;
      const handle = b.w * b.h < (a.w * a.h) / 4 && b.x + b.w > a.x - 24 && b.x < a.x + a.w + 24 && b.y + b.h > a.y - 24; // on the corner of what it changes
      if ((above || back) && !handle) wrong.push(`the focus jumps ${above ? 'up' : 'back'}: from “${last.name}” to “${s.name}”`);
    }
    last = s;
    if (parts.at(-1) !== s.part) parts.push(s.part);
  }
  for (const [twin, times] of twins) if (times > 1) wrong.push(`${times} controls with one name: ${twin}`);
  expect(seen.size).toBeGreaterThan(0);
  // the sidebar, the toolbar, the page, the pane beside it: each is gone through once, in one go
  const round = parts.join(' ').split('|').map((p) => p.trim().split(' ').filter((x) => x && x !== 'dialog').filter((x, i, all) => x !== all[i - 1])); // a note between two controls of the page is no way out of it
  for (const part of ['sidebar', 'toolbar', 'main', 'side']) {
    const times = round.flat().filter((p) => p === part).length;
    if (times > (round.length > 1 ? 2 : 1)) wrong.push(`the focus comes back to the ${part}: ${parts.join(' > ')}`);
  }
  // nothing that can be used was left out; of a group with arrow keys one member is the stop for all
  const left = () => page.evaluate(() => {
    const met = (window as unknown as { __stops: Map<Element, number> }).__stops;
    const scope = [...document.querySelectorAll<HTMLElement>('[aria-modal="true"], dialog[open]')].at(-1) ?? document.body;
    const group = '[role="tablist"], [role="radiogroup"], [role="listbox"], [role="menu"], [role="group"], fieldset, form, nav, ol, ul';
    return [...scope.querySelectorAll<HTMLElement>('a[href], button, input, select, textarea, summary, [role="slider"], [role="switch"]')]
      .filter((el) => el.checkVisibility({ visibilityProperty: true }) && !el.matches(':disabled, [type="file"], .skip-link') && !el.closest('[inert], [aria-hidden="true"]') && !met.has(el))
      .filter((el) => !el.matches('.mark, .pin')) // the timeline's marks are the rows of the decision list once more
      .filter((el) => !(el.matches('[type="radio"]') && [...met.keys()].some((x) => x.getAttribute('name') === el.getAttribute('name') && x.matches('[type="radio"]'))))
      .filter((el) => !(el.matches('[role="tab"], [role="radio"], [role="option"], [role="menuitem"], [data-rove], .orow, .th, .pick') && [...(el.closest(el.matches('.orow') ? 'nav' : group)?.querySelectorAll('*') ?? [])].some((x) => met.has(x))))
      .map((el) => `Tab never comes to: ${el.tagName.toLowerCase()} ${el.id || el.className || el.getAttribute('type')} “${(el.getAttribute('aria-label') ?? el.innerText).trim().slice(0, 40)}”`);
  });
  let missed = await left();
  for (let i = 0; missed.length && i < 200; i++) { // what came to the page after the keyboard had gone past: once more round
    await page.keyboard.press('Tab');
    await stop(page);
    if (i % 20 === 19) missed = await left();
  }
  wrong.push(...missed);
  // tabs and choices are one stop
  wrong.push(...await page.evaluate(() => {
    const met = (window as unknown as { __stops: Map<Element, number> }).__stops;
    return [...document.querySelectorAll('[role="tablist"], [role="radiogroup"], [role="listbox"]')].filter((g) => [...g.querySelectorAll('[role="tab"], [role="radio"], [role="option"]')].filter((el) => met.has(el) && el.checkVisibility()).length > 1).map((g) => `more than one stop: ${g.getAttribute('aria-label')}`);
  }));
  // a group that is one stop: an arrow key goes on to another member of it
  const MEMBER = '[role="tab"], [role="radio"], [role="option"], [data-rove], .orow, .th, .pick';
  const groups = await page.evaluate((MEMBER) => {
    const met = (window as unknown as { __stops: Map<Element, number> }).__stops;
    const scope = [...document.querySelectorAll<HTMLElement>('[aria-modal="true"], dialog[open]')].at(-1) ?? document.body;
    const all = new Set<Element>();
    for (const el of scope.querySelectorAll(MEMBER)) {
      if (met.has(el) || el.matches(':disabled') || !el.checkVisibility({ visibilityProperty: true }) || el.closest('[inert], [aria-hidden="true"]')) continue;
      const group = el.closest(el.matches('.orow') ? 'nav' : '[role="tablist"], [role="radiogroup"], [role="listbox"], [role="group"], fieldset, ol, ul');
      if (group) all.add(group);
    }
    return [...all].map((g, i) => { g.setAttribute('data-walk', String(i)); return g.getAttribute('aria-label') ?? g.className; });
  }, MEMBER);
  for (const [i, group] of [...groups.entries()].reverse()) { // from the end: a tab or a row of a list changes what comes after it
    const from = await page.evaluateHandle(([i, MEMBER]) => {
      const met = (window as unknown as { __stops: Map<Element, number> }).__stops;
      const el = [...(document.querySelector(`[data-walk="${i}"]`)?.querySelectorAll<HTMLElement>(MEMBER) ?? [])].find((x) => met.has(x));
      el?.focus();
      return el ?? null;
    }, [String(i), MEMBER]);
    if (!(await from.evaluate((el) => !!el))) continue; // the palette: its field has the focus, and the arrows move the cursor (command palette tests)
    let moved = false;
    for (const key of ['ArrowRight', 'ArrowDown', 'ArrowLeft', 'ArrowUp']) {
      await page.keyboard.press(key);
      moved = await expect.poll(() => from.evaluate((el, i) => { const now = document.activeElement, g = document.querySelector(`[data-walk="${i}"]`); return now !== el && now !== document.body && !!g?.contains(now); }, i), { timeout: 250, intervals: [20, 50, 80] }).toBe(true).then(() => true, () => false);
      if (moved) break;
    }
    if (!moved) wrong.push(`the arrow keys lead nowhere in: ${group}`);
  }
  // the pane beside the page stands beside it or under it, as it comes in the order
  if (await page.evaluate(() => { const [m, a] = ['main', '.side.open, .side:not(:empty)'].map((q) => document.querySelector(q)?.getBoundingClientRect()); return !!m && !!a && a.width > 0 && a.right <= m.left + 4; })) wrong.push('the pane that comes after the page stands before it');
  const playing = await page.evaluate(() => (window as unknown as { __played: string[] }).__played.map((v) => `it plays by itself: ${v}`)); // the samples of a style, which are not drawn here: styles.spec.ts
  const moving = await page.evaluate(() => document.getAnimations().filter((a) => a.playState === 'running' && Number(a.effect?.getComputedTiming().activeDuration ?? 0) > 20).map((a) => `it moves: ${(a.effect as KeyframeEffect).target?.className}`));
  const smooth = await page.evaluate(() => (window as unknown as { __smooth: string[] }).__smooth.map((n) => `it glides: ${n}`));
  return [...new Set([...wrong, ...playing, ...moving, ...smooth])];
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

// The same in light, in a small window (a desk's window zoomed in): the pages stand in one column, with a bar at the foot.
const PAGES = ['projects, as cards', 'new project, choices', 'new project, start', 'storyboard, one part', 'run, finished', 'run, failed', 'review', 'review, picture tools', 'outputs, the video', 'hardware', 'profiles', 'styles, one style', 'settings, general', 'settings, shortcuts', 'setup, hardware'];
for (const name of PAGES) {
  const state = STATES.find((s) => s.name === name)!;
  test.describe(() => {
    test.use({ viewport: { width: 560, height: 700 }, colorScheme: 'light', ...(state.flags ? { serverFlags: state.flags } : {}) });
    test(`${name}, in light, in a small window: the focus is seen and in order`, async ({ page }) => {
      expect(await walk(page, state)).toEqual([]);
    });
  });
}
