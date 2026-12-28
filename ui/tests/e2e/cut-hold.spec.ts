import { expect, test, startMock, type Page } from './mock';

// Each test signs the same project. Give it its own run and signatures.
test.use({ baseURL: async ({ mock }, use) => {
  const server = await startMock(mock!);
  try { await use(server.url); } finally { server.stop(); }
} });

// The run asks for the cut before the slow steps. The cut is signed in Review's own menu, and the way on is there.
async function askForTheCut(page: Page, project: string) {
  await page.goto(`#/take/${project}/run`);
  await page.getByRole('button', { name: 'More: cancel run, output folder, shortcuts' }).click();
  await page.getByRole('menuitem', { name: /Run again|Run from the start/ }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Run again' }).click();
  await expect(page.locator('.status-strip h1')).toHaveText('Waiting for you to sign off the cut', { timeout: 40_000 });
}
async function signInTheMenu(page: Page) {
  await page.getByRole('tab', { name: /^Review/ }).first().click();
  await page.getByRole('button', { name: /^Signed/ }).click();
  await page.getByRole('group', { name: 'Sign off Cut' }).getByRole('button', { name: 'Sign', exact: true }).click();
  await expect(page.getByRole('button', { name: /^Signed 1/ })).toBeVisible();
  await page.keyboard.press('Escape');
}
const continues = (page: Page) => page.waitForRequest((r) => r.method() === 'POST' && /\/api\/takes\/[^/]+\/run$/.test(r.url()));

test('the tabs of Review leave the project name line alone', async ({ page }) => {
  // every tab there can be, and the button that signs
  await page.route(/\/api\/contract/, async (route) => {
    const answer = await route.fetch();
    const doc = await answer.json();
    doc.data.serve.capabilities.storyboard = true;
    await route.fulfill({ response: answer, json: doc });
  });
  await askForTheCut(page, 'sample-take/talking-head');
  await page.getByRole('tab', { name: /^Review/ }).first().click();
  await expect(page.locator('[data-command="review.sign"]')).toBeVisible();
  await expect(page.locator('.toolbar .tabs button')).toHaveCount(4);
  for (const width of [1440, 1280, 1100]) {
    await page.setViewportSize({ width, height: 900 });
    const over = await page.evaluate(() => {
      const tabs = document.querySelector('.toolbar .tabs')!.getBoundingClientRect();
      const line = [...document.querySelectorAll('.toolbar .lead *, .toolbar .trail *')].map((e) => e.getBoundingClientRect()).filter((r) => r.width && r.bottom > tabs.top + 1 && r.top < tabs.bottom - 1);
      return line.filter((r) => r.right > tabs.left && r.left < tabs.right).length;
    });
    expect(over, `${width} px`).toBe(0);
  }
});

test('a cut signed in the menu of Review leads on, from Review and from Run', async ({ page }) => {
  await askForTheCut(page, 'sample-take/talking-head');
  await signInTheMenu(page);
  await expect(page.locator('[data-command="review.sign"]')).toHaveText('Continue');
  await page.getByRole('tab', { name: /^Run/ }).first().click();
  await expect(page.locator('.status-strip h1')).toHaveText('The cut is signed off');
  await expect(page.locator('.status-strip button')).toHaveText('Continue');
  const run = continues(page);
  await page.locator('.status-strip').getByRole('button', { name: 'Continue' }).click();
  await run;
  // the next question is one that can be answered
  await expect(page.locator('.status-strip h1')).toHaveText('Waiting for you to sign off the look', { timeout: 40_000 });
});

test('on a phone the way on is in the bar', async ({ page }) => {
  await askForTheCut(page, 'sample-take/talking-head');
  await page.getByRole('tab', { name: /^Review/ }).first().click();
  const nextRun = continues(page);
  await page.locator('[data-command="review.sign"]').click();
  expect((await nextRun).postDataJSON()).toMatchObject({ signoff: true });
  await expect(page.locator('.status-strip h1')).toHaveText('Waiting for you to sign off the look', { timeout: 40_000 });
  await page.setViewportSize({ width: 393, height: 852 });
  await page.goto('#/take/sample-take/talking-head/review');
  await expect(page.locator('.primary-control')).toHaveText('Sign off', { timeout: 40_000 });
  for (const [group, next] of [['Look', 'Sign off'], ['Package', 'Build']]) {
    await page.getByRole('button', { name: /^Signed/ }).click();
    await page.getByRole('group', { name: `Sign off ${group}` }).getByRole('button', { name: 'Sign', exact: true }).click();
    await page.keyboard.press('Escape');
    await expect(page.locator('.primary-control')).toHaveText(next);
  }
  const run = continues(page);
  await page.locator('.primary-control').click();
  await run;
});
