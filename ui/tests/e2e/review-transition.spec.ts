import { expect, test } from '@playwright/test';
import { resetFeedback } from './util';

// #394: one transition of this video is changed in Review and nothing is sent before the click on Save. The mock's pack
// has no transitions, so one is laid into it at a real cut of the pack.
type Cut = { id: string; out?: number; out0?: number; t0?: number };
test.afterEach(async ({ page }) => resetFeedback(page));

test('the look and the length of one transition are changed in Review, and saved as one decision', async ({ page }) => {
  const id = 'transition:0123456789';
  await page.route('**/api/takes/sample-take/review-pack?*', async (r) => {
    const res = await r.fetch();
    const body = await res.json() as { data: { cuts: Cut[]; transitions?: unknown[] } };
    body.data.transitions = [{ id, rev: 'r1', n: 1, anchor: 'take', key: ['x'], stale: false, src: 1, join: 'broll_in', style: 'dissolve', duration_s: 0.2, out: 2, reason: '', ref: 'cover:x' }];
    await r.fulfill({ response: res, json: body });
  });
  const sent: { decisions: { id: string; action: string }[] }[] = [];
  await page.route('**/api/takes/sample-take/feedback?*', async (r) => {
    if (r.request().method() !== 'POST') return r.fallback();
    sent.push(r.request().postDataJSON());
    await r.fulfill({ json: { schema: 'rushes.cli/1', ok: true, command: 'feedback save', data: sent.at(-1) } });
  });
  await page.goto('#/take/sample-take/talking-head/review');
  await page.getByRole('region', { name: 'Decisions' }).locator('li.dec').filter({ hasText: 'Transition' }).first().click();
  const look = page.getByRole('combobox', { name: 'How it looks' });
  await expect(look).toHaveValue('dissolve');
  await look.selectOption('whip');
  await page.getByRole('spinbutton', { name: 'Seconds' }).fill('0.3');
  await page.getByRole('spinbutton', { name: 'Seconds' }).press('Tab');
  await expect(look).toHaveValue('whip');
  expect(sent).toEqual([]);
  await page.getByRole('button', { name: /^Save feedback/ }).click();
  await expect.poll(() => sent.length).toBe(1);
  expect(sent[0].decisions.find((d) => d.id === id)).toMatchObject({ action: 'change', style: 'whip', duration_s: 0.3 });
  // rejected after that: the reject is the last answer, and the look chosen before it is not sent any more
  await expect(page.getByRole('button', { name: 'Apply 1 change' })).toBeVisible();
  await page.getByRole('button', { name: 'Reject', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Apply 1 change' })).toBeVisible();
  await page.getByRole('button', { name: /^Save feedback/ }).click();
  await expect.poll(() => sent.length).toBe(2);
  expect(sent[1].decisions.filter((d) => d.id === id)).toEqual([{ id, rev: 'r1', action: 'reject' }]);
});

test('until the video is made again the choice shows what was applied, and the old look can be chosen', async ({ page }) => {
  const id = 'transition:0123456789';
  let edits = 0; // how many the history has more than when the page opened
  await page.route('**/api/takes/sample-take/edits?*', async (r) => {
    const res = await r.fetch();
    const body = await res.json() as { data: { total: number } };
    body.data.total += edits;
    await r.fulfill({ response: res, json: body });
  });
  await page.route('**/api/takes/sample-take/review-pack?*', async (r) => {
    const res = await r.fetch();
    const body = await res.json() as { data: { transitions?: unknown[] } };
    body.data.transitions = [{ id, rev: 'r1', n: 1, anchor: 'take', key: ['x'], stale: false, src: 1, join: 'broll_in', style: 'dissolve', duration_s: 0.2, out: 2, reason: '', ref: 'cover:x', ...(edits ? { asked: { style: 'none' } } : {}) }];
    await r.fulfill({ response: res, json: body });
  });
  await page.goto('#/take/sample-take/talking-head/review');
  await page.getByRole('region', { name: 'Decisions' }).locator('li.dec').filter({ hasText: 'Transition' }).first().click();
  const look = page.getByRole('combobox', { name: 'How it looks' });
  await expect(look).toHaveValue('dissolve');
  edits = 1; // a straight cut is applied: the page looks at the history every few seconds, and reads the list again
  await expect(look).toHaveValue('none', { timeout: 15_000 });
  await look.selectOption('dissolve');
  await expect(page.getByRole('button', { name: 'Apply 1 change' })).toBeVisible();
});
