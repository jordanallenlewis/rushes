import { expect, test, type Page } from '@playwright/test';
import { resolve } from 'node:path';
test.use({ launchOptions: { args: ['--disable-gpu', '--disable-software-rasterizer'] } });

// Only installation is simulated. The player gets the same offline files that ship in the wheel.
const plugin = {
  id: 'graphics/cinetic', name: 'Cinetic', version: '3.0.0', description: 'Animate your title between waves of light.',
  licence: 'MIT', systems: ['linux-x64'], mem_gb: 0.5, temp_bytes: 250e6, shared: ['FFmpeg', 'Python'], dependencies: ['Python'],
  download_bytes: 50e6, installed_estimate_bytes: 100e6, sample: true, state: 'install', installable: true,
};
const envelope = (data: unknown) => ({ json: { ok: true, data } });
const row = (page: Page) => page.getByRole('region', { name: 'Cinetic' });
test.beforeEach(async ({ page }) => {
  await page.route('**/api/plugins/samples/*', r => {
    const file = new URL(r.request().url()).pathname.split('/').at(-1)!;
    expect(file).toMatch(/^(cinetic|hyperframes|bloodshot)\.web[mp]$/);
    return r.fulfill({ path: resolve('../src/rushes/data/plugin-samples', file), contentType: file.endsWith('webm') ? 'video/webm' : 'image/webp' });
  });
});

test('three examples play muted, identify an earlier version, share a single control and respect reduced motion', async ({ page }) => {
  await page.route('**/api/plugins', r => r.fulfill(envelope({ owner: false, plugins: [
    plugin, { ...plugin, id: 'graphics/hyperframes', name: 'HyperFrames', description: 'Time your words to speech over a moonlit landscape.' },
    { ...plugin, id: 'graphics/bloodshot', name: 'Bloodshot', version: '0.1.1', sample_version: '0.1.0', description: 'Add a 3D planet with orbiting rings and satellites.' },
  ] })));
  await page.goto('#/settings/plugins');
  for (const name of ['Cinetic', 'HyperFrames', 'Bloodshot']) {
    const logo = page.getByRole('region', { name }).locator(`img[data-product="graphics/${name.toLowerCase()}"]`);
    await expect(logo).toHaveAttribute('alt', name === 'Bloodshot' ? name : '');
    await expect(page.getByRole('heading', { name, exact: true })).toBeVisible();
    await expect.poll(() => logo.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBeGreaterThan(0);
  }
  const movie = row(page).locator('video');
  await expect.poll(() => page.locator('[data-plugin] video').evaluateAll(videos =>
    videos.filter(v => v instanceof HTMLVideoElement && v.muted && !v.paused && v.currentTime > 0 && v.loop).length,
  )).toBe(3);
  await expect(page.getByText('Example made with Bloodshot 0.1.0.')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Install' })).toHaveCount(0);
  await page.getByRole('button', { name: 'Pause examples' }).press('Enter');
  await expect(movie).toHaveJSProperty('paused', true);
  await expect(page.locator('[data-plugin] button')).toHaveCount(0);
  await expect.poll(() => page.locator('[data-plugin] video').evaluateAll(videos =>
    videos.every(v => v instanceof HTMLVideoElement && v.paused))).toBe(true);
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.reload();
  await expect(movie).toHaveAttribute('poster', /cinetic\.webp/);
  await expect(movie).toHaveAccessibleName(plugin.description);
  await expect(movie).toHaveJSProperty('paused', true);
  await page.getByRole('button', { name: 'Play examples' }).press('Enter');
  await expect(movie).toHaveJSProperty('paused', false);
});

test('the selected installation follows the editor to Hardware and back, with one job and approval before removal', async ({ page }) => {
  const job = { run_id: 'install-one', take: 'setup', profile: 'tools', plugin: { id: plugin.id, action: 'install' } };
  let state = 'running';
  const changes: unknown[] = [];
  await page.route('**/api/plugins', async r => {
    if (r.request().method() === 'POST') {
      const body = r.request().postDataJSON();
      changes.push(body);
      if (body.action === 'remove') state = 'removed';
      return r.fulfill(envelope({ ...job, state }));
    }
    const ready = state === 'done';
    await r.fulfill(envelope({ owner: true, plugins: [
      { ...plugin, ready, state: ready ? 'ready' : 'install', managed: ready, installable: !ready, installed_bytes: ready ? 30e6 : 0, projects: ['Demo'] },
    ] }));
  });
  await page.route('**/api/runs/install-one', r => r.fulfill(envelope({ ...job, state })));
  await page.route('**/api/runs/install-one/pause', r => r.fulfill(envelope({ ...job, state: state = 'paused' })));
  await page.route('**/api/runs/install-one/resume', r => r.fulfill(envelope({ ...job, state: state = 'done' })));
  await page.goto('#/settings/models');
  await page.getByRole('link', { name: 'Open Plugins' }).click();
  await row(page).getByRole('button', { name: 'Install' }).press('Enter');
  const bar = page.getByRole('progressbar', { name: 'Cinetic' });
  await expect(bar).toBeVisible();
  await page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Hardware' }).click();
  await expect(bar).toBeVisible();
  await page.getByRole('link', { name: 'Open Plugins' }).click();
  await page.getByRole('button', { name: 'Pause', exact: true }).click();
  await page.getByRole('button', { name: 'Resume', exact: true }).click();
  await expect(row(page).getByText('Ready')).toBeVisible();
  await row(page).getByRole('button', { name: 'Remove' }).click();
  const confirm = page.getByRole('alertdialog');
  await expect(confirm).toContainText('30 MB');
  await expect(confirm).toContainText('Demo');
  await expect(confirm).toContainText('FFmpeg');
  await page.keyboard.press('Escape');
  expect(changes).toEqual([job.plugin]);
  await row(page).getByRole('button', { name: 'Remove' }).click();
  await confirm.getByRole('button', { name: 'Remove plugin' }).click();
  await expect(row(page).getByRole('button', { name: 'Install' })).toBeVisible();
  expect(changes).toEqual([job.plugin, { id: plugin.id, action: 'remove' }]);
});

test('the owner can bring a hidden suggestion back for future videos', async ({ page }) => {
  let hidden = true;
  await page.route('**/api/plugins', r => {
    if (r.request().method() === 'POST') {
      expect(r.request().postDataJSON()).toEqual({ id: plugin.id, action: 'reset' });
      hidden = false;
      return r.fulfill(envelope({}));
    }
    return r.fulfill(envelope({ owner: true, plugins: [{ ...plugin, hidden }] }));
  });
  await page.goto('#/settings/plugins');
  const show = row(page).getByRole('button', { name: 'Suggest Cinetic again' });
  await show.click();
  await expect(show).toHaveCount(0);
  expect(hidden).toBe(false);
});
