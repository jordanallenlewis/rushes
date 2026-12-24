import { expect, test, type Page } from '@playwright/test';

// A mock of its own (playwright.config.ts): an empty home with the first run not done. The tests run in this order.
const sheetOf = (page: Page) => page.getByRole('dialog', { name: 'Set up Rushes' });
const KEEP = 'Keep the GPU reserved while the studio is open';

test('Continue through every step leads to adding footage and ends the first run', async ({ page }) => {
  await page.goto('');
  const sheet = sheetOf(page);
  await expect(sheet).toBeVisible(); // it opens by itself on the first launch
  await expect(page).toHaveURL(/#\/setup$/);
  const title = sheet.getByRole('heading', { level: 2 });
  await expect(title).toHaveText('Choose the hardware Rushes may use');
  await expect(page.locator('.btn.primary')).toHaveCount(1);
  await sheet.getByRole('button', { name: 'Continue' }).click();
  await expect(title).toHaveText('Choose an AI service, or none');
  await expect(title).toBeFocused();
  await sheet.getByRole('button', { name: 'Continue' }).click();
  await expect(title).toHaveText('Add your footage');
  await expect(sheet.getByTestId('setup-drop')).toContainText('Drop a recording here');
  await sheet.getByRole('button', { name: 'Continue' }).click();
  await expect(page).toHaveURL(/#\/new$/);
  // done: the home offers a project, not the setup
  await page.goto('#/');
  await expect(page.getByRole('heading', { name: 'Drop footage to start a project' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Set up Rushes' })).toHaveCount(0);
  await expect(page.locator('.btn.primary')).toHaveText('New project');
});

test('choosing in every step, then the check says what ran where', async ({ page }) => {
  await page.goto('#/setup');
  const sheet = sheetOf(page);
  const steps = sheet.getByRole('navigation', { name: 'Setup steps' });
  await expect(steps.locator('[aria-current="step"]')).toContainText('Hardware');
  await expect(sheet.getByRole('switch', { name: /Example GPU 16/ })).toHaveAttribute('aria-checked', 'true');
  await expect(sheet.getByTestId('gpu-programs')).toHaveText('In use by example-game (4.2 GB)');
  await expect(sheet).not.toContainText(/\block(ed)?\b/i);
  await expect(sheet.locator('input[type="checkbox"], input[type="radio"]')).toHaveCount(0); // switches, not boxes
  await sheet.getByText('More options').click();
  await expect(sheet.getByRole('switch', { name: KEEP })).toHaveAttribute('aria-checked', 'false');
  await sheet.getByRole('switch', { name: KEEP }).click();
  await sheet.getByRole('switch', { name: /Example GPU 24/ }).click();
  await sheet.getByRole('button', { name: 'Continue' }).click();

  await sheet.getByRole('button', { name: 'Use this: No AI' }).click();
  await expect(sheet.locator('[data-service="none"]')).toContainText('In use');
  await expect(sheet.getByRole('heading', { name: 'No AI' })).toBeFocused();
  await sheet.getByRole('button', { name: 'Test these choices' }).click();
  await expect(sheet.getByRole('heading', { level: 2 })).toHaveText('Check that it works');
  await expect(page.locator('.btn.primary')).toHaveCount(1);

  await sheet.getByRole('button', { name: 'Run the test' }).click();
  const rows = sheet.locator('[data-check]');
  await expect(rows).toHaveCount(3); // no worker row: it was turned off
  await expect(rows.first()).toContainText('Example GPU 16');
  await expect(sheet.locator('[data-check="skipped"]')).toContainText('No AI');
  await expect(sheet).toContainText('At the speed just measured');
  await expect(sheet.getByRole('button', { name: 'Continue' })).toBeFocused();
  // a result is about the choice it tested
  await sheet.getByRole('button', { name: 'Back to the services' }).click();
  await sheet.getByRole('button', { name: 'Use this: Local model server' }).click();
  await expect(sheet.locator('[data-service="local"]')).toContainText('In use');
  await sheet.getByRole('button', { name: 'Test these choices' }).click();
  await expect(sheet.getByRole('button', { name: 'Run the test' })).toBeVisible();
  // "Skip setup" leaves for the project list
  await sheet.getByRole('button', { name: 'Skip setup' }).click();
  await expect(page).toHaveURL(/#\/$/);
  await expect(sheet).toBeHidden();
});

test('the Hardware screen and the settings change the same choices, and the GPU can be released', async ({ page }) => {
  await page.goto('#/hardware');
  const details = page.getByRole('complementary', { name: 'Device' });
  const keep = details.getByRole('switch', { name: KEEP });
  await expect(keep).toHaveAttribute('aria-checked', 'true'); // the test before this one chose the studio
  await keep.click();
  await expect(page.getByText('The GPU is reserved now for the open studio.')).toHaveCount(0);
  await keep.click();
  await expect(page.getByText('The GPU is reserved now for the open studio.')).toBeVisible();
  await expect(keep).toBeFocused();
  await page.getByRole('button', { name: 'Release the GPU' }).click();
  await expect(page.getByText('Released. Nothing was stopped.')).toBeVisible();
  await page.goto('#/settings/ai');
  await page.getByRole('switch', { name: 'Use OpenAI API' }).click();
  await expect(page.getByLabel('Model name')).toBeFocused();
  await page.getByLabel('Model name').fill('demo-large');
  await page.getByRole('button', { name: 'Use OpenAI API', exact: true }).click();
  await expect(page.locator('[data-service="provider:openai"]')).toContainText('In use');
  await page.getByRole('button', { name: 'Use this: No AI' }).click();
  await expect(page.locator('[data-service="none"]')).toContainText('In use');
  await page.goto('#/setup');
  await page.reload();
  await expect(sheetOf(page).getByRole('switch', { name: KEEP })).toHaveAttribute('aria-checked', 'true');
});

test.describe('the hardware step', () => {
  const plan = { items: [{ id: 'one', name: 'Example tool', size: '120 MB', licence: 'MIT' }], guides: ['An example hint.'] };
  const report = (ffmpeg: boolean) => ({ caps: { tools: { ffmpeg, ffprobe: ffmpeg } }, plan: ffmpeg ? { 'render/shorts encode': 'libx264' } : {}, core_models: { missing: [] }, best_tools: { 'Example extra': { ready: false, fix: 'Install the extra.' } } });
  async function open(page: Page, ffmpeg = true) {
    const envelope = (data: object) => ({ json: { rushes_json: 1, command: 'x', ok: true, warnings: [], error: null, data } });
    await page.route('**/api/setup/tools', (r) => r.fulfill(envelope(plan)));
    await page.route('**/api/doctor', (r) => r.fulfill(envelope({ ok: ffmpeg, report: report(ffmpeg), error: null, warnings: [] })));
    await page.goto('#/setup');
    await expect(sheetOf(page).locator('.device').first()).toBeVisible();
    return sheetOf(page);
  }

  for (const [width, height] of [[1440, 900], [1024, 768], [390, 844]]) {
    test(`the devices and Continue are in view, the rest is folded away at ${width} x ${height}`, async ({ page }) => {
      await page.setViewportSize({ width, height });
      const sheet = await open(page);
      for (const device of await sheet.locator('.device .name').all()) await expect(device).toBeInViewport({ ratio: 1 });
      await expect(sheet.getByRole('button', { name: 'Continue' })).toBeInViewport({ ratio: 1 });
      await expect(sheet.getByRole('button', { name: 'Add device' })).toBeHidden();
      await expect(sheet.getByText('Example tool')).toBeHidden();
      await expect(sheet.getByRole('alert')).toHaveCount(0);
      await sheet.getByText('Use another computer too').click();
      await expect(sheet.getByRole('button', { name: 'Add device' })).toBeVisible();
      await sheet.getByText('Tools on this computer').click();
      await expect(sheet.getByText('Example tool · 120 MB · MIT')).toBeVisible();
      await expect(sheet.getByRole('button', { name: 'Install first-choice tools' })).toBeVisible();
      await expect(sheet.getByText('An example hint.')).toBeVisible();
      await expect(sheet.getByText('Example extra')).toBeVisible();
      await expect(sheet.getByRole('button', { name: 'Check this computer again' })).toBeVisible();
    });
  }

  test('a missing part that blocks work is on the page with its fix, never folded away', async ({ page }) => {
    const sheet = await open(page, false);
    const alert = sheet.getByRole('alert');
    await expect(alert).toContainText('2 things to fix before a run.');
    await expect(alert).toContainText('ffmpeg is not on PATH.');
    await expect(alert).toContainText('Install ffmpeg 6 or newer');
    await expect(alert).not.toContainText('Example extra');
    await expect(alert).toBeInViewport({ ratio: 1 });
    expect(await alert.evaluate((el) => !!el.closest('details'))).toBe(false);
    await page.unroute('**/api/doctor');
    await alert.getByRole('button', { name: 'Check again' }).click();
    await expect(alert).toHaveCount(0);
  });
});
