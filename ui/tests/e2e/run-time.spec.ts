// Time and progress of a run (package 1148, box 7): the project list in one tab and the Tasks popover in another show one
// run from its start to its end.
import { expect, test, type Page } from '@playwright/test';

const WORDS = /(about \d+ min left|under 1 min left|taking longer than usual|First run: time shows after a few steps)/i;
const card = 'article[data-take="sample-take"]';
interface Look { percent: number | null; time: string; label: string }

const start = (page: Page) => page.evaluate(async () => {
  const r = await fetch('api/takes/sample-take/run', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ profile: 'talking-head' }) });
  return ((await r.json()) as { data: { run_id: string } }).data.run_id;
});
const act = (page: Page, id: string, what: 'pause' | 'resume' | 'cancel') => page.evaluate(([run, action]) => fetch(`api/runs/${run}/${action}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' }).then((r) => r.status), [id, what]);
const look = (page: Page, where: string): Promise<Look | null> => page.evaluate((sel) => {
  const row = document.querySelector(sel);
  const bar = row?.querySelector('[role="progressbar"]');
  if (!row || !bar) return null;
  const now = bar.getAttribute('aria-valuenow');
  const text = (row.querySelector('.time') ?? row.querySelector('.more') ?? row.querySelector('.meta'))?.textContent ?? '';
  return { percent: now === null ? null : Number(now), time: text, label: row.querySelector('[data-testid="project-status"]')?.textContent ?? '' };
}, where);

async function open(page: Page): Promise<Page> {
  await page.goto('');
  await expect(page.locator(card)).toBeVisible();
  const other = await page.context().newPage();
  await other.goto('');
  await other.getByRole('button', { name: /^Tasks/ }).click();
  await expect(other.getByRole('dialog', { name: 'Background tasks' })).toBeVisible();
  return other;
}

test('the list, the tasks and the run page say the same all through a run: the time stays, the bar never goes back', async ({ page }) => {
  const other = await open(page);
  const third = await page.context().newPage();
  await third.goto('#/take/sample-take/talking-head/run');
  await expect(third.locator('.run-line')).toHaveAttribute('data-line', 'ready');
  const id = await start(page);
  const row = `.task[data-run="${id}"][data-state="running"]`;
  const list: Look[] = [];
  const tasks: Look[] = [];
  const run: Look[] = [];
  const apart: string[] = [];
  let before: string[] = [];
  const t0 = Date.now();
  for (let seen = false; Date.now() - t0 < 40_000; ) {
    const [a, b, c] = await Promise.all([look(page, card), look(other, row), look(third, '.run-line.going')]);
    if (seen && !b) break;
    if (a) list.push(a);
    if (b) { tasks.push(b); seen = true; }
    if (c) run.push(c);
    // three pages are read one after another: a step that ends between two of them is no difference, one that lasts is
    const now = ([['run page', c], ['tasks', b]] as const).filter(([, x]) => a?.percent != null && x?.percent != null && Math.abs(a.percent - x.percent) > 2).map(([name]) => name);
    for (const name of now) if (before.includes(name)) apart.push(`${((Date.now() - t0) / 1000).toFixed(1)} s: list ${a!.percent}, ${name} ${(name === 'tasks' ? b : c)!.percent}`);
    before = now;
    await page.waitForTimeout(300);
  }
  expect(tasks.length).toBeGreaterThan(30);
  expect(apart).toEqual([]);
  for (const [name, all] of [['list', list], ['tasks', tasks], ['run page', run]] as const) {
    const bars = all.flatMap((x) => x.percent ?? []);
    expect(bars, `${name}: the bar never goes back`).toEqual([...bars].sort((x, y) => x - y));
    expect(new Set(bars).size, `${name}: the bar moves`).toBeGreaterThan(20);
    const from = all.findIndex((x) => WORDS.test(x.time));
    expect(from, `${name}: a time is said`).toBeGreaterThanOrEqual(0);
    expect(bars[0], `${name}: early in the run`).toBeLessThan(25);
    expect(all.slice(from).filter((x) => !WORDS.test(x.time) && x.percent !== 100), `${name}: the time never goes away`).toEqual([]);
  }
  for (const x of list) if (x.percent != null) expect(x.label).toBe(`Building ${x.percent}%`);
  expect([...list, ...tasks, ...run].filter((x) => /of 20|estimat/i.test(x.time))).toEqual([]);
});

test('a page opened in the middle shows what the others show, and a pause is silent', async ({ page }) => {
  const other = await open(page);
  const id = await start(page);
  await expect.poll(async () => (await look(page, card))?.percent ?? 0, { timeout: 15_000 }).toBeGreaterThan(20);
  const late = await page.context().newPage();
  await late.goto('');
  await expect.poll(async () => (await look(late, card))?.percent ?? null).not.toBeNull();
  const [a, b] = await Promise.all([look(page, card), look(late, card)]);
  expect(Math.abs(a!.percent! - b!.percent!)).toBeLessThanOrEqual(2);

  await act(page, id, 'pause');
  const time = other.locator(`.task[data-run="${id}"] .time`);
  await expect(time).toHaveText(/^\d+:\d\d$/);
  await expect(page.locator(card).getByTestId('project-time')).toHaveCount(0, { timeout: 7000 });
  const at = (await look(other, `.task[data-run="${id}"]`))!.percent!;
  await page.waitForTimeout(3000);
  expect((await look(other, `.task[data-run="${id}"]`))!.percent).toBe(at);
  await act(page, id, 'resume');
  await expect(time).toHaveText(WORDS);
  expect((await look(other, `.task[data-run="${id}"]`))!.percent! - at).toBeLessThanOrEqual(8); // no jump by the time it rested
  await act(page, id, 'cancel');
});

test('one socket for a run in each tab, and none when nothing shows it', async ({ page }) => {
  const sockets: string[] = [];
  const count = { open: 0 };
  page.on('websocket', (ws) => { sockets.push(ws.url()); count.open++; ws.on('close', () => count.open--); });
  await page.goto('');
  await expect(page.locator(card)).toBeVisible();
  expect(sockets).toEqual([]);
  const id = await start(page);
  await expect(page.locator(card).getByTestId('project-time')).toBeVisible({ timeout: 10_000 });
  await page.getByRole('button', { name: /^Tasks/ }).click();
  await expect(page.locator(`.task[data-run="${id}"] .time`)).toHaveText(WORDS);
  expect(sockets).toHaveLength(1);
  await page.keyboard.press('Escape');
  await page.evaluate(() => { location.hash = '#/settings'; });
  await expect.poll(() => count.open).toBe(0);
  await act(page, id, 'cancel');
});
