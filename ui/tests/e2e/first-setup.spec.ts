// A clean installation per journey. Loopback stays available when the outside connection is down.
import { expect, startMock, test, type Locator, type Page } from './mock';

test.use({ mock: null, launchOptions: { args: ['--disable-gpu', '--disable-software-rasterizer'] }, reducedMotion: 'reduce' });

async function enter(page: Page, target: Locator) {
  await expect(target).toBeEnabled();
  for (let i = 0; i < 70; i++) {
    if (await target.evaluate(el => document.activeElement === el)) {
      await page.keyboard.press('Enter');
      return;
    }
    await page.keyboard.press('Tab');
  }
  throw new Error('The keyboard could not reach ' + target);
}

async function offline(page: Page, url: string) {
  const unexpected: string[] = [];
  await page.addInitScript(() => Object.defineProperty(navigator, 'onLine', { value: false }));
  await page.route('**/*', route => {
    const req = route.request();
    const dest = new URL(req.url());
    if (dest.origin !== new URL(url).origin) {
      unexpected.push(dest.origin);
      return route.abort();
    }
    if (req.method() === 'POST') {
      // The local status check reads no account from the web. A cached tool may run a trial.
      if (dest.pathname.endsWith('/local-models/hub') && req.postDataJSON().action === 'status') return route.continue();
      // Saving the preference locally is allowed. An offline update check or install is not.
      if (dest.pathname === '/api/updates' && req.postDataJSON().auto === true) return route.continue();
      if (/\/(workers|sharing|hub|plugins|hugging-face|updates|telemetry)(\/|$)/.test(dest.pathname)) unexpected.push(dest.pathname);
      if (dest.pathname.endsWith('/local-models') && req.postDataJSON().intent === 'setup') {
        for (const pick of req.postDataJSON().picks) if (pick.extra !== 0 || pick.computer !== 'local') unexpected.push(pick.job);
      }
    }
    return route.continue();
  });
  await page.route('**/api/hardware', async route => {
    if (route.request().method() !== 'GET') return route.fallback();
    const response = await route.fetch();
    const json = await response.json();
    Object.assign(json.data, { gpus: [], gpu: { available: false, chosen: false, missing: null }, worker: null });
    json.data.cpu.cores = 8;
    await route.fulfill({ response, json });
  });
  await page.route(/\/api\/workers(\?.*)?$/, async route => {
    if (route.request().method() !== 'GET') return route.fallback();
    const response = await route.fetch();
    const json = await response.json();
    json.data.workers = [{ id: 'office', name: 'Office computer', source: 'paired', address: '', version: '0.4.2',
      state: 'busy', why: 'An edit is running.', update: null, devices: [{ backend: 'cuda', memory_gb: 12, on: true }], both: false }];
    await route.fulfill({ response, json });
  });
  return unexpected;
}

