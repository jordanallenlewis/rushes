import { expect, test as base, type Locator, type Page } from '@playwright/test';
import { startMock } from './mock';

// How often to ask is the first row of the toolbar's "more" menu: open the menu, then the row. Escape closes both.
export async function openMode(page: Page): Promise<void> {
  await page.getByRole('button', { name: 'More: cancel run, output folder, shortcuts' }).click();
  await page.locator('summary', { hasText: 'How often to ask' }).click();
}

// A key pressed right after `goto` can come before the page listens: the app is drawn once
// the server has answered twice (src/main.ts), and only then hears a key.
export const drawn = (page: Page): Promise<void> => expect(page.locator('#app > *').first()).toBeVisible();

// D opens the conversation and preserves the selected item.
export async function direct(page: Page) {
  await page.keyboard.press('d');
  const box = page.getByLabel('Message to Rushes');
  await expect(box).toBeFocused();
  return box;
}

// Some recordings have enough timing history for a confirmation before the POST.
export async function submitChange(page: Page, submit: () => Promise<void>) {
  const confirm = page.getByRole('button', { name: /^(Make change|Go ahead)$/ });
  const post = page.waitForRequest(r => r.method() === 'POST' && new URL(r.url()).pathname.endsWith('/thread'));
  await submit();
  if (await Promise.race([post.then(() => false), confirm.waitFor().then(() => true)])) await confirm.click();
  return (await post).postDataJSON();
}

// Review's primary: "Apply 2 changes". What it re-runs from is in its tooltip.
export const applyButton = (page: Page) => page.getByRole('button', { name: /^Apply \d+ changes?$/ });

// Review's detail timeline shows a part of the video around the playhead: put the playhead at `t` (a click on the
// overview, which is the whole video), then say where an output time is on the detail tracks.
export async function seekOverview(page: Page, t: number): Promise<void> {
  // Right after a load the length is still 0.001 s: a click worked out from that lands at the far end of the timeline.
  const length = async () => Number(await page.getByRole('slider', { name: 'Playhead' }).getAttribute('aria-valuemax'));
  await expect.poll(length).toBeGreaterThan(t);
  const dur = await length();
  const o = (await page.getByTestId('overview').boundingBox())!;
  await page.mouse.click(o.x + Math.min(0.999, t / dur) * o.width, o.y + o.height / 2);
}
export async function detailX(page: Page, t: number): Promise<number> {
  const lane = (await page.locator('.lane.wave').boundingBox())!;
  const [t0, t1] = await page.locator('.tl .detail').evaluate((el) => [Number((el as HTMLElement).dataset.t0), Number((el as HTMLElement).dataset.t1)]);
  return lane.x + ((t - t0) / (t1 - t0)) * lane.width;
}

// #236: the phone's bottom bar (the three view tabs and the one primary slot) never shows two items with one name.
// Returns the slot's label ('' when the state has none) for the caller to check.
export async function phoneBarDistinct(page: Page): Promise<string> {
  const bar = page.getByRole('navigation', { name: 'Project controls' });
  await expect(bar).toBeVisible();
  const label = async (el: import('@playwright/test').Locator) => (await el.innerText()).trim();
  const tabs = await Promise.all((await bar.getByRole('tab').all()).map(label));
  const slots = await Promise.all((await bar.locator(':scope > button').all()).map(label));
  const names = [...tabs, ...slots];
  expect(tabs).toEqual(['Run', 'Review', 'Outputs']);
  expect(slots.length).toBeLessThanOrEqual(1);
  expect(new Set(names.map((n) => n.toLowerCase())).size, `phone bar: ${names.join(' · ')}`).toBe(names.length);
  return slots[0] ?? '';
}

// The two mock workers share one fixture take: wait until no run holds its folder before starting one (else 409).
export async function waitIdle(page: Page): Promise<void> {
  await expect
    .poll(async () => {
      const r = await page.request.get('api/runs', { headers: { Authorization: 'Bearer e2e' } });
      return ((await r.json()).data as { state: string }[]).some((x) => ['running', 'paused'].includes(x.state));
    }, { timeout: 40_000 })
    .toBe(false);
}

