import { expect, startMock, test } from './mock';

test.use({ mock: ['--empty', '--first-setup'], launchOptions: { args: ['--disable-gpu', '--disable-software-rasterizer'] } });

test('setup plays each local plugin example silently, only while visible', async ({ page }) => {
  await page.goto('#/setup');
  const extras = page.getByRole('button', { name: /6\. Extras/ });
  await extras.click();
  const movies = page.locator('[data-plugin] video');
  await expect.poll(() => movies.evaluateAll(videos => videos.flatMap(v =>
    v instanceof HTMLVideoElement && v.muted && !v.paused && v.currentTime > 0 && v.loop
      ? [new URL(v.currentSrc).pathname.split('/').pop()] : [],
  ).sort())).toEqual(['bloodshot.webm', 'cinetic.webm', 'hyperframes.webm']);

  await page.emulateMedia({ reducedMotion: 'reduce' });
  await expect.poll(() => movies.evaluateAll(videos => videos.every(v => v instanceof HTMLVideoElement && v.paused))).toBe(true);
  await page.reload();
  await extras.click();
  const first = page.locator('[data-plugin="graphics/cinetic"] video');
  await expect(first).toHaveJSProperty('paused', true);
  await expect(first).toHaveAttribute('poster', /cinetic\.webp/);
  await page.getByRole('button', { name: 'Play examples' }).press('Enter');
  await expect(first).toHaveJSProperty('paused', false);
  await page.getByRole('button', { name: 'Pause examples' }).press('Space');
  await expect(first).toHaveJSProperty('paused', true);
  await page.emulateMedia({ reducedMotion: 'no-preference' });
  await page.setViewportSize({ width: 390, height: 600 });
  const last = page.locator('[data-plugin="graphics/bloodshot"] video');
  await last.scrollIntoViewIfNeeded();
  await expect(last).toHaveJSProperty('paused', true);
  await page.getByRole('button', { name: 'Play examples' }).click();
  await last.scrollIntoViewIfNeeded();
  await expect(last).toHaveJSProperty('paused', false);
  await first.scrollIntoViewIfNeeded();
  await expect(last).toHaveJSProperty('paused', true);
  await expect(first).toHaveJSProperty('paused', false);
});

for (const quick of [true, false]) {
  test(quick ? 'one press checks the suggested plugins, skipping a failed download'
    : 'Extras preserves the unticked plugin and its download is never requested', async ({ page }) => {
    const server = await startMock(['--empty', '--first-setup', '--no-local-models']);
    try {
      const requested: string[] = [];
      const tested: string[][] = [];
      const ids = ['graphics/cinetic', 'graphics/hyperframes', 'graphics/bloodshot'];
      const subset = [ids[0], ids[2]];
      await page.route('**/api/plugins', route => {
        if (route.request().method() === 'GET') return route.continue();
        const body = route.request().postDataJSON();
        expect(body).toEqual({ action: 'install', id: body.id });
        requested.push(body.id);
        if (body.id === ids[1]) return route.fulfill({ status: 503, json: {
          ok: false, error: { kind: 'network', message: 'A download failed.' },
        } });
        return route.continue();
      });
      page.on('request', r => {
        if (r.method() === 'POST' && new URL(r.url()).pathname === '/api/setup/movie' && !r.postDataJSON().release) {
          tested.push(r.postDataJSON().features);
        }
      });
      await page.goto(server.url);
      const sheet = page.getByRole('dialog', { name: 'Set up Rushes' });
      const extras = sheet.getByRole('button', { name: /6\. Extras/ });
      const target = sheet.getByRole('checkbox', { name: 'HyperFrames' });
      await expect(sheet.getByText('301 MB to download')).toBeVisible();
      await expect(sheet.getByRole('checkbox', { checked: true })).toHaveCount(3);
      await expect(sheet.locator('img[data-product][alt=""]')).toHaveCount(2);
      await expect(sheet.locator('img[data-product="graphics/bloodshot"]')).toHaveCount(0);
      await expect(sheet.getByText('Bloodshot', { exact: true })).toBeVisible();
      expect(requested).toEqual([]);
      if (quick) {
        await sheet.getByRole('button', { name: 'Set up everything suggested' }).click();
        await expect(sheet.getByText(/Unavailable for now · HyperFrames/)).toBeVisible();
      } else {
        await extras.click();
        for (const width of [390, 1440, 1920]) {
          await page.setViewportSize({ width, height: 900 });
          await expect(sheet.getByRole('img', { name: 'Bloodshot', exact: true })).toHaveCSS('height', '30px');
          expect(await sheet.locator('.label-row').evaluateAll(rows =>
            rows.length === 3 && rows.every(r => r.scrollWidth <= r.clientWidth))).toBe(true);
        }
        await expect(target).toBeChecked();
        await target.press('Space');
        await expect(sheet.getByText('51 MB to download')).toBeVisible();
        await sheet.getByRole('button', { name: 'Install and continue' }).click();
        await sheet.getByRole('button', { name: 'Save and test' }).click();
      }
      await expect(sheet.locator('video[aria-label="Finished example"]')).toBeVisible();
      expect(requested).toEqual(quick ? ids : subset);
      expect(tested).toEqual([subset]);
      if (!quick) {
        await page.reload();
        await extras.click();
        await expect(target).not.toBeChecked();
        await expect(sheet.getByText('No download needed')).toBeVisible();
        expect(requested).toEqual(subset);
      }
    } finally { server.stop(); }
  });
}

