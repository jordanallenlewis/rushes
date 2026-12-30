// Real UI, simulated computers and files. Only the local mock receives requests.
import { expect, test, type Page } from './mock';
import type { Advice } from '../../src/lib/localModels';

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
  const included = sheet.locator('.plan summary');
  await included.press('Enter');
  await expect(sheet.getByText(/Small Multilingual/)).toBeVisible();
  await included.press('Enter');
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
  for (const checkbox of await sheet.getByRole('checkbox').all()) await checkbox.press('Space');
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

// Keep the model file and its Python runtime separate. The installer must never
// receive the empty request that would also install all the optional extras.
async function missingSpeech(page: Page, source = false) {
  const requests: unknown[] = [];
  const job = { run_id: 'setup-tools', take: 'setup', profile: 'tools', state: 'running' };
  const jobs = ['speech'];
  await page.route(/\/api\/local-models(?:\?profile=.*)?$/, async route => {
    const request = route.request();
    if (request.method() === 'POST' && request.postDataJSON().intent === 'setup') requests.push(request.postDataJSON());
    const response = await route.fetch();
    const json: { data: Advice } = await response.json();
    const speech = json.data.rows.find(row => row.job === 'speech')!;
    json.data.rows = [speech];
    if (job.state === 'running') {
      json.data.packages = source
        ? { jobs, source: true, command: 'uv sync --inexact --extra serve --extra asr' }
        : { jobs, previews: { speech: speech.current! },
            runtimes: [{ id: 'faster-whisper', jobs, name: 'Speech tools', licence: 'MIT', size: 80e6 }] };
      Object.assign(speech, { current: null, suggested: null, options: [] });
    }
    await route.fulfill({ response, json });
  });
  await page.route('**/api/setup/tools', route => {
    if (route.request().method() !== 'POST') return route.continue();
    requests.push(route.request().postDataJSON());
    return route.fulfill({ status: 202, json: { ok: true, data: job } });
  });
  await page.route('**/api/runs/setup-tools', route => route.fulfill({ json: { ok: true, data: job } }));
  await page.goto('');
  return { sheet: page.getByRole('dialog', { name: 'Set up Rushes' }), requests, job };
}

test.describe('missing speech tools', () => {
  test.use({ mock: ['--first-setup', '--empty', '--no-workers'] });

  for (const step of [1, 5]) {
    test('one press installs only the missing tools on step ' + step, async ({ page }) => {
      if (step === 5) await page.setViewportSize({ width: 390, height: 844 });
      const { sheet, requests, job } = await missingSpeech(page);
      if (step === 5) await sheet.getByRole('button', { name: /Speech & writing/ }).click();
      const install = sheet.getByRole('button', { name: 'Install missing tools' });
      await expect(sheet.getByText(step === 1 ? '867 MB to download' : '566 MB to download')).toBeVisible();
      await expect(sheet.getByText(/uv sync/)).toHaveCount(0);
      expect(requests).toEqual([]);
      await install.click();
      const bar = sheet.getByRole('progressbar', { name: 'All downloads' });
      await expect(bar).toBeVisible();
      await expect(sheet.getByRole('button', { name: /Installing tools/ })).toBeDisabled();
      await expect(sheet.getByRole('button', { name: 'Pause', exact: true })).toBeEnabled();
      await sheet.getByRole('button', { name: step === 1 ? /Speech & writing/ : /Language/ }).click();
      await expect(bar).toBeVisible();
      job.state = 'done';
      await expect(sheet.getByText(step === 1 ? '486 MB to download' : '787 MB to download')).toBeVisible();
      await expect(bar).toBeHidden();
      await expect(install).toHaveCount(0);
      expect(requests).toEqual([{ runtimes: ['faster-whisper'] }]);
    });
  }

  test('only an unsupported source checkout offers a command inside Details', async ({ page }) => {
    const { sheet, requests } = await missingSpeech(page, true);
    for (const step of [1, 5]) {
      if (step === 5) await sheet.getByRole('button', { name: /Speech & writing/ }).click();
      const command = sheet.getByText(/uv sync --inexact/);
      await expect(command).toBeAttached();
      await expect(command).toBeHidden();
      await expect(sheet.getByRole('button', { name: 'Install missing tools' })).toHaveCount(0);
      await sheet.getByText('Details', { exact: true }).click();
      await expect(command).toBeVisible();
      await expect(sheet.getByRole('button', { name: 'Skip for now' })).toBeEnabled();
    }
    expect(requests).toEqual([]);
  });
});
