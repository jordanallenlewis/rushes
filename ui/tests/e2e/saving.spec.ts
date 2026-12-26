// Everything is saved by itself: decisions, notes, and what somebody has typed and not sent (#1148, behaviour 1 and 8).
import { expect, test, type Page } from '@playwright/test';
import { resetFeedback, stored } from './util';

const T = '#/take/sample-take/talking-head/';
const decisions = (page: Page) => page.getByRole('region', { name: 'Decisions', exact: true });
const reject = async (page: Page, n: number) => { await decisions(page).locator('li.dec').nth(n).getByRole('button', { name: /^Reject/ }).click(); };
const posts = (page: Page) => { const sent: string[] = []; page.on('request', (r) => { if (r.method() === 'POST' && /\/feedback$/.test(new URL(r.url()).pathname)) sent.push(r.postData()!); }); return sent; };

test.beforeEach(async ({ page }) => {
  await resetFeedback(page);
  await page.goto(`${T}review`);
  await expect(decisions(page).locator('li.dec').first()).toBeVisible();
});

test('a decision is there in a new tab after the old one was closed, without a Save button', async ({ page, context }) => {
  await expect(page.getByRole('button', { name: /save/i })).toHaveCount(0);
  await reject(page, 1);
  await page.waitForTimeout(1000);
  await page.close();
  const next = await context.newPage();
  await next.goto(`${T}review`);
  await expect(decisions(next)).toContainText('1 rejected');
});

test('a tab that is closed at once still sends what was just decided', async ({ page, context }) => {
  await reject(page, 1);
  await page.close({ runBeforeUnload: true });
  const next = await context.newPage();
  await next.goto(`${T}review`);
  await expect(decisions(next)).toContainText('1 rejected');
});

test('several decisions in a row are sent together, and the page says saved only once they are', async ({ page }) => {
  const sent = posts(page);
  const state = page.getByTestId('save-state');
  let answer = () => {};
  const held = new Promise<void>((done) => { answer = done; });
  await page.route(/\/feedback\?/, async (r) => { if (r.request().method() === 'POST') await held; await r.continue(); });
  for (const n of [0, 1, 2]) await reject(page, n);
  await page.waitForTimeout(700);
  expect(sent).toHaveLength(1);
  await expect(state).not.toHaveText('Saved');
  await expect(state).toHaveText('Saving…', { timeout: 2000 });
  answer();
  await stored(page);
});

test('what could not be saved says so, tries again by itself, and asks before the tab is closed', async ({ page, context }) => {
  let broken = true;
  await page.route(/\/feedback\?/, (r) => (broken && r.request().method() === 'POST' ? r.fulfill({ status: 500, body: 'no' }) : r.continue()));
  await reject(page, 1);
  await expect(page.getByTestId('save-state')).toHaveText('Not saved. Trying again…');
  let asked = 0;
  page.on('dialog', (d) => { asked++; void d.dismiss(); });
  await page.close({ runBeforeUnload: true });
  await expect.poll(() => asked).toBe(1);
  // another tab of this browser has it all the same
  const next = await context.newPage();
  await next.goto(`${T}review`);
  await expect(decisions(next)).toContainText('1 rejected');
  await next.close();
  broken = false;
  await expect(page.getByTestId('save-state')).toHaveText('Saved', { timeout: 12_000 });
});

test('two tabs show the same decisions without a reload', async ({ page, context }) => {
  const other = await context.newPage();
  await other.goto(`${T}review`);
  await expect(decisions(other)).toContainText('0 rejected');
  await reject(page, 1);
  await expect(decisions(other)).toContainText('1 rejected');
  await reject(other, 2);
  await expect(decisions(page)).toContainText('2 rejected');
  await expect(page.getByText(/somebody else/)).toHaveCount(0);
});

