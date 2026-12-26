// Every cut says why (#1107), and a question about one gets that reason with a change to take or to leave (#813).
import { expect, test } from './mock';

const PROGRAM_WORDS = /false_start|aside_to_editor|\bretake\b|edits\.json|no_clean_cut|\bundefined\b/;
const review = '#/take/sample-take/talking-head/review';

test.beforeEach(async ({ page }) => {
  // a false start inside a sentence, as the review pack of a recording with one has it
  await page.route('**/api/takes/*/review-pack*', async (route) => {
    const res = await route.fetch();
    const doc = await res.json();
    const trim = (n: number, more: object) => ({ id: `trim:000000000${n}`, rev: 'aaaaaaaa', n, anchor: 'take', key: ['main', 35500, 36900], stale: false, rush: 'main', reason: 'false_start', why: 'false_start', action: 'cut', text: 'And we are seeing the,', src0: 35.5, src1: 36.9, cut0: 35.3, cut1: 37.4, ref: 'trim:main:35500-36900', ...more });
    doc.data.trims = [
      trim(1, { says: 'Cut: starts the sentence again', stays: { text: 'and we are seeing the', src0: 37.7, src1: 38.6, out0: 18.9 } }),
      trim(2, { reason: 'filler', why: 'tight', action: 'keep', text: 'um', src0: 39.2, src1: 39.3, cut0: null, cut1: null, says: 'Kept: there is no room for a clean cut beside the next word' }),
    ];
    await route.fulfill({ response: res, json: doc });
  });
  await page.goto(review);
});

test('a cut says why, and the words that stayed are one click away', async ({ page }) => {
  const row = page.locator('.dec', { hasText: 'And we are seeing the' });
  await expect(row).toContainText('Cut: starts the sentence again');
  await row.locator('.body').click();
  const item = page.getByLabel('Selected decision');
  await expect(item).toContainText('Cut: starts the sentence again.');
  await item.getByRole('button', { name: /What stays: “and we are seeing the”/ }).click();
  await expect(page.getByRole('slider', { name: 'Playhead' })).toHaveAttribute('aria-valuetext', /^0:18\.9/);
  await expect(page.locator('.dec', { hasText: 'Oops, let me say that again.' })).toContainText('Cut: talks about the recording, not to the viewer');
  expect(await page.locator('body').innerText()).not.toMatch(PROGRAM_WORDS);
});

test('“why this cut?” names the recorded reason, and its suggestion is taken or left', async ({ page }) => {
  await page.locator('.dec', { hasText: 'The first thing you need to know is that.' }).first().locator('.body').click();
  await page.getByRole('tab', { name: 'Agent' }).click();
  const ask = async (text: string) => { await page.getByLabel('Message to Rushes').fill(text); await page.getByLabel('Message to Rushes').press('Enter'); };
  await ask('Why this cut?');
  const log = page.getByRole('log');
  await expect(log).toContainText('Cut: says it again later (what stays: “The first thing you need to know is” at 0:07).');
  const offer = page.getByTestId('thread-offer');
  await expect(offer).toContainText('I can change it: put back “The first thing you need to know is that.”');
  await offer.getByRole('button', { name: /^Leave it/ }).click();
  await expect(offer).toHaveText('Left as it is.');
  await expect(log).not.toContainText('Changed:');
  await ask('Why this cut?');
  await page.getByRole('button', { name: /^Do it/ }).click();
  await page.getByRole('button', { name: 'Make change' }).click(); // the recorded run took minutes: the person is told first
  await expect(offer.last()).toContainText('Done: put back');
  await expect(log).toContainText('Changed: Put back “The first thing you need to know is that.”');
  await expect(log.getByRole('button', { name: 'Undo' })).toBeVisible();
  await page.reload(); // it is in the conversation, not only on the page
  await page.getByRole('tab', { name: 'Agent' }).click();
  await expect(page.getByTestId('thread-offer').first()).toHaveText('Left as it is.');
});

test('on a phone the reason stands whole under the words', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const row = page.locator('.dec', { hasText: 'And we are seeing the' });
  await row.scrollIntoViewIfNeeded();
  const says = row.getByText('Cut: starts the sentence again');
  await expect(says).toBeVisible();
  expect(await says.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  await row.locator('.body').click(); // no panel stands beside the list: the words that stayed are under the row
  const stays = row.getByRole('button', { name: /What stays: “and we are seeing the”/ });
  expect((await stays.boundingBox())!.height).toBeGreaterThanOrEqual(24);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await stays.click();
  await expect(page.getByText('0:18.90').first()).toBeVisible();
});
