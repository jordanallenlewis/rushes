import { expect, test } from '@playwright/test';
import { openMode } from './util';

// A server without the R1/R3 capabilities: the controls say "coming soon" instead of failing.
test('feedback and drafts show as coming soon', async ({ page }) => {
  await page.goto('#/take/sample-take/talking-head/review');
  await expect(page.getByTestId('save-state')).toHaveText('This Rushes is too old to save decisions. Update it.');
  await expect(page.getByRole('tab', { name: /Draft/ })).toContainText('soon');
  await page.getByRole('button', { name: 'Look', exact: true }).click();
  await expect(page.getByRole('button', { name: /Preview draft/ })).toContainText('soon');
});

// GUI2 graceful absence: a server without SCHED fields or frame history shows the Device card and no lanes; the live
// scrub still works from the frames this page saw arrive.
test('no SCHED fields: no lanes; scrub from captured frames', async ({ page }) => {
  await page.goto('#/take/sample-take/talking-head/run');
  await page.locator('.phases button').first().click();
  await expect(page.locator('.run-view section .step').first()).toBeVisible();
  await expect(page.getByRole('region', { name: 'Machine lanes' })).toHaveCount(0);
  await page.getByRole('button', { name: 'More: cancel run, output folder, shortcuts' }).click();
  await page.getByRole('menuitem', { name: /Run again|Run from the start/ }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Run again' }).click();
  await expect(page.getByAltText('Latest preview')).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole('region', { name: 'Machine lanes' })).toHaveCount(0);
  await expect(page.getByRole('slider', { name: /^Scrub rendered video frames$/ })).toBeVisible({ timeout: 30_000 });
  await page.getByRole('button', { name: 'More: cancel run, output folder, shortcuts' }).click();
  await page.getByRole('menuitem', { name: 'Cancel run' }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Cancel run' }).click();
});

test('without capabilities.signoff, Hands-on is off: a tap explains, and the run goes as guided', async ({ page }) => {
  await page.goto('#/take/sample-take/talking-head/run');
  await openMode(page);
  const on = page.getByRole('radio', { name: 'Hands-on' });
  await expect(on).toHaveAttribute('aria-disabled', 'true');
  await on.click({ force: true }); // aria-disabled: Playwright would wait; a real tap reaches it
  await expect(page.getByRole('status').filter({ hasText: /Hands-on needs a newer serve/ })).toBeVisible();
  await expect(page.getByRole('radio', { name: 'Guided' })).toHaveAttribute('aria-checked', 'true'); // the default
  await page.evaluate(() => localStorage.setItem('rushes.autonomy', 'hands-on')); // chosen on a newer serve earlier
  await page.reload();
  await openMode(page);
  await expect(page.getByRole('radio', { name: 'Guided' })).toHaveAttribute('aria-checked', 'true');
  const req = page.waitForRequest((r) => r.method() === 'POST' && /\/api\/takes\/[^/]+\/run/.test(r.url()));
  await page.getByRole('menuitem', { name: /Run again|Run from the start/ }).click(); // the menu is still open
  await page.getByRole('alertdialog').getByRole('button', { name: 'Run again' }).click();
  expect((await req).postDataJSON()).toEqual({ profile: 'talking-head' });
  await page.getByRole('button', { name: 'More: cancel run, output folder, shortcuts' }).click();
  await page.getByRole('menuitem', { name: 'Cancel run' }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Cancel run' }).click();
});

test('the run body is strict: an unknown key, or signoff on a serve without it, is a 400', async ({ request }) => {
  const r = await request.post('api/takes/sample-take/run?t=e2e', { data: { profile: 'talking-head', signoff: true } });
  expect(r.status()).toBe(400);
  expect((await r.json()).error.message).toContain('unknown key signoff');
  const r2 = await request.post('api/takes/sample-take/run?t=e2e', { data: { profile: 'talking-head', colour: 'red' } });
  expect(r2.status()).toBe(400);
});

// Shared styles while their site is not open: no button, link or command leads there, and an old link says what works today.
test('without a site for shared styles, nothing leads to one', async ({ page }) => {
  const asked: string[] = []; page.on('request', (r) => { if (r.url().includes('/api/hub')) asked.push(r.url()); });
  // a profile of one's own, the kind that could be shared
  await page.route('**/api/profiles', async (r) => {
    const got = await (await r.fetch()).json(); const rows = Array.isArray(got.data) ? got.data : got.data.profiles;
    rows.push({ ...rows[0], name: 'my-own' });
    await r.fulfill({ json: got });
  });
  await page.goto('#/profiles/my-own');
  await expect(page.locator('[data-profile="my-own"]')).toBeVisible();
  await expect(page.locator('[data-profile]').first()).toBeVisible();
  await expect(page.locator('a[href*="#/styles"], a[href$="/share"]')).toHaveCount(0);
  await expect(page.getByText(/find more styles|share this style|shared styles/i)).toHaveCount(0);
  await page.keyboard.press('Control+k');
  const palette = page.getByRole('dialog', { name: 'Command palette' });
  await palette.getByRole('combobox').fill('styles');
  await expect(palette.getByRole('option', { name: /Profiles/ })).toBeVisible();
  await expect(palette.getByRole('option', { name: /find more styles/i })).toHaveCount(0);
  await page.keyboard.press('Escape');
  for (const to of ['#/styles', '#/styles/sam/loud', '#/profiles/vlog/share']) {
    await page.goto(to);
    await expect(page.getByRole('heading', { name: 'Shared styles are not open yet' })).toBeVisible();
    await expect(page.getByRole('link', { name: 'Go to your styles' })).toHaveAttribute('href', '#/profiles');
  }
  await page.goto('#/new');
  await page.getByLabel('Project name').fill(`closed-${Date.now()}`);
  await page.getByRole('button', { name: 'Create folder' }).click();
  await page.locator('input[type=file]').setInputFiles({ name: 'camera.mp4', mimeType: 'video/mp4', buffer: Buffer.alloc(2048) });
  await expect(page.getByTestId('take-files')).toContainText('camera.mp4');
  await page.getByRole('button', { name: 'Continue' }).click();
  await expect(page.getByRole('heading', { name: 'Choose how this project runs' })).toBeVisible();
  await expect(page.locator('.profile-grid input').first()).toBeAttached();
  await expect(page.locator('a[href*="#/styles"]')).toHaveCount(0);
  expect(asked).toEqual([]);
});