for (const width of [1440, 390]) {
  test('step by step, offline with a busy paired computer, keyboard only at ' + width, async ({ page }) => {
    const server = await startMock(['--empty', '--first-setup']);
    try {
      const errors: string[] = [];
      page.on('pageerror', e => errors.push(e.message));
      const unexpected = await offline(page, server.url);
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await page.goto(server.url);
      const sheet = page.getByRole('dialog', { name: 'Set up Rushes' });
      const button = (name: string) => sheet.getByRole('button', { name, exact: true });
      const shot = async (label: string) => {
        if (!process.env.RUSHES_SETUP_PICTURES) return;
        await page.evaluate(() => document.fonts.ready);
        await page.screenshot({ path: '../.look/setup/' + label + '-' + width + '.png', animations: 'disabled' });
      };
      const labels = ['language', 'computers', 'projects', 'taste', 'speech', 'extras', 'privacy', 'video'];
      for (const [i, label] of labels.entries()) {
        const heading = sheet.getByRole('heading', { name: new RegExp('Step ' + (i+1) + ' of 8') });
        await expect(heading).toBeFocused();
        await expect(button('Skip for now')).toBeVisible();
        expect(await sheet.locator('.body').evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
        await expect(sheet.locator('.page')).toHaveCSS('animation-name', 'none');
        await expect(button('Back')).toBeVisible();
        await expect(sheet.locator('footer .primary')).toBeEnabled();
        if (i === 0) {
          await expect(sheet.getByText(/Paired with Office computer/)).toBeVisible();
          await page.keyboard.press('Shift+Tab');
          await expect(sheet.locator('footer .primary')).toBeFocused();
          await page.keyboard.press('Tab');
          await expect.poll(() => sheet.evaluate(el => el.contains(document.activeElement))).toBe(true);
        }
        if (i === 1) await expect(sheet.getByText('Office computer · Busy')).toBeVisible();
        if (i === 3) {
          await expect(sheet.locator('video')).toHaveCount(3);
          await expect(sheet.getByRole('radio', { name: /Talking head/ })).toBeChecked();
          await expect(sheet.locator('video').first()).toHaveJSProperty('paused', true);
        }
        if (i === 5) {
          for (const plugin of ['Cinetic', 'HyperFrames', 'Bloodshot']) {
            await expect(sheet.getByRole('checkbox', { name: plugin })).toBeDisabled();
          }
          await expect(sheet.getByRole('img', { name: 'Bloodshot', exact: true })).toBeVisible();
          await expect(sheet.getByText('Bloodshot', { exact: true })).toHaveCount(0);
        }
        if (i === 7) {
          await expect(sheet.locator('video[aria-label="Finished example"]')).toBeVisible();
          await enter(page, sheet.locator('.video summary'));
          await expect(sheet.getByText('Example only')).toBeVisible();
          await expect(sheet.locator('.video summary')).toBeInViewport({ ratio: 1 });
          await expect(button('Test again')).toBeInViewport({ ratio: 1 });
          await shot('08-checks');
          await enter(page, button('Finish setup'));
          break;
        }
        const file = '0' + (i + 1) + '-' + label;
        await shot(file + '-paired');
        await enter(page, button('Change'));
        await expect(button('Hide choices')).toBeVisible();
        await expect(heading).toBeFocused();
        await shot(file + '-change');
        await page.keyboard.press('Escape');
        await expect(button('Change')).toBeVisible();
        await enter(page, i ? sheet.locator('footer .primary') : button('Step by step'));
      }
      await expect(sheet).toBeHidden();
      await page.reload();
      await expect(page.getByText('Open the example', { exact: true }).first()).toBeVisible();
      await expect(sheet).toBeHidden();
      expect(unexpected).toEqual([]);
      expect(errors).toEqual([]);
    } finally { server.stop(); }
  });

  test('one press opens a movie, keeps the draft and starts a new recording at ' + width, async ({ page }) => {
    const server = await startMock(['--empty', '--first-setup']);
    try {
      const unexpected = await offline(page, server.url);
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await page.goto(server.url);
      const sheet = page.getByRole('dialog', { name: 'Set up Rushes' });
      await enter(page, sheet.getByRole('button', { name: 'Set up everything suggested' }));
      await expect(sheet.locator('video[aria-label="Finished example"]')).toBeVisible();
      await page.keyboard.press('Escape');
      await expect(sheet).toBeHidden();
      await page.reload();
      await enter(page, page.getByRole('link', { name: 'Finish setup' }));
      await expect(sheet.getByRole('heading', { name: /Step 8 of 8/ })).toBeFocused();
      const picker = page.waitForEvent('filechooser');
      await enter(page, sheet.getByRole('button', { name: 'Choose a video' }));
      await (await picker).setFiles('../examples/sample-take/take.mp4');
      await expect(sheet).toBeHidden();
      await expect(page).toHaveURL(/#\/new\//);
      expect(unexpected).toEqual([]);
    } finally { server.stop(); }
  });
}

test('a long list of checks opens at its first row and scrolls clear of the footer', async ({ page }) => {
  const server = await startMock(['--empty', '--first-setup']);
  try {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.route('**/api/setup/movie', async route => {
      const response = await route.fetch();
      const json = await response.json();
      if (json.data.rows) json.data.rows = Array(10).fill(json.data.rows).flat();
      await route.fulfill({ response, json });
    });
    await page.goto(server.url + '#/setup/video');
    const video = page.getByTestId('first-video');
    await expect(video.locator('video[aria-label="Finished example"]')).toBeVisible();
    await video.locator('summary').click();
    await expect(video.locator('.result').first()).toBeInViewport({ ratio: 1 });
    const last = video.getByRole('button', { name: 'Test again' });
    await expect(last).not.toBeInViewport();
    await page.keyboard.press('End');
    await expect(last).toBeInViewport({ ratio: 1 });
  } finally { server.stop(); }
});

test('a returning editor sees Projects and can repair one step without losing the caller', async ({ page }) => {
  const server = await startMock(['--first-setup']);
  try {
    await page.goto(server.url + '#/settings/advanced');
    const sheet = page.getByRole('dialog', { name: 'Set up Rushes' });
    const reopen = page.getByRole('link', { name: 'Run setup again' });
    await expect(reopen).toBeVisible();
    await expect(sheet).toBeHidden();
    await enter(page, reopen);
    await enter(page, sheet.getByRole('button', { name: 'Skip for now' }));
    await expect(reopen).toBeFocused();
    await page.evaluate(() => { location.hash = '#/setup/models'; });
    await expect(sheet.getByRole('heading', { name: /Step 5 of 8/ })).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(sheet.getByRole('button', { name: 'Change', exact: true })).toBeVisible();
    await enter(page, sheet.getByRole('button', { name: 'Back', exact: true }));
    await expect(sheet.getByRole('heading', { name: /Step 4 of 8/ })).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(reopen).toBeFocused();
  } finally { server.stop(); }
});

test('a failed save stays open, a dropped recording waits for the owner and Escape leaves the caller intact', async ({ page }) => {
  const server = await startMock(['--empty', '--first-setup']);
  try {
    await offline(page, server.url);
    let failed = false;
    let creates = 0;
    await page.route('**/api/setup', async route => {
      if (route.request().method() !== 'POST' || failed) return route.fallback();
      failed = true;
      return route.fulfill({ status: 409, json: { ok: false, error: { kind: 'locked', message: 'Review the newer choices.' } } });
    });
    page.on('request', r => { if (r.method() === 'POST' && new URL(r.url()).pathname.endsWith('/api/takes')) creates++; });
    await page.goto(server.url);
    const sheet = page.getByRole('dialog', { name: 'Set up Rushes' });
    await enter(page, sheet.getByRole('button', { name: 'Step by step' }));
    await expect(sheet.getByText(/Setup changed in another window/)).toBeVisible();
    await expect(sheet.getByRole('heading', { name: /Step 1 of 8/ })).toBeVisible();
    const dataTransfer = await page.evaluateHandle(() => {
      const transfer = new DataTransfer();
      transfer.items.add(new File(['recording'], 'recording.mp4', { type: 'video/mp4' }));
      return transfer;
    });
    await sheet.dispatchEvent('drop', { dataTransfer });
    await expect(sheet.getByText(/Waiting here until you open/)).toBeVisible();
    await enter(page, sheet.getByRole('button', { name: 'Set up everything suggested' }));
    await expect(sheet.locator('video[aria-label="Finished example"]')).toBeVisible();
    expect(creates).toBe(0);
    await enter(page, sheet.getByRole('button', { name: 'Open recording' }));
    await expect(page).toHaveURL(/#\/new\/recording/);
  } finally { server.stop(); }
});

test('a new installation needs an explicit choice after reading the report', async ({ page }) => {
  const server = await startMock(['--empty', '--first-setup', '--reports']);
  try {
    await page.goto(server.url + '#/setup/privacy');
    const sheet = page.getByRole('dialog', { name: 'Set up Rushes' });
    const reports = sheet.getByRole('switch', { name: 'Send anonymous usage reports' });
    await expect(reports).toBeDisabled();
    await expect(reports).toHaveAttribute('aria-checked', 'false');
    await enter(page, sheet.getByRole('button', { name: 'Show exactly what' }));
    await expect(reports).toBeEnabled();
    await expect(reports).toHaveAttribute('aria-checked', 'false');
    await enter(page, sheet.getByRole('button', { name: 'Save and test' }));
    await expect(sheet.getByRole('heading', { name: /Step 8 of 8/ })).toBeVisible();
    const report = await page.evaluate(async () => (await (await fetch('api/telemetry')).json()).data);
    expect(report).toMatchObject({ sending: false, enabled: false, id: null });
  } finally { server.stop(); }
});

test('offline example opens the bundled recording without asking for the online interview', async ({ page }) => {
  const server = await startMock(['--empty', '--first-setup']);
  try {
    const unexpected = await offline(page, server.url);
    const example: unknown[] = [];
    page.on('request', req => {
      if (req.method() === 'POST' && new URL(req.url()).pathname.endsWith('/api/takes/example')) example.push(req.postDataJSON());
    });
    await page.goto(server.url);
    const sheet = page.getByRole('dialog', { name: 'Set up Rushes' });
    await enter(page, sheet.getByRole('button', { name: 'Set up everything suggested' }));
    await expect(sheet.locator('video[aria-label="Finished example"]')).toBeVisible();
    await enter(page, sheet.getByRole('button', { name: 'Try the example project' }));
    await expect(page).toHaveURL(/#\/new\/sample-take/);
    expect(example).toEqual([{}]);
    expect(unexpected).toEqual([]);
  } finally { server.stop(); }
});

test('Enter continues from the title, Escape saves a draft, and checking never installs an update', async ({ page }) => {
  const server = await startMock(['--empty', '--first-setup']);
  try {
    const preferences: unknown[] = [];
    page.on('request', req => {
      if (req.method() === 'POST' && new URL(req.url()).pathname === '/api/updates') preferences.push(req.postDataJSON());
    });
    await page.goto(server.url);
    const sheet = page.getByRole('dialog', { name: 'Set up Rushes' });
    await expect(sheet.locator('h2')).toBeFocused();
    await expect(sheet.locator('footer .primary')).toBeEnabled();
    await page.keyboard.press('Enter');
    await expect(sheet.getByRole('heading', { name: /Step 2 of 8/ })).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(sheet.getByRole('heading', { name: /Step 3 of 8/ })).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(sheet).toBeHidden();
    expect(preferences).toEqual([]);
    await page.getByRole('link', { name: 'Finish setup' }).click();
    await expect(sheet.getByRole('heading', { name: /Step 3 of 8/ })).toBeFocused();
    await sheet.getByRole('button', { name: /Updates & privacy/ }).click();
    const auto = sheet.getByRole('switch', { name: 'Check for updates automatically' });
    await expect(auto).toHaveAttribute('aria-checked', 'true');
    await auto.click();
    await expect(auto).toHaveAttribute('aria-checked', 'false');
    await auto.click();
    await sheet.getByRole('button', { name: 'Save and test' }).click();
    await expect(sheet.getByRole('heading', { name: /Step 8 of 8/ })).toBeFocused();
    expect(preferences).toEqual([{ auto: true }]);
    await page.keyboard.press('Enter');
    await expect(sheet).toBeHidden();
  } finally { server.stop(); }
});

test('taste previews play silently, pause together and stay inside the comparison', async ({ page }) => {
  const server = await startMock(['--empty', '--first-setup']);
  try {
    await page.emulateMedia({ reducedMotion: 'no-preference', colorScheme: 'light' });
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(server.url);
    const sheet = page.getByRole('dialog', { name: 'Set up Rushes' });
    await expect(sheet).toHaveCSS('color-scheme', 'dark');
    await sheet.getByRole('button', { name: /Your taste/ }).click();
    await expect(sheet.locator('.page')).toHaveCSS('animation-duration', '0.24s');
    const previews = sheet.locator('video');
    await expect(previews).toHaveCount(3);
    await expect.poll(() => previews.evaluateAll(all => all.every(v => v instanceof HTMLVideoElement && !v.paused && v.muted && v.currentTime > 1))).toBe(true);
    await expect(sheet.getByRole('button', { name: 'Pause previews' })).toBeInViewport();
    await sheet.getByRole('button', { name: 'Pause previews' }).click();
    await expect.poll(() => previews.evaluateAll(all => all.every(v => v instanceof HTMLVideoElement && v.paused))).toBe(true);
    await sheet.getByText('Screen tutorial', { exact: false }).first().click();
    await expect(sheet.getByRole('radio', { name: /Screen tutorial/ })).toBeChecked();
    await expect(sheet.getByText(/Footage: NASA/)).toHaveCount(0);
  } finally { server.stop(); }
});
