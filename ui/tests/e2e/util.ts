import { spawn } from 'node:child_process';
import { createInterface } from 'node:readline';
import { expect, test as base, type Locator, type Page } from '@playwright/test';

// How often to ask is the first row of the toolbar's "more" menu: open the menu, then the row. Escape closes both.
export async function openMode(page: Page): Promise<void> {
  await page.getByRole('button', { name: 'More: cancel run, output folder, shortcuts' }).click();
  await page.locator('summary', { hasText: 'How often to ask' }).click();
}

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

// The mock keeps one feedback file per take for the whole suite (as serve keeps <take>/feedback.json): a test that
// saves feedback puts the take back as it found it, and a check of the untouched review view starts from none.
export async function resetFeedback(page: Page): Promise<void> {
  await page.request.post('api/takes/sample-take/feedback?profile=talking-head', {
    headers: { Authorization: 'Bearer e2e', 'Content-Type': 'application/json' },
    data: { schema: 'rushes.feedback/1', decisions: [], notes: [] },
  });
}

// A mock server of its own for each test, on a free port, ended with the test. What Apply wrote stays applied on a
// server (as edits.json does), and the same reject then changes nothing: a test that needs an Apply to count cannot
// share one, neither with an earlier run nor with a copy of itself running beside it (--repeat-each).
// `serverFlags` says what kind of server it is (mock/server.mjs), such as `--empty`.
export const ownServer = base.extend<{ serverFlags: string[] }>({
  serverFlags: [['--speed', '6', '--signoff', '--cam-corner'], { option: true }],
  baseURL: async ({ serverFlags }, use) => {
    const ui = process.env.RUSHES_UI_DIST ?? 'dist';
    const server = spawn(process.execPath, ['mock/server.mjs', '--port', '0', '--token', 'e2e', ...serverFlags, '--ui', ui], { stdio: ['ignore', 'pipe', 'inherit'] });
    try {
      const line = await new Promise<string>((done, fail) => { // its first line says where it listens
        server.once('error', fail).once('exit', (code) => fail(new Error(`the mock server ended before it was ready (${code})`)));
        createInterface({ input: server.stdout }).once('line', done);
      });
      await use((JSON.parse(line) as { url: string }).url);
    } finally {
      server.kill();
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
