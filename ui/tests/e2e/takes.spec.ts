import { expect, test } from '@playwright/test';
import { waitIdle } from './util';

test('take list shows single and multi-file takes', async ({ page }) => {
  await page.goto('');
  await expect(page.getByRole('heading', { name: /^Projects/ })).toBeVisible();
  const sample = page.locator('[data-take="sample-take"]');
  await expect(sample).toContainText(/Done|Running/); // run.spec may be running it in the other worker
  const obs = page.locator('[data-take="obs-take"]');
  await expect(obs).toContainText('3 files');
  await expect(obs.getByLabel('Sources')).toContainText('Camera');
  await expect(obs.getByLabel('Sources')).toContainText('Screen');
  await expect(obs.getByLabel('Sources')).toContainText('Program');
  await expect(obs.getByLabel('Sources')).toContainText('4K');
});

test('shortcut sheet opens with ? and closes with Escape', async ({ page }) => {
  await page.goto('');
  await expect(page.locator('.toolbar')).toBeVisible(); // the page is drawn once the server has answered; a key before that is nobody's
  await page.keyboard.press('Shift+?');
  const sheet = page.getByRole('dialog', { name: 'Keyboard shortcuts' });
  await expect(sheet).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(sheet).toBeHidden();
});

test('the tokenised URL redirects to drop ?t= and the page runs on the per-port cookie', async ({ page, baseURL }) => {
  const r = await page.request.get(baseURL!, { maxRedirects: 0 });
  expect(r.status()).toBe(303);
  expect(r.headers()['location']).not.toContain('t=');
  expect(r.headers()['set-cookie']).toMatch(/^rushes_t_\d+=/);
  await page.goto('');
  expect(page.url()).not.toContain('t=');
  await expect(page.locator('article[data-take]').first()).toBeVisible();
  const bad = await page.request.post('api/takes/sample-take/run', { headers: { 'Content-Type': 'text/plain' }, data: '{}' });
  expect(bad.status()).toBe(415);
});

test('a take that never ran: the event stream is refused (4404) and the run view says so calmly', async ({ page }) => {
  await page.goto('#/take/obs-take/screen-tutorial/run');
  await expect(page.getByRole('status').filter({ hasText: 'Not started' })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'This project has not run yet' })).toBeVisible();
  const src = page.getByLabel('Footage of this project');
  await expect(src).toContainText('Camera');
  await expect(src).toContainText('Screen');
  await expect(src).toContainText('Program');
});

test('bad deep links show an error instead of a fake run', async ({ page }) => {
  await page.goto('#/take/no-such-take/talking-head/run');
  await expect(page.getByRole('heading', { name: 'No project called no-such-take' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Back to projects' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Start', exact: true })).toHaveCount(0);
  await expect(page.getByText('Reconnecting', { exact: true })).toHaveCount(0);
});

test('a finished project opens where its video can be watched and changed', async ({ page }) => {
  await page.route('**/api/takes', (route) =>
    route.fulfill({
      contentType: 'application/json',
      body: JSON.stringify({
        rushes_json: 1,
        ok: true,
        data: [{ take: 'finished-take', path: 'finished-take', videos: ['take.mp4'], profiles: ['talking-head'], runs: [{ profile: 'talking-head', outdir: 'run', status: 'done', master: true, draft: false, running: null }] }],
      }),
    }),
  );
  await page.goto('');
  await page.getByRole('button', { name: 'Open', exact: true }).click();
  await expect(page).toHaveURL(/#\/take\/finished-take\/talking-head\/review$/);
  await page.goBack();
  await page.getByRole('button', { name: 'Outputs', exact: true }).click(); // the files it made are one press away too
  await expect(page).toHaveURL(/#\/take\/finished-take\/talking-head\/outputs$/);
});

test('completed take detail asks before starting another run', async ({ page }) => {
  await waitIdle(page);
  await page.goto('#/take/sample-take/talking-head/run');
  // Another spec may have started a run on the shared mock take just now: wait for it to end.
  await expect(page.getByRole('status').filter({ hasText: /Done|Stopped/ })).toBeVisible({ timeout: 40_000 });
  await page.getByRole('button', { name: 'More: cancel run, output folder, shortcuts' }).click();
  await page.getByRole('menuitem', { name: /Run again|Run from the start/ }).click();
  const dialog = page.getByRole('alertdialog');
  await expect(dialog).toContainText('Run “Welcome to the sample take” again? A new full run may replace its videos for the profile Talking head.');
  await dialog.getByRole('button', { name: 'Cancel' }).click();
});
