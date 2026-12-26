// One line under the toolbar, the same on all pages of a project (#1148, behaviour 3; steering F10).
import { expect, test, type Page } from '@playwright/test';
import { lay, type End } from './world';
import { runLine } from './util';

const T = '#/take/sample-take/talking-head/';
const PAGES = ['storyboard', 'run', 'review', 'outputs'] as const;
const words = (page: Page) => runLine(page).evaluate((el) => (el as HTMLElement).innerText.replace(/\s+/g, ' ').trim());

for (const [width, height] of [[1920, 1080], [1280, 800], [390, 844]] as const) {
  test.describe(`${width} px`, () => {
    test.use({ viewport: { width, height }, hasTouch: width < 600, isMobile: width < 600 });
    const expected: [End, RegExp, string[]][] = [
      ['running', /^Colouring|^Grading|picture/i, ['Pause']],
      ['signoff', /^Waiting for you: is the cut right\?/, width < 600 ? ['Looks right', 'Change'] : ['Looks right, continue', 'Change something']],
      ['stage', /^Rushes could not finish the cut/, ['Try again', width < 600 ? 'Why' : 'See why']],
      ['cancelled', /^Stopped at/, ['Resume']],
      ['done', /^Ready/, []],
    ];
    for (const [end, says, buttons] of expected) {
      test(`is the same on every page: ${end}`, async ({ page }) => {
        await lay(page, { end, board: 'made' });
        const seen = new Set<string>();
        const boxes = new Set<string>();
        for (const view of PAGES) {
          await page.goto(T + view);
          await expect(runLine(page)).toHaveCount(1);
          await expect.poll(() => words(page)).toMatch(says);
          await expect(runLine(page).getByRole('button')).toHaveText(buttons);
          // one white button on the page; Keep belongs to the decision that is open
          expect((await page.locator('.btn.primary:visible:not([aria-pressed])').allTextContents()).length, view).toBeLessThanOrEqual(1);
          seen.add((await words(page)).replace(/\d+:\d\d · /, ''));
          const b = (await runLine(page).boundingBox())!;
          boxes.add(`${b.y} ${b.height}`);
          expect(await runLine(page).evaluate((el) => el.scrollWidth <= el.clientWidth), view).toBe(true);
        }
        expect([...seen]).toHaveLength(1);
        expect([...boxes]).toHaveLength(1); // one place, one height
        expect(Number([...boxes][0].split(' ')[1])).toBe(width < 600 ? 56 : 32);
      });
    }
  });
}

test('the question is answered from the storyboard too, and the page stays', async ({ page }) => {
  await lay(page, { end: 'signoff', board: 'made' });
  for (const view of PAGES) {
    await page.goto(T + view);
    const sign = page.waitForRequest((r) => r.method() === 'POST' && /\/signoff\//.test(r.url()));
    await page.route(/\/signoff\/\w+$/, (r) => r.fulfill({ json: { rushes_json: 1, command: 'signoff', ok: true, error: null, warnings: [], data: { path: '', enforced: true, signed: null, groups: [] } } }));
    await runLine(page).getByRole('button', { name: 'Looks right, continue' }).click();
    await sign;
    await expect(page).toHaveURL(new RegExp(`/${view}$`));
  }
});

test('Change something leads to the words for it, from every page', async ({ page }) => {
  await lay(page, { end: 'signoff', board: 'made' });
  for (const view of PAGES) {
    await page.goto('about:blank');
    await page.goto(T + view);
    await runLine(page).getByRole('button', { name: 'Change something' }).click();
    await expect(page).toHaveURL(/\/review$/);
    await expect(page.getByLabel('Message to Rushes')).toBeFocused();
  }
});

test('sign-off is not offered on a finished video that nothing holds', async ({ page }) => {
  await page.goto(`${T}review`);
  await expect(page.locator('li.dec').first()).toBeVisible();
  await expect(page.getByRole('button', { name: /^(Sign|Signed)\b/ })).toHaveCount(0);
});
