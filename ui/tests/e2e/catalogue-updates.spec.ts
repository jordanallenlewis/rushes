import { expect, test, type Page } from '@playwright/test';
import type { Catalogue, CatalogueItem } from '../../src/lib/updateModel';

test.use({ launchOptions: { args: ['--disable-gpu', '--disable-software-rasterizer'] } });
const envelope = (data: unknown) => ({ json: { ok: true, data } });
const initial = 'a'.repeat(64);
const changed = 'b'.repeat(64);
const item: CatalogueItem = { id: 'graphics/cinetic', kind: 'plugin', name: 'Cinetic', installed: '3.0.0', version: '3.1.0',
  notes: 'Fixes dark edges on titles.', reason: '', download_bytes: 50e6, previous: null, update: true, pinned: false, later: false };
const group = (page: Page, name: string) => page.getByRole('group', { name });

test('a quiet notice leads to Updates, with later, pin, update all and undo on one job', async ({ page }) => {
  const list: Catalogue = { owner: true, revision: initial, checked: Math.floor(Date.now() / 1000), attempted: null, why: null, items: [
    { ...item }, { ...item, id: 'words', kind: 'model', name: 'Word timing' },
    { ...item, id: 'node', kind: 'tool', name: 'Node', update: false, reason: 'This copy is managed elsewhere.' },
  ] };
  const jobs: unknown[] = [];
  let state = 'running';
  await page.route('**/api/updates/catalogue', r => {
    if (r.request().method() === 'GET') return r.fulfill(envelope(list));
    const choice = r.request().postDataJSON();
    const row = list.items.find(o => o.id === choice.id)!;
    if (['keep', 'later', 'resume'].includes(choice.action)) {
      expect(Object.keys(choice).sort()).toEqual(['action', 'id']);
      row.pinned = choice.action === 'keep';
      row.later = choice.action === 'later';
      list.revision = changed;
      return r.fulfill(envelope(list));
    }
    jobs.push(choice);
    if (choice.action === 'undo') Object.assign(row, { installed: row.previous, previous: null, update: true });
    return r.fulfill(envelope({ run_id: 'updates', state, take: 'setup', profile: 'tools', catalogue: choice }));
  });
  await page.route('**/api/runs/updates', r => r.fulfill(envelope({ run_id: 'updates', state })));
  await page.goto('#/');
  await expect(page.locator('.sidebar').getByTestId('version')).toContainText('Updates available');
  await expect(page.locator('.notice')).toHaveCount(0);
  await page.getByRole('button', { name: /Notices, 1 new/ }).click();
  await page.getByRole('button', { name: 'View updates' }).press('Enter');
  await expect(page).toHaveURL(/#\/settings\/updates$/);
  await expect(page.getByText(/2 updates available/)).toBeVisible();
  await expect(group(page, 'Node').getByRole('button')).toHaveCount(0);
  await group(page, 'Word timing').getByRole('button', { name: 'Later' }).click();
  await expect(page.getByText(/1 update available/)).toBeVisible();
  await group(page, 'Cinetic').getByRole('button', { name: 'Keep this version' }).click();
  await expect(page.getByRole('button', { name: 'Update all' })).toHaveCount(0);
  await group(page, 'Cinetic').getByRole('button', { name: 'Show updates' }).click();
  await page.getByRole('button', { name: 'Update all' }).click();
  const bar = page.getByRole('progressbar', { name: 'Updates' });
  await expect(bar).toBeVisible();
  await expect(group(page, 'Cinetic').getByRole('button', { name: 'Update' })).toBeDisabled();
  const settings = page.getByRole('navigation', { name: 'Settings' });
  await settings.getByRole('link', { name: 'Models' }).click();
  await settings.getByRole('link', { name: 'Updates' }).click();
  await expect(bar).toBeVisible();
  Object.assign(list.items[0], { installed: item.version, previous: item.installed, update: false });
  const installed = list.revision = 'c'.repeat(64);
  state = 'done';
  await group(page, 'Cinetic').getByRole('button', { name: 'Undo update' }).click();
  await expect(group(page, 'Cinetic').getByRole('button', { name: 'Update' })).toBeVisible();
  expect(jobs).toEqual([{ id: 'all', action: 'update', revision: changed }, { id: item.id, action: 'undo', revision: installed }]);
});

test('a failed single update keeps the version and explains the rollback', async ({ page }) => {
  const list = { owner: true, revision: initial, checked: null, attempted: null, why: '', items: [{ ...item }] };
  const why = 'The title came out blank. Rushes restored Cinetic 3.0.0.';
  await page.route('**/api/updates/catalogue', r => {
    if (r.request().method() === 'GET') return r.fulfill(envelope(list));
    expect(r.request().postDataJSON()).toEqual({ id: item.id, action: 'update', revision: initial });
    Object.assign(list.items[0], { update: false, reason: 'This version did not pass its test.' });
    return r.fulfill(envelope({ run_id: 'one', state: 'failed', envelope: { error: { message: why } } }));
  });
  await page.goto('#/settings/updates');
  await group(page, 'Cinetic').getByRole('button', { name: 'Update' }).click();
  await expect(page.locator('p[role=status]', { hasText: why })).toBeVisible();
  await expect(group(page, 'Cinetic')).toContainText('3.0.0');
  await expect(group(page, 'Cinetic').getByRole('button')).toHaveCount(0);
});

test('offline requests use the visible list and a changed list waits for fresh consent', async ({ page }) => {
  await page.addInitScript(() => Object.defineProperty(navigator, 'onLine', { value: false }));
  const list = { owner: true, revision: initial, checked: null, attempted: null, why: null, items: [{ ...item }] };
  const requests: unknown[] = [];
  const message = 'The list changed. Review the versions in Settings, Updates.';
  await page.route('**/api/updates/catalogue', r => {
    if (r.request().method() === 'GET') return r.fulfill(envelope(list));
    requests.push(r.request().postDataJSON());
    list.revision = changed;
    list.items[0].version = '3.2.0';
    return r.fulfill({ status: 409, json: { ok: false, error: { kind: 'usage', message } } });
  });
  await page.goto('#/settings/updates');
  await expect(group(page, 'Cinetic')).toContainText('3.1.0');
  await group(page, 'Cinetic').getByRole('button', { name: 'Update' }).click();
  await expect(page.getByText(message)).toBeVisible();
  await expect(group(page, 'Cinetic')).toContainText('3.2.0');
  expect(requests).toEqual([{ id: item.id, action: 'update', revision: initial, offline: true }]);
});

test('plugin updates open the shared list and long versions remain readable', async ({ page }) => {
  const revision = 'a13fc12b'.repeat(8);
  await page.route('**/api/plugins', r => r.fulfill(envelope({ owner: true, plugins: [{
    id: item.id, name: item.name, version: item.installed, description: 'Animate a title.', licence: 'MIT',
    sample: false, state: 'ready', ready: true, installed_bytes: 100e6, dependencies: [], systems: ['linux-x64'],
  }] })));
  await page.route('**/api/updates/catalogue', r => r.fulfill(envelope({
    owner: true, revision: initial, checked: null, attempted: null, why: null, items: [
      item, { ...item, id: 'speech/small', kind: 'model', name: 'Speech', installed: revision, version: revision, update: false },
    ],
  })));
  await page.goto('#/settings/plugins');
  await page.getByRole('link', { name: 'Update to 3.1.0' }).press('Enter');
  await expect(page).toHaveURL(/#\/settings\/updates$/);
  const speech = group(page, 'Speech');
  await expect(speech.getByText(revision.slice(0, 12), { exact: true })).toBeVisible();
  await speech.getByText('Full versions').press('Enter');
  await expect(speech.getByText(revision)).toBeVisible();
});