test('a note and a message that were not sent are there after another page, a reload and in a new tab', async ({ page, context }) => {
  await decisions(page).locator('li.dec').nth(4).locator('button.body').click();
  await page.keyboard.press('n');
  const note = (p: Page) => p.getByLabel('Note at the playhead');
  const time = (await note(page).getAttribute('placeholder'))!;
  await note(page).fill('Tighter here');
  const box = (p: Page) => p.getByLabel('Message to Rushes');
  await note(page).evaluate((el) => (el as HTMLElement).blur());
  await page.keyboard.press('d'); // the agent's box
  await box(page).fill('Make the captions a bit');
  const there = async (p: Page) => {
    await expect(note(p)).toHaveValue('Tighter here');
    await expect(note(p)).toHaveAttribute('placeholder', time); // with the moment it is about
    await expect(box(p)).toHaveValue('Make the captions a bit');
  };
  await page.getByRole('tab', { name: 'Outputs' }).click();
  await page.getByRole('tab', { name: 'Review' }).click();
  await there(page);
  await page.goto('#/');
  await expect(page.locator('article[data-take]').first()).toBeVisible();
  await page.goto(`${T}review`);
  await there(page);
  await page.reload();
  await there(page);
  const next = await context.newPage();
  await next.goto(`${T}review`);
  await there(next);
  // sent is sent: it does not come back
  await note(next).press('Enter');
  await expect(next.getByText('Tighter here')).toBeVisible();
  await stored(next);
  await next.reload();
  await expect(note(next)).toHaveCount(0);
  await expect(next.getByText('Tighter here')).toBeVisible();
});

test('a reload keeps the steps back', async ({ page }) => {
  await reject(page, 1);
  await stored(page);
  await page.reload();
  await expect(decisions(page)).toContainText('1 rejected');
  await page.keyboard.press('Control+z');
  await expect(decisions(page)).toContainText('0 rejected');
});

test('a message in line is in every tab, and goes out once', async ({ page, context }) => {
  let going = true;
  const sent: string[] = [];
  const envelope = (data: unknown) => ({ rushes_json: 1, command: 'mock', ok: true, warnings: [], data });
  await context.route('**/api/runs', (r) => r.fulfill({ json: envelope(going ? [{ run_id: 'active-test', take: 'sample-take', profile: 'talking-head', state: 'running', argv: [] }] : []) }));
  await context.route('**/api/takes/*/thread*', async (r) => {
    const at = new Date().toISOString();
    if (r.request().method() !== 'POST') return r.fulfill({ json: envelope({ messages: sent.map((text, i) => ({ id: `m${i}`, from: 'you', text, at })) }) });
    const { text } = r.request().postDataJSON() as { text: string };
    sent.push(text);
    return r.fulfill({ json: envelope({ message: { id: `m${sent.length - 1}`, from: 'you', text, at }, reply: { id: `r${sent.length}`, from: 'rushes', text: 'Noted.', at }, run: null }) });
  });
  await page.goto(`${T}run`);
  const other = await context.newPage();
  await other.goto(`${T}run`);
  const queued = (p: Page) => p.getByRole('log').locator('.you').filter({ hasText: 'Queued' });
  const write = async (p: Page, text: string) => { const box = p.getByLabel('Message to Rushes'); await box.fill(text); await box.press('Enter'); };
  await write(page, 'No music');
  await expect(queued(other)).toHaveText(/No music/);
  await write(other, 'Shorter opening');
  await write(page, 'Bigger captions');
  for (const p of [page, other]) await expect(queued(p)).toHaveText([/No music/, /Shorter opening/, /Bigger captions/]);
  await queued(other).filter({ hasText: 'Bigger captions' }).getByRole('button', { name: 'Cancel' }).click();
  for (const p of [page, other]) await expect(queued(p)).toHaveCount(2);
  going = false;
  const go = /^(Make change|Go ahead)$/;
  await expect.poll(async () => { for (const p of [page, other]) { const b = p.getByRole('button', { name: go }); if (await b.isVisible()) await b.click().catch(() => undefined); } return sent; }, { timeout: 15_000 }).toEqual(['No music', 'Shorter opening']);
  for (const p of [page, other]) await expect(queued(p)).toHaveCount(0);
  await page.waitForTimeout(700); // time for a second one to go out, if there were one
  expect(sent).toEqual(['No music', 'Shorter opening']);
});
