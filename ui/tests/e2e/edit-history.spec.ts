import { expect, test, type Page } from '@playwright/test';

// The history of the edit (#850), on a mock of its own (`--history`: five changes by both and one named version).
const TAKE = 'sample-take';
const open = async (page: Page, view = 'review') => {
  await page.goto(`#/take/${TAKE}/talking-head/${view}`);
};
const list = (page: Page) => page.getByRole('region', { name: 'History', exact: true });
const rows = (page: Page) => list(page).getByRole('region', { name: 'Changes' }).getByRole('listitem');

test.describe.configure({ mode: 'serial' });

test('the list says what changed and who did it, and each change is undone on its own', async ({ page }) => {
  await open(page);
  await page.getByRole('tab', { name: 'History' }).click();
  await expect(rows(page)).toHaveCount(5);
  await expect(rows(page).nth(0)).toContainText('Quieter music under the voice');
  await expect(rows(page).nth(0)).toContainText('You, ');
  await expect(rows(page).nth(1)).toContainText('Agent, ');
  await expect(list(page)).toContainText('The video does not show the last changes yet.');
  await list(page).getByRole('button', { name: 'Undo: Start with “Nobody checks this”' }).click();
  await expect(list(page).getByRole('status')).toHaveText('Undone: Start with “Nobody checks this”.');
  await expect(rows(page).nth(0).getByRole('button', { name: /^Undo:/ })).toBeVisible(); // the later one stays
  await list(page).getByRole('button', { name: 'Put back: Start with “Nobody checks this”' }).click();
  await expect(rows(page).nth(1).getByRole('button', { name: /^Undo:/ })).toBeVisible();
});

test('a later change that needs the older one is asked about, and nothing happens on No', async ({ page }) => {
  await open(page);
  await page.getByRole('tab', { name: 'History' }).click();
  const undo = list(page).getByRole('button', { name: 'Undo: Bring back “This part took a week”' });
  await undo.click();
  const ask = page.getByRole('alertdialog', { name: 'Undo both?' });
  await expect(ask).toContainText('Caption at 0:42');
  await expect(ask).toContainText('It needs a sentence that stays, which this change made.');
  await ask.getByRole('button', { name: 'Keep everything' }).click();
  await expect(undo).toBeVisible();
  await undo.click();
  await ask.getByRole('button', { name: 'Undo both' }).click();
  await expect(list(page).getByRole('button', { name: /^Put back:/ })).toHaveCount(2);
  await page.keyboard.press('Control+Shift+Z');
  await expect(list(page).getByRole('button', { name: /^Put back:/ })).toHaveCount(0);
  await undo.click();
  await ask.getByRole('button', { name: 'Undo only this one' }).click();
  await expect(list(page).getByRole('button', { name: /^Put back:/ })).toHaveCount(1);
  await expect(list(page).getByRole('status')).toContainText('Not in the video until it is back: Caption at 0:42');
  await list(page).getByRole('button', { name: /^Put back:/ }).click();
  await expect(list(page).getByRole('button', { name: /^Put back:/ })).toHaveCount(0);
});

test('the usual keys undo and redo an applied change on every page, also with the list closed', async ({ page }) => {
  await open(page, 'outputs');
  await page.getByRole('tab', { name: 'Outputs' }).waitFor();
  await expect(page.getByRole('tab', { name: 'History' })).toBeVisible(); // the history has arrived
  await page.keyboard.press('Control+z');
  await expect(page.getByRole('status').filter({ hasText: 'Undone: Quieter music under the voice.' })).toBeVisible();
  await page.keyboard.press('Control+y');
  await expect(page.getByRole('status').filter({ hasText: 'Back in place: Quieter music under the voice.' })).toBeVisible();
});

test('a version is named, compared and gone back to', async ({ page }) => {
  await open(page);
  await page.getByRole('tab', { name: 'History' }).click();
  await list(page).getByRole('button', { name: 'Compare “Before the shorter opening” with now' }).click();
  await expect(list(page)).toContainText('The opening: only in the edit now');
  await list(page).getByRole('button', { name: 'Name this version' }).click();
  await page.keyboard.type('With the new opening');
  await page.keyboard.press('Enter');
  await list(page).getByRole('button', { name: 'Go back to “Before the shorter opening”' }).click();
  await expect(list(page).getByRole('button', { name: /^Put back:/ })).toHaveCount(2);
  // one of the two on its own: the other stays undone until Redo brings the rest of that step
  await list(page).getByRole('button', { name: 'Put back: Quieter music under the voice' }).click();
  await expect(list(page).getByRole('status')).toHaveText('Back in place: Quieter music under the voice.');
  await expect(list(page).getByRole('button', { name: /^Put back:/ })).toHaveCount(1);
  await list(page).getByRole('button', { name: 'Redo', exact: true }).click();
  await expect(list(page).getByRole('button', { name: /^Put back:/ })).toHaveCount(0);
  await list(page).getByRole('button', { name: 'Go back to “With the new opening”' }).click();
  await expect(list(page).getByRole('button', { name: /^Put back:/ })).toHaveCount(0);
});

test('before Apply, the page says what is made again and about how long', async ({ page }) => {
  await open(page);
  await page.locator('.dl li').first().waitFor();
  await page.keyboard.press('ArrowDown');
  await page.keyboard.press('r');
  await expect(page.getByText(/^Apply: makes \d+ steps again\. Time: about/)).toBeVisible();
  await page.keyboard.press('Control+z'); // the decision goes first, the applied changes stay
  await expect(page.getByText(/^Apply: makes/)).toHaveCount(0);
  await page.getByRole('tab', { name: 'History' }).click();
  await expect(list(page).getByRole('button', { name: /^Put back:/ })).toHaveCount(0);
});

test('on a phone the history is a sheet: everything in reach, nothing cut off', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await open(page, 'run');
  await page.getByRole('button', { name: 'More: cancel run, output folder, shortcuts' }).click();
  await page.getByRole('menuitem', { name: 'History of the edit' }).click();
  const sheet = page.getByRole('dialog', { name: 'History of the edit' });
  await expect(sheet.getByRole('button', { name: /^Undo:/ })).toHaveCount(5);
  expect(await sheet.evaluate((el) => [...el.querySelectorAll('*')].filter((x) => x.getBoundingClientRect().right > innerWidth + 1).length)).toBe(0);
  await sheet.getByRole('button', { name: 'Undo: Bring back “This part took a week”' }).click();
  const no = page.getByRole('button', { name: 'Keep everything' });
  await no.click(); // on top of the sheet, not behind it
  await expect(no).toBeHidden();
  await sheet.getByRole('button', { name: 'Close the history' }).click();
  await expect(sheet).toBeHidden();
});
