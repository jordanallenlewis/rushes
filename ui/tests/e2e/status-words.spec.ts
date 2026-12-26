// One status, in the same words wherever a project is shown (#1148; steering F9, look 2).
import { expect, test, type Page } from '@playwright/test';
import { lay, type End } from './world';
import { runLine, standing, waitIdle } from './util';

const T = '#/take/sample-take/talking-head/';
const card = (page: Page) => page.locator('article[data-take="sample-take"]');
const mark = (page: Page) => card(page).locator('.state [data-mark]').getAttribute('data-mark');

// the word of each state on every place; the marks of ready, waiting, stopped and not started differ
const SIX: [string, End | 'fresh', RegExp, string][] = [
  ['not started', 'fresh', /^Not started$/, 'grey'],
  ['building', 'running', /^Building( \d+%)?$/, 'live'],
  ['waiting', 'signoff', /^Waiting for you$/, 'ring'],
  ['ready', 'done', /^Ready$/, 'tick'],
  ['stopped', 'cancelled', /^Stopped$/, 'warn'],
  ['failed', 'stage', /^Failed$/, 'warn'],
];
for (const [name, end, word, look] of SIX) {
  test(`${name}: the list, the sidebar, the runs and the project say one word`, async ({ page }) => {
    if (end === 'running') await page.request.post('api/takes/sample-take/run', { headers: { Authorization: 'Bearer e2e' }, data: { profile: 'talking-head' } });
    else await lay(page, end === 'fresh' ? { fresh: true } : { end });
    await page.goto('#/');
    await expect(card(page).getByTestId('project-status')).toHaveText(word);
    expect(await mark(page)).toBe(look);
    await expect(page.locator('.sidebar .recent a').filter({ hasText: /sample/i }).first()).toHaveAttribute('title', new RegExp(`· ${word.source.replace(/^\^|\$$/g, '')}$`));
    for (const view of ['run', 'review', 'outputs']) {
      await page.goto(T + view);
      await expect(standing(page).first()).toHaveText(new RegExp(word.source.replace('$', '( · .*)?$')));
      if (end !== 'fresh') await expect(page.locator('header.toolbar .cur')).toHaveAccessibleName(new RegExp(`, ${word.source.replace(/^\^|\$$/g, '')}\\.`));
    }
    await page.setViewportSize({ width: 390, height: 844 });
    await expect(page.locator('.status-pill')).toHaveText(end === 'running' ? 'Building' : word);
    if (end === 'running') await waitIdle(page);
  });
}

test('what waits for a person stands first, in heavier letters', async ({ page }) => {
  await lay(page, { end: 'signoff', projects: 9 });
  await page.goto('#/');
  const cards = page.locator('article[data-take]');
  await expect(cards).toHaveCount(9);
  const words = await cards.evaluateAll((all) => all.map((c) => { const w = c.querySelector('[data-testid="project-status"]')!; return [w.textContent!.trim(), getComputedStyle(w).fontWeight]; }));
  const last = words.map(([w]) => w).lastIndexOf('Waiting for you');
  expect(words.slice(0, last + 1).every(([w]) => /^Waiting for you|^Storyboard|checks failed/.test(w))).toBe(true);
  for (const [w, weight] of words) if (w === 'Waiting for you') expect(weight).toBe('600');
  expect(words.find(([w]) => w === 'Ready')?.[1]).not.toBe('600');
});

test('a finished video with a remark names it everywhere, with the way to it', async ({ page }) => {
  await page.route('**/api/takes', async (r) => {
    const res = await r.fetch(); const j = await res.json();
    for (const t of j.data) for (const x of t.runs) if (t.take === 'sample-take' && x.profile === 'talking-head') x.warned = ['shot_rhythm'];
    await r.fulfill({ response: res, json: j });
  });
  await page.route(/\/qa\?/, async (r) => {
    const res = await r.fetch(); const j = await res.json();
    j.data.gates.shot_rhythm = false; j.data.warned = ['shot_rhythm']; j.data.pass = true;
    await r.fulfill({ response: res, json: j });
  });
  await page.goto('#/');
  await expect(card(page).getByTestId('project-status')).toHaveText('Ready');
  await card(page).getByRole('button', { name: '1 thing to check: shot rhythm' }).click();
  await expect(page).toHaveURL(/\/outputs$/);
  const checks = page.locator('.checks.final');
  await expect(checks).toHaveAttribute('open', '');
  await expect(checks.locator('li').first()).toContainText('shot rhythm');
  for (const view of ['run', 'review', 'outputs']) {
    await page.goto(T + view);
    await expect(runLine(page)).toContainText('Ready. 1 thing to check: shot rhythm.');
    await expect(page.locator('.statusbar .state')).toHaveText('Ready · 1 thing to check: shot rhythm');
    await expect(page.locator('body')).not.toContainText(/\d+ of \d+ checks passed/); // no second count that says something else
  }
  await page.goto(`${T}review`);
  await runLine(page).getByRole('button', { name: 'Look' }).click();
  await expect(checks).toHaveAttribute('open', '');
});

test('what was decided since is not in the video, so it is not called ready', async ({ page }) => {
  await page.goto(`${T}review`);
  await page.locator('li.dec').nth(1).getByRole('button', { name: /^Reject/ }).click();
  await expect(page.locator('.statusbar .state')).toHaveText('Changed · not in the video yet');
  await expect(page.locator('.sidebar .recent a').filter({ hasText: /sample/i }).first()).toHaveAttribute('title', /· Changed$/);
  await expect(page.locator('header.toolbar .cur')).toHaveAccessibleName(/, Changed\./);
  await page.goto('#/');
  await expect(page.locator('article[data-take="sample-take"]').getByTestId('project-status')).toHaveText('Changed');
  await page.goto(`${T}review`);
  await expect(page.locator('li.dec').nth(1)).toHaveAttribute('data-state', 'rejected');
  await page.keyboard.press('Control+z'); // taken back: ready again, everywhere
  await expect(page.locator('.statusbar .state')).toContainText('Ready');
  await page.goto('#/');
  await expect(page.locator('article[data-take="sample-take"]').getByTestId('project-status')).toHaveText('Ready');
});
