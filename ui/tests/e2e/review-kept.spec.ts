import { expect, test, type Page } from '@playwright/test';
import { resetFeedback } from './util';

// What somebody decided or typed in Review and did not save: a reload and a closed tab lose none of it, and the browser
// asks before it goes.
const REVIEW = '#/take/sample-take/talking-head/review';
const box = (page: Page) => page.locator('.side [data-agent-box]');
const agent = (page: Page) => page.getByRole('tab', { name: 'Agent' }).click();
const bar = (page: Page) => page.getByRole('region', { name: 'Shape the video' });
const save = (page: Page) => page.getByRole('button', { name: /^Save feedback/ });

test.beforeEach(async ({ page }) => { await resetFeedback(page); });

async function open(page: Page) {
  await page.goto(REVIEW);
  await expect(page.locator('.dl li').first()).toBeVisible();
}
async function work(page: Page) {
  await page.locator('.dl li .body').first().click();
  await page.keyboard.press('r');
  await expect(page.locator('.dl .tally')).toContainText('1 rejected');
  await page.keyboard.press('n');
  await page.keyboard.type('shorter here');
  await page.keyboard.press('Enter');
  await expect(bar(page)).toContainText('shorter here');
  await page.keyboard.press('n');
  await page.keyboard.type('the dog is too');
  await agent(page);
  await box(page).fill('could you make the');
}
async function allThere(page: Page) {
  await expect(page.locator('.dl .tally')).toContainText('1 rejected');
  await expect(bar(page)).toContainText('shorter here');
  await expect(page.getByRole('textbox', { name: 'Note at the playhead' })).toHaveValue('the dog is too');
  await agent(page);
  await expect(box(page)).toHaveValue('could you make the');
  await expect(save(page)).toHaveAccessibleName('Save feedback (unsaved)');
}
/** Reload as a person does, and say whether the browser asked first. */
async function reloads(page: Page): Promise<boolean> {
  let asked = false;
  page.once('dialog', (d) => { asked = d.type() === 'beforeunload'; void d.accept(); });
  await page.reload();
  page.removeAllListeners('dialog');
  return asked;
}

test('a reload keeps the decisions, the notes and the half typed words, and asks first', async ({ page }) => {
  await open(page);
  await work(page);
  expect(await reloads(page)).toBe(true);
  await allThere(page);
  // in another page of the project they wait as well
  await page.getByRole('tab', { name: 'Outputs' }).click();
  await page.getByRole('tab', { name: 'Review' }).click();
  await allThere(page);
});

for (const reopen of ['reload', 'new tab']) {
  test(`unsaved work survives a missing pagehide on immediate ${reopen}`, async ({ page, context }) => {
    // Simulate a crash. The page never gets to release its tab name or drafts.
    await page.addInitScript(() => addEventListener('pagehide', e => e.stopImmediatePropagation(), true));
    await open(page);
    await work(page);
    if (reopen === 'reload') {
      await reloads(page);
      await allThere(page);
    } else {
      await page.close();
      const next = await context.newPage();
      await open(next);
      await allThere(next);
    }
  });
}

test('a closed tab loses none of it, and once it is saved nobody asks', async ({ page, context }) => {
  await open(page);
  await work(page);
  await page.close();
  const next = await context.newPage();
  await open(next);
  await allThere(next);
  await next.keyboard.press('Control+s');
  await expect(save(next)).toHaveAccessibleName('Save feedback');
  await next.getByRole('textbox', { name: 'Note at the playhead' }).fill('');
  await next.getByRole('button', { name: 'Cancel', exact: true }).click();
  await box(next).fill('');
  expect(await reloads(next)).toBe(false);
  await expect(next.locator('.dl .tally')).toContainText('1 rejected'); // saved, not only kept
  await expect(box(next)).toHaveValue('');
  await expect(bar(next).getByRole('button', { name: /Add note/ })).toBeVisible();
});

test('a caption that is being corrected is kept too', async ({ page }) => {
  await open(page);
  await page.locator('.dl li[data-id^="caption:"] .body').first().click();
  await page.getByRole('tab', { name: 'Item' }).click();
  await page.getByRole('textbox', { name: 'Caption' }).fill('Other words');
  expect(await reloads(page)).toBe(true);
  await expect(bar(page)).toContainText(/Other words/);
});

test('a caption is kept as it is typed, also when the tab is closed', async ({ page, context }) => {
  await open(page);
  await page.locator('.dl li[data-id^="caption:"] .body').first().click();
  await page.getByRole('tab', { name: 'Item' }).click();
  await page.getByRole('textbox', { name: 'Caption' }).fill('Typed words');
  await page.close();
  const next = await context.newPage();
  await open(next);
  await expect(bar(next)).toContainText(/Typed words/);
});

test('a deleted project that Undo brings back has its unsaved choices', async ({ page }) => {
  await open(page);
  await page.locator('.dl li .body').first().click();
  await page.keyboard.press('r');
  await expect(page.locator('.dl .tally')).toContainText('1 rejected');
  await page.getByRole('button', { name: 'More: cancel run, output folder, shortcuts' }).click();
  await page.getByRole('menuitem', { name: 'Delete project…' }).click();
  await page.getByRole('alertdialog').or(page.getByRole('dialog')).getByRole('button', { name: /^Delete/ }).click();
  await page.getByRole('button', { name: 'Undo' }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Restored the project' })).toBeVisible();
  await open(page);
  await expect(page.locator('.dl .tally')).toContainText('1 rejected');
});

test('a copy of the tab keeps its own choices beside those of the first', async ({ page, context }) => {
  await open(page);
  const reject = (p: Page, n: number) => p.locator('.dl li.dec').nth(n).getByRole('button', { name: /^Reject/ }).click();
  await reject(page, 0);
  const [copy] = await Promise.all([context.waitForEvent('page'), page.evaluate(() => void window.open(location.href))]);
  await expect(copy.locator('.dl li').first()).toBeVisible();
  await expect(copy.locator('.dl .tally')).toContainText('0 rejected');
  await reject(copy, 3);
  await reject(page, 6);
  await copy.close();
  await page.close();
  const next = await context.newPage();
  await open(next);
  await expect(next.locator('.dl .tally')).toContainText('3 rejected');
});