// The mock keeps one feedback file per take, the log of what was applied and the edits (as serve does): a test that saves
// or applies feedback puts the take back as nobody has reviewed it, and a check of the untouched view starts from there.
export async function resetFeedback(page: Page): Promise<void> {
  const r = await page.request.post('api/mock/forget/sample-take', { headers: { Authorization: 'Bearer e2e' }, data: {} });
  expect(r.ok()).toBe(true);
}

// A mock server of its own for each test. What Apply wrote stays applied on a server (as edits.json does), and the same
// reject then changes nothing: a test that needs an Apply to count cannot share one, neither with an earlier test nor
// with a copy of itself running beside it (--repeat-each).
export const ownServer = base.extend({
  baseURL: async ({}, use) => {
    const server = await startMock(['--speed', '6', '--signoff', '--cam-corner']);
    try {
      await use(server.url);
    } finally {
      server.stop();
    }
  },
});

/** The texts inside `area` with less than 4.5:1 between them and what is behind them. */
export const faint = (area: Locator): Promise<string[]> => area.evaluate((panel) => {
  const rgb = (c: string) => (c.match(/[\d.]+/g) ?? []).map(Number);
  const light = (c: number[]) => { const [r, g, b] = c.map((v) => (v / 255 <= 0.03928 ? v / 255 / 12.92 : ((v / 255 + 0.055) / 1.055) ** 2.4)); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
  return [...panel.querySelectorAll<HTMLElement>('p, small, button, span, dt, dd, h2')].filter((el) => el.checkVisibility() && !el.matches(':disabled') && [...el.childNodes].some((n) => n.nodeType === 3 && n.textContent!.trim())).flatMap((el) => {
    let under: HTMLElement | null = el;
    while (under && (rgb(getComputedStyle(under).backgroundColor)[3] ?? 1) < 1) under = under.parentElement;
    const a = light(rgb(getComputedStyle(el).color).slice(0, 3)), b = light(under ? rgb(getComputedStyle(under).backgroundColor).slice(0, 3) : [0, 0, 0]);
    const ratio = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
    return ratio < 4.5 ? [`${el.textContent!.trim().slice(0, 40)}: ${ratio.toFixed(2)}`] : [];
  });
});

// The one word for how the open project stands: in the status bar, and on a phone in the toolbar.
export const standing = (page: Page): Locator => page.locator('.statusbar .state, .status-pill').locator('visible=true');
// The one line under a project's toolbar, with everything that can be done about its run.
export const runLine = (page: Page): Locator => page.locator('.run-line');
/** The server asks for a sign-off, as with a hands-on style: only then Review shows how far it is. */
export async function asksForSignoff(page: Page): Promise<void> {
  await page.route(/\/signoff(\?|$|\/)/, async (route) => {
    const r = await route.fetch();
    const j = await r.json();
    if (j.data) j.data.enforced = true;
    await route.fulfill({ response: r, json: j });
  });
}
/** Everything decided so far is stored: the page says so by itself. */
export const stored = (page: Page): Promise<void> => expect(page.getByTestId('save-state')).toHaveText('Saved');
export type End = 'done' | 'failed' | 'waiting';
/** Edits of other projects, by name: the server tells of them as running, and `end` ends them the way that is said here. */
export async function endingRuns(page: Page, ends: Record<string, End>): Promise<{ end: () => Promise<void> }> {
  const error = { failed: { kind: 'stage_failed', message: 'x', fix: '' }, waiting: { kind: 'needs_answer', message: 'The storyboard is waiting for your approval.', fix: '' }, done: null };
  let over = false;
  await page.route(/\/api\/runs(\?|$)/, async (route) => {
    const data = Object.entries(ends).map(([take, state]) => ({ run_id: `r-${take}`, take, profile: 'talking-head', state: over ? state : 'running', envelope: over ? { ok: state === 'done', command: 'run', data: null, error: error[state], warnings: [] } : null }));
    await route.fulfill({ json: { ok: true, command: 'serve runs', data, error: null, warnings: [] } });
  });
  const look = () => page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
  return { end: async () => { const seen = page.waitForResponse(/\/api\/runs(\?|$)/); over = true; await look(); await seen; } };
}
