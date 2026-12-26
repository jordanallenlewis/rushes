import { expect, test } from '@playwright/test';
import { phoneBarDistinct, runLine, standing } from './util';

test('a held render signs the requested group before continuing', async ({ page }) => {
  await page.goto('#/take/sample-take/talking-head/run');
  await page.getByRole('button', { name: 'More: cancel run, output folder, shortcuts' }).click();
  await page.getByRole('menuitem', { name: /Run again|Run from the start/ }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Run again' }).click();
  await expect(standing(page).filter({ hasText: 'Waiting for you' })).toBeVisible({ timeout: 30_000 });
  await expect(page.locator('.status-strip h1')).toHaveText('Waiting for you to sign off the look', { timeout: 40_000 });
  await expect(runLine(page)).toContainText('Waiting for you: is the look right?');
  await expect(runLine(page)).toContainText('Picture, blur, music.');
  expect(await page.locator('.btn.primary:visible').count()).toBe(1);
  await expect(page.getByTestId('agent-now')).toHaveCount(0);
  await expect(page.getByTestId('agent-question')).toHaveCount(0);
  await expect(page.getByText(/the run stopped/)).toHaveCount(0);
  await expect(page.getByRole('button', { name: /^Questions for you/ })).toHaveCount(0);
  // #236: on a phone the line signs off, and no item of the bar repeats another's name
  await page.setViewportSize({ width: 393, height: 852 });
  expect(await phoneBarDistinct(page)).toBe('');
  await expect(runLine(page).getByRole('button')).toHaveText(['Looks right', 'Change']);
  await page.setViewportSize({ width: 1600, height: 1000 });
  const sign = page.waitForRequest((r) => r.method() === 'POST' && /\/signoff\/look/.test(r.url()));
  const run = page.waitForRequest((r) => r.method() === 'POST' && /\/api\/takes\/sample-take\/run/.test(r.url()));
  await page.getByRole('button', { name: 'Looks right, continue' }).click();
  await sign;
  await run;
});

// #1076: the page never shows the end of the build that waited as a failure.
test('after the last sign-off the page says that the build starts', async ({ page }) => {
  let groups = ['signed', 'signed', 'unsigned'];
  const status = () => ({ rushes_json: 1, command: 'signoff status', ok: true, error: null, warnings: [], data: { path: 'signoff.json', enforced: true, signed: null, groups: ['cut', 'look', 'package'].map((group, i) => ({ group, stages: ['captions'], missing: [], waiting: [], state: groups[i], changed: [], drafts_changed: [], at: null, note: '', sample: '', can_sign: true })) } });
  await page.route(/\/signoff(\/package)?(\?|$)/, (route) => {
    if (route.request().method() === 'POST') groups = ['signed', 'signed', 'signed'];
    return route.fulfill({ json: status() });
  });
  await page.goto('#/take/sample-take/talking-head/run');
  await page.getByRole('button', { name: 'More: cancel run, output folder, shortcuts' }).click();
  await page.getByRole('menuitem', { name: /Run again|Run from the start/ }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Run again' }).click();
  const title = page.locator('.status-strip h1');
  await expect(title).toHaveText('Waiting for you to sign off the package', { timeout: 40_000 });
  let go = () => {};
  const asked = new Promise<void>((resolve) => (go = resolve));
  await page.route(/\/api\/takes\/sample-take\/run/, async (route) => { await asked; await route.abort(); });
  await page.getByRole('button', { name: 'Looks right, continue' }).click();
  await expect(title).toHaveText('Starting the run');
  await expect(page.getByRole('button', { name: 'Try again' })).toHaveCount(0);
  go(); // the build could not start: it can be started again, and nothing says that the video failed
  await expect(title).toHaveText('All signed');
  await expect(runLine(page).getByRole('button', { name: 'Make the video' })).toBeVisible();

  // the build was started but has not said anything yet: the page still has the end of the one before it
  await page.unroute(/\/api\/takes\/sample-take\/run/);
  await page.route(/\/api\/takes\/sample-take\/run/, (route) => route.fulfill({ status: 202, json: { rushes_json: 1, command: 'run', ok: true, error: null, warnings: [], data: { run_id: 'late' } } }));
  await page.route(/\/api\/runs(\?|$)/, (route) => route.fulfill({ json: { rushes_json: 1, command: 'serve runs', ok: true, error: null, warnings: [], data: [{ run_id: 'late', take: 'sample-take', profile: 'talking-head', state: 'running', started: Date.now() / 1000 + 3600, argv: [], exit: null }] } }));
  const known = page.waitForResponse(/\/api\/runs(\?|$)/);
  await runLine(page).getByRole('button', { name: 'Make the video' }).click();
  await known;
  await page.waitForTimeout(1500); // the request itself is long over
  await expect(title).toHaveText('Starting the run');
});
