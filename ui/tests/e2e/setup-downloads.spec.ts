// Real UI, simulated computers and files. Only the local mock receives requests.
import { expect, test } from './mock';

test.use({ mock: ['--first-setup', '--empty'], launchOptions: { args: ['--disable-gpu', '--disable-software-rasterizer'] } });

test('keyboard setup keeps Extras and privacy usable during retry, pause and resume', async ({ page }) => {
  const snapshot = async (state: string) => {
    if (!process.env.RUSHES_SETUP_PICTURES) return;
    for (const width of [390, 1440]) {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await page.screenshot({ path: '../.look/setup/download-' + state + '-' + width + '.png', animations: 'disabled' });
    }
  };
  const approved: unknown[] = [];
  await page.route('**/api/local-models', async route => {
    const req = route.request();
    if (req.method() === 'POST' && req.postDataJSON().intent === 'setup') {
      approved.push(req.postDataJSON().picks);
      if (approved.length === 1) return route.fulfill({ status: 503, json: {
        ok: false, error: { kind: 'network', message: 'The download stopped.', fix: 'Try again.' },
      } });
    }
    return route.continue();
  });
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('');
  const sheet = page.getByRole('dialog', { name: 'Set up Rushes' });
  const press = async (name: string | RegExp) => {
    const target = sheet.getByRole('button', { name, exact: typeof name === 'string' });
    await expect(target).toBeEnabled();
    await target.focus();
    await page.keyboard.press('Enter');
  };
  await press('Step by step');
  await press(/Speech & writing/);
  await expect(sheet.getByText(/Small Multilingual/)).toBeVisible();
  await press(/^Get .*tools/);
  await expect(sheet.getByRole('heading', { name: 'Would you like any extras?' })).toBeVisible();
  await expect(sheet.getByText('The download stopped.')).toBeVisible();
  await snapshot('retry');
  await press('Try again');
  const progress = sheet.getByRole('progressbar', { name: 'All downloads' });
  await expect(progress).toBeVisible();
  await press('Pause');
  await expect(sheet.getByRole('button', { name: 'Resume', exact: true })).toBeVisible();
  await snapshot('paused');
  const details = sheet.locator('.downloads summary');
  await details.press('Enter');
  await expect(sheet.getByRole('button', { name: 'Cancel downloads' })).toBeVisible();
  await snapshot('details');
  await details.press('Enter');
  expect(approved).toHaveLength(2);
  expect(approved[1]).toEqual(approved[0]);
  expect(approved[1]).not.toContainEqual(expect.objectContaining({ computer: 'desktop' }));
  const before = await progress.getAttribute('value');
  await page.reload();
  await expect(sheet.getByRole('heading', { name: 'Would you like any extras?' })).toBeVisible();
  await expect(sheet.getByRole('button', { name: 'Resume', exact: true })).toBeVisible();
  await expect(progress).toHaveAttribute('value', before!);
  expect(approved).toHaveLength(2);
  await press('Keep built-in tools');
  await expect(sheet.getByRole('heading', { name: 'What can go online?' })).toBeVisible();
  await press('Back');
  await expect(progress).toHaveAttribute('value', before!);
  await press('Resume');
  await expect(progress).toBeHidden({ timeout: 15000 });
  await press('Keep built-in tools');
  await press('Save and test');
  await expect(sheet.locator('video[aria-label="Finished example"]')).toBeVisible({ timeout: 15000 });
  expect(approved).toHaveLength(2);
});