test('accepting Extras waits for a manual install and requests only the remaining plugins', async ({ page }) => {
  const server = await startMock(['--empty', '--first-setup', '--no-local-models']);
  try {
    const requested: string[] = [];
    const job = { run_id: 'manual', take: 'setup', profile: 'tools', state: 'running' };
    await page.route('**/api/plugins', async route => {
      if (route.request().method() === 'GET') return route.continue();
      const { id } = route.request().postDataJSON();
      requested.push(id);
      if (id !== 'graphics/cinetic') return route.continue();
      await route.fetch(); // Mark it installed in the inventory, but keep the installer occupied.
      return route.fulfill({ status: 202, json: { ok: true, data: job } });
    });
    await page.route('**/api/runs/manual', route => route.fulfill({ json: { ok: true, data: job } }));
    await page.goto(server.url + '#/setup/extras');
    const sheet = page.getByRole('dialog', { name: 'Set up Rushes' });
    const accept = sheet.getByRole('button', { name: 'Install and continue' });
    await expect(accept).toBeEnabled();
    await sheet.getByRole('region', { name: 'Cinetic' }).getByRole('button', { name: 'Install', exact: true }).click();
    await expect(accept).toBeDisabled();
    await expect(sheet.getByRole('button', { name: 'Skip for now' })).toBeEnabled();
    job.state = 'done';
    await expect(sheet.getByText('251 MB', { exact: true })).toBeVisible();
    await accept.click();
    await sheet.getByRole('button', { name: 'Save and test' }).click();
    await expect(sheet.locator('video[aria-label="Finished example"]')).toBeVisible();
    expect(requested).toEqual(['graphics/cinetic', 'graphics/hyperframes', 'graphics/bloodshot']);
  } finally { server.stop(); }
});

test('a failed inventory check preserves earlier plugin choices and still plays the first edit', async ({ page }) => {
  const server = await startMock(['--empty', '--first-setup', '--no-local-models']);
  try {
    const url = new URL('api/setup', server.url).href;
    const features = ['graphics/cinetic'];
    const saved = await page.request.post(url, {
      headers: { Authorization: 'Bearer e2e' }, data: { revision: 0, step: 'language', choices: { extras: 'saved' }, features },
    });
    expect(saved.ok()).toBe(true);
    await page.route('**/api/plugins', route => route.abort());
    await page.goto(server.url);
    const sheet = page.getByRole('dialog', { name: 'Set up Rushes' });
    await expect(sheet.getByText(/couldn’t check plugins/)).toBeVisible();
    await sheet.getByRole('button', { name: 'Set up everything suggested' }).click();
    await expect(sheet.locator('video[aria-label="Finished example"]')).toBeVisible();
    const journal = (await (await page.request.get(url)).json()).data;
    expect(journal.features).toEqual(features);
    expect(journal.choices.extras.revision).toBe(1);
  } finally { server.stop(); }
});
