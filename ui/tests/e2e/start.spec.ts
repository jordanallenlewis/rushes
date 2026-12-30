// From an empty start to a storyboard in two clicks (#1149). The mock stands in for `rushes serve`: a computer without
// projects and without the speech model, where a storyboard can be made (`--empty --board --speech ...`).
import { execFileSync, spawnSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { expect, test as base, type Page } from '@playwright/test';
import { startMock } from './mock';
import { faint } from './util';

const TAKE = join(process.cwd(), '..', 'examples', 'sample-take', 'take.mp4');
/** A server of its own for every test: each begins with an empty Home. */
const test = base.extend<{ flags: string[]; server: { url: string } }>({
  flags: [[], { option: true }],
  server: async ({ flags }, use) => { const s = await startMock(['--empty', '--board', '--speed', '30', ...flags]); await use(s); s.stop(); },
  baseURL: async ({ server }, use) => use(server.url),
});
test.describe.configure({ mode: 'parallel' }); // nothing is shared but the files below
let dir = '';
test.beforeAll(() => {
  dir = mkdtempSync(join(tmpdir(), 'start-'));
  writeFileSync(join(dir, 'long day.mp4'), Buffer.alloc(3_000_000, 1));
  writeFileSync(join(dir, 'big day.mp4'), Buffer.alloc(40_000_000, 1));
  writeFileSync(join(dir, 'notes.pdf'), 'x');
  mkdirSync(join(dir, 'other'));
});
test.afterAll(() => rmSync(dir, { recursive: true, force: true }));

const choose = (page: Page, file: string | string[]) => page.getByLabel('Video files').setInputFiles(file);
const make = (page: Page) => page.getByRole('button', { name: 'Make storyboard' });
const fits = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth);
const white = (page: Page) => page.locator('.btn.primary:visible').count();

for (const [w, h] of [[1920, 1080], [1280, 800], [390, 844]]) {
  test(`from an empty Home to a storyboard in two clicks, ${w} wide`, async ({ page }) => {
    await page.setViewportSize({ width: w, height: h });
    await page.goto('');
    let clicks = 0;
    const click = async (name: string) => { clicks++; await page.getByRole('button', { name }).click(); };
    const picker = page.waitForEvent('filechooser');
    await page.getByRole('button', { name: 'Choose a video' }).click(); // choosing the file; the two clicks count from here
    await (await picker).setFiles(TAKE);
    await expect(page.getByLabel('Project name')).toHaveValue('take');
    await expect(make(page)).toHaveAttribute('aria-disabled', 'false');
    expect(await fits(page)).toBe(true);
    await click('Make storyboard');
    await expect(page).toHaveURL(/#\/take\/take\/talking-head\/storyboard$/);
    await expect(page.getByRole('button', { name: 'Approve and build' })).toBeVisible();
    await expect(page.getByLabel('Title of the video')).toBeVisible();
    expect(clicks).toBeLessThanOrEqual(2);
    expect(await fits(page)).toBe(true);
  });
}

test('the first screen is a drop zone and nothing else', async ({ page }) => {
  await page.goto('');
  await expect(page.getByRole('heading', { name: 'Drop a video here' })).toBeVisible();
  await expect(page).toHaveURL(/:\d+\/(\?t=e2e)?(#\/?)?$/);
  await expect(page.getByRole('dialog')).toHaveCount(0);
  const text = await page.locator('main').innerText();
  expect(text).not.toMatch(/GPU|CPU|graphics|hardware|model|download|\.onnx|\.bin|rushes run|fix before|--/i);
  expect(await white(page)).toBe(1);
  const red = await page.locator('main *').evaluateAll((all) => { const danger = getComputedStyle(document.documentElement).getPropertyValue('--c-danger').trim(); const probe = document.createElement('i'); probe.style.color = danger; document.body.append(probe); const c = getComputedStyle(probe).color; probe.remove(); return all.filter((e) => getComputedStyle(e).color === c).length; });
  expect(red).toBe(0);
});

test('the example waits for a click, shows progress and can be cancelled and opened again', async ({ page }) => {
  const requests: string[] = [];
  let stop!: () => void;
  const stopped = new Promise<void>((resolve) => { stop = resolve; });
  await page.route('**/api/takes/example', async (route) => {
    const action = route.request().postDataJSON().interview;
    requests.push(action);
    if (action === 'progress') return route.fulfill({ json: { ok: true, data: { done: 5_000_000, total: 10_000_000 } } });
    if (action === 'cancel') stop();
    else if (!requests.includes('cancel')) await stopped;
    else {
      // The second try returns a project from the mock without fetching any footage.
      const response = await route.fetch({ url: new URL('/api/takes', route.request().url()).href, postData: { file: 'Example interview.mp4' } });
      return route.fulfill({ response });
    }
    await route.fulfill({ json: { ok: true, data: { cancelled: true } } });
  });
  await page.goto('');
  const open = page.getByRole('button', { name: 'Open the example' });
  await expect(open).toBeVisible();
  expect(requests).toEqual([]);
  await open.click();
  await expect(page.getByRole('progressbar', { name: /interview/ })).toHaveJSProperty('position', 0.5);
  await page.getByRole('button', { name: 'Cancel download' }).click();
  await expect(open).toBeEnabled();
  expect(requests.filter((x) => x !== 'progress')).toEqual(['start', 'cancel']);
  await open.click();
  await expect(page.getByLabel('Project name')).toHaveValue('Example interview');
});

test('the built-in example explains why it opened, and the list still offers the interview', async ({ page }) => {
  await page.goto('');
  await page.getByRole('button', { name: 'Open the example' }).click();
  await expect(page).toHaveURL(/#\/new\/sample-take$/);
  await expect(page.getByRole('region', { name: 'Notices' })).toContainText('Rushes couldn’t download the interview, so it opened the built-in example.');
  await page.goto('#/');
  await page.getByRole('button', { name: 'List options' }).click();
  await expect(page.getByRole('menuitem', { name: 'Try the example' })).toBeVisible();
});

test('a protected drag counts videos, then the first frame stays with the project', async ({ page }) => {
  test.skip(spawnSync('ffmpeg', ['-version']).status !== 0, 'needs ffmpeg');
  const clip = execFileSync('ffmpeg', ['-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=s=160x90:r=4:d=1', '-c:v', 'libvpx', '-threads', '1', '-f', 'webm', '-']);
  await page.goto('');
  const zone = page.getByTestId('drop-zone');
  const data = await page.evaluateHandle(bytes => {
    const d = new DataTransfer();
    d.items.add(new File([new Uint8Array(bytes)], 'sunset.webm', { type: 'video/webm' }));
    return d;
  }, [...clip]);
  await zone.dispatchEvent('dragover', { dataTransfer: data });
  await expect(zone).toContainText('Release to add 1 video');
  await expect(zone).not.toContainText('sunset');
  await zone.dispatchEvent('dragleave');
  await expect(zone).toContainText('Drop a video here');
  let ready!: () => void;
  const pending = new Promise<void>(resolve => { ready = resolve; });
  await page.route('**/api/takes', async route => { await pending; await route.continue(); });
  await zone.dispatchEvent('drop', { dataTransfer: data });
  try {
    await expect(zone).toContainText('sunset.webm');
    await expect(zone.locator('img')).toHaveJSProperty('naturalWidth', 160);
  } finally { ready(); }
  await expect(page.getByTestId('recording').locator('img')).toBeVisible();
});

test('a drop on the first screen starts a project; what is no recording starts none', async ({ page }) => {
  await page.goto('');
  const drop = async (name: string, type: string) => {
    const data = await page.evaluateHandle(([n, t]) => { const d = new DataTransfer(); d.items.add(new File(['abc'], n, { type: t })); return d; }, [name, type]);
    await page.getByTestId('drop-zone').dispatchEvent('drop', { dataTransfer: data });
  };
  await drop('notes.pdf', 'application/pdf');
  await expect(page.getByRole('region', { name: 'Notices' }).getByText('notes.pdf is not a kind of file Rushes can read.', { exact: true })).toBeVisible();
  await expect(page.getByTestId('drop-zone')).toBeVisible();
  await drop('Übung am See (1).mp4', 'video/mp4');
  await expect(page.getByLabel('Project name')).toHaveValue('Übung am See (1)');
  await expect(page.getByText(/^Ubung am See 1\.mp4/)).toBeVisible();
});

test('one page holds the recording, the words, shape, length and taste, with one white button', async ({ page }) => {
  await page.goto('');
  await choose(page, TAKE);
  await expect(page.getByTestId('recording').locator('img')).toBeVisible();
  await expect(page.locator('.facts')).toHaveText('take.mp4, 0:51, 901 KB');
  await expect(page.getByLabel('What should this video be?')).toHaveValue('');
  for (const name of ['Shape', 'Length', 'Taste']) await expect(page.getByRole('group', { name })).toBeVisible();
  await expect(page.getByRole('radio', { name: /Wide/ })).toBeChecked();
  await expect(page.getByRole('radio', { name: /As needed/ })).toBeChecked();
  await expect(page.getByRole('radio', { name: /Talking head/ })).toBeChecked();
  for (const name of ['Shape', 'Length', 'Taste']) { // each card has a picture; the subtitle choice is words only
    expect(await page.getByRole('group', { name }).getByRole('radio').evaluateAll((all) => all.filter((r) => !r.parentElement!.querySelector('svg, img, i')).length)).toBe(0);
  }
  const tastes = page.getByRole('group', { name: 'Taste', exact: true });
  const shots = tastes.locator('label svg image:first-of-type');
  await expect(shots).toHaveCount(await tastes.getByRole('radio').count());
  expect(await shots.evaluateAll(images => new Set(images.map(i => i.getAttribute('href'))).size)).toBeGreaterThan(1);
  await expect(page.getByRole('group', { name: 'Subtitles' }).getByRole('radio')).toHaveCount(3);
  await expect(page.getByRole('group', { name: 'Subtitles' }).locator('svg, img, i')).toHaveCount(0);
  expect(await white(page)).toBe(1);
  await expect(page.locator('main')).not.toContainText(/--profile|\/_rushes|Step \d/);
  expect(await faint(page.locator('main'))).toEqual([]);
});

test('an upright recording that would be cut to wide says so and offers the upright shape', async ({ page }) => {
  test.skip(spawnSync('ffmpeg', ['-version']).status !== 0, 'needs ffmpeg');
  execFileSync('ffmpeg', ['-v', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc2=s=90x160:r=5:d=40', '-c:v', 'libvpx', '-threads', '1', '-deadline', 'realtime', join(dir, 'upright talk.webm')]);
  await page.goto('');
  await choose(page, join(dir, 'upright talk.webm'));
  await expect(page.getByRole('radio', { name: /Upright/ })).toBeChecked();
  const says = page.getByTestId('cut-away');
  await expect(says).toHaveCount(0); // nothing is lost
  await page.getByRole('radio', { name: /Wide/ }).check();
  await expect(says).toContainText('Your recording is upright. A wide video cuts off about 68% of the picture, at the top and bottom.');
  expect(await faint(page.locator('main'))).toEqual([]);
  const shots = process.env.RUSHES_SHOTS;
  for (const [w, h] of [[3840, 2160], [390, 844]]) {
    await page.setViewportSize({ width: w, height: h });
    await says.scrollIntoViewIfNeeded();
    expect(await fits(page)).toBe(true);
    await expect(says.getByRole('button', { name: 'Make it upright' })).toBeVisible();
    if (shots) await page.screenshot({ path: join(shots, `cut-away-${w}.png`) });
  }
  await page.getByRole('radio', { name: /Screen tutorial/i }).check(); // it shows the whole picture, with bars
  await expect(says).toHaveCount(0);
  await page.getByRole('radio', { name: /Talking head/ }).check();
  const saved = page.waitForRequest((r) => r.method() === 'POST' && r.url().endsWith('/start') && r.postData()!.includes('upright'));
  await says.getByRole('button', { name: 'Make it upright' }).click();
  expect((await saved).postDataJSON()).toMatchObject({ shape: 'upright' });
  await expect(page.getByRole('radio', { name: /Upright/ })).toBeChecked();
  await expect(page.getByRole('radio', { name: /Upright/ })).toBeFocused();
  await expect(says).toHaveCount(0);
});

test('the likely choice follows the recording and the words, and a choice of the person stays', async ({ page }) => {
  test.skip(spawnSync('ffmpeg', ['-version']).status !== 0, 'needs ffmpeg');
  execFileSync('ffmpeg', ['-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=c=gray:s=90x160:r=5:d=40', '-c:v', 'libvpx', '-threads', '1', '-deadline', 'realtime', join(dir, 'upright walk.webm')]);
  await page.goto('');
  await choose(page, join(dir, 'upright walk.webm'));
  await expect(page.getByRole('radio', { name: /Upright/ })).toBeChecked();
  const about = page.getByLabel('What should this video be?');
  await about.fill('A wide video of 30 seconds for the TV');
  await expect(page.getByRole('radio', { name: /Wide/ })).toBeChecked();
  await expect(page.getByRole('radio', { name: /^30 sec/ })).toBeChecked();
  await expect(page.getByText('from your words')).toHaveCount(2);
  await page.getByRole('radio', { name: /Upright/ }).check();
  await about.fill('A wide video of 20 seconds for the TV');
  await expect(page.getByRole('radio', { name: /Upright/ })).toBeChecked();
  await expect(page.getByText('your pick, not your words')).toHaveCount(1);
  await expect(page.getByRole('radio', { name: /^20 sec/ })).toBeChecked();
  // and that is what the storyboard is made from
  const saved = page.waitForRequest((r) => r.method() === 'POST' && r.url().endsWith('/start') && !!r.postDataJSON().likely);
  await make(page).click();
  expect((await saved).postDataJSON()).toMatchObject({ likely: ['style', 'length'], style: 'talking-head', length: 20 });
  await expect(page.getByRole('button', { name: 'Approve and build' })).toBeVisible();
  expect(await page.locator('.screen').evaluate((e) => e.clientHeight > e.clientWidth)).toBe(true);
});

test('choices are there after a reload, and the storyboard gets them', async ({ page }) => {
  await page.goto('');
  await choose(page, TAKE);
  await page.getByRole('radio', { name: /Vlog/ }).check();
  await page.getByRole('radio', { name: /Upright/ }).check();
  const off = page.getByRole('group', { name: 'Subtitles' }).getByLabel('Off');
  await off.check();
  await page.getByLabel('What should this video be?').fill('For my family. Keep the harbour.');
  await expect(page.getByTestId('saved')).toHaveText('Saved');
  await page.reload();
  await expect(page.getByRole('radio', { name: /Vlog/ })).toBeChecked();
  await expect(page.getByRole('radio', { name: /Upright/ })).toBeChecked();
  await expect(off).toBeChecked();
  await expect(page.getByLabel('What should this video be?')).toHaveValue('For my family. Keep the harbour.');
  await make(page).click();
  await expect(page).toHaveURL(/\/vlog\/storyboard$/);
  // the words stay readable in the project, also after another reload
  await expect(page.getByRole('button', { name: 'Approve and build' })).toBeVisible();
  await expect(page.getByTestId('asked')).toHaveText('For my family. Keep the harbour.');
  await page.reload();
  await expect(page.getByTestId('asked')).toHaveText('For my family. Keep the harbour.');
});

test('the button waits for choices that are still on their way, and writes over none', async ({ page }) => {
  await page.goto('');
  await choose(page, TAKE);
  await page.getByRole('radio', { name: /Vlog/ }).check();
  await page.getByLabel('What should this video be?').fill('Keep the harbour');
  await expect(page.getByTestId('saved')).toHaveText('Saved');
  let asked = 0;
  await page.route('**/api/takes/take/start', async (r) => { if (r.request().method() !== 'GET') return r.continue(); if (!asked++) return r.fulfill({ status: 503, body: '' }); await r.continue(); });
  await page.reload();
  await make(page).click();
  await expect(page).toHaveURL(/\/vlog\/storyboard$/, { timeout: 10_000 });
  await expect(page.getByTestId('asked')).toHaveText('Keep the harbour');
});

test('leaving while the choices are still being read changes none of them, and it still starts', async ({ page }) => {
  await page.goto('');
  await choose(page, TAKE);
  await page.getByRole('radio', { name: /Vlog/ }).check();
  await page.getByRole('radio', { name: /Upright/ }).check();
  await expect(page.getByTestId('saved')).toHaveText('Saved');
  let down = true; const saved: Record<string, unknown>[] = [];
  await page.route('**/api/takes/take/start', async (r) => { if (r.request().method() !== 'GET') saved.push(r.request().postDataJSON()); else if (down) return r.fulfill({ status: 503, body: '' }); await r.continue(); });
  await page.reload();
  await expect(page.getByTestId('saved')).toHaveText('Reading your choices, trying again');
  await make(page).click();
  await page.getByRole('link', { name: 'Finish later' }).click();
  await page.waitForTimeout(500);
  expect(saved).toEqual([]);
  const made = page.waitForRequest((q) => q.url().endsWith('/storyboard/make'), { timeout: 20_000 });
  down = false;
  expect((await made).postDataJSON()).toMatchObject({ profile: 'vlog' });
  expect(saved.some((x) => 'style' in x || 'shape' in x)).toBe(false);
});

test('choices that cannot be read are said, and the button does not pretend', async ({ page }) => {
  await page.goto('');
  await choose(page, TAKE);
  await expect(page.locator('.up')).toHaveCount(0); // a reload in the middle would ask first
  await page.route('**/api/takes/take/start', (r) => r.fulfill({ status: 400, contentType: 'application/json', body: JSON.stringify({ rushes_json: 1, command: 'serve start', ok: false, data: null, warnings: [], error: { kind: 'usage', message: 'The history of this project is damaged', fix: 'Restore it from a backup' } }) }));
  await page.reload();
  await expect(page.getByText('Your choices cannot be read. The history of this project is damaged. Restore it from a backup.')).toBeVisible();
  await expect(make(page)).toHaveAttribute('aria-disabled', 'true');
});

test('an older window does not undo what was picked in another one', async ({ page, context }) => {
  await page.goto('');
  await choose(page, TAKE);
  await expect(page.locator('.up')).toHaveCount(0);
  const second = await context.newPage();
  await second.goto(page.url());
  await second.getByRole('radio', { name: /Vlog/ }).check();
  await second.getByRole('radio', { name: /Upright/ }).check();
  await expect(second.getByTestId('saved')).toHaveText('Saved');
  await make(page).click();
  await expect(page).toHaveURL(/\/vlog\/storyboard$/);
  const there = await (await page.request.get('api/takes/take/start')).json();
  expect(there.data).toMatchObject({ style: 'vlog', shape: 'upright' });
});

test('typing and closing the tab at once loses nothing', async ({ page, context }) => {
  await page.goto('');
  await choose(page, TAKE);
  await page.getByLabel('What should this video be?').fill('typed in a hurry');
  const url = page.url();
  await page.close();
  const next = await context.newPage();
  await next.goto(url);
  await expect(next.getByLabel('What should this video be?')).toHaveValue('typed in a hurry');
});

test('a project is named after its file, renamed where it stands, and a second one gets its own name', async ({ page }) => {
  await page.goto('');
  await choose(page, TAKE);
  const name = page.getByLabel('Project name');
  await expect(name).toHaveValue('take');
  await name.fill('Summer'); await name.press('Enter');
  await expect(page.getByTestId('saved')).toHaveText('Saved');
  await page.goto('#/new');
  await choose(page, TAKE);
  await expect(name).toHaveValue('take 2');
  await page.getByRole('link', { name: 'Finish later' }).click();
  await expect(page.getByRole('heading', { name: 'Summer' })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'take 2' })).toBeVisible();
  await expect(page.getByText('Untitled')).toHaveCount(0);
});

test('a name that another project has leads to that one', async ({ page }) => {
  await page.goto('');
  for (const again of [false, true]) {
    if (again) await page.goto('#/new');
    await page.getByRole('button', { name: 'Start without a file' }).click();
    await page.getByRole('group', { name: 'Subtitles' }).getByLabel('Off').check();
  await page.getByLabel('Project name').fill('Shoot'); await page.getByLabel('Project name').press('Enter');
    await expect(page.getByTestId('saved')).toHaveText('Saved');
    const first = page.url();
    if (!again) { await expect(page.getByText('You already have a project called Shoot.')).toHaveCount(0); continue; }
    await expect(page.getByLabel('Project name')).toHaveValue('Shoot 2');
    await expect(page.getByText('You already have a project called Shoot.')).toBeVisible({ timeout: 8000 });
    await page.getByRole('button', { name: 'Continue it' }).click();
    expect(page.url()).not.toBe(first);
  }
});

test('the name of a project that has a storyboard is not taken twice without a word', async ({ page }) => {
  await page.goto('');
  await choose(page, TAKE);
  await make(page).click();
  await expect(page).toHaveURL(/\/storyboard$/);
  await page.goto('#/new');
  await page.getByRole('button', { name: 'Start without a file' }).click();
  await page.getByLabel('Project name').fill('take'); await page.getByLabel('Project name').press('Enter');
  await expect(page.getByText('You already have a project called take.')).toBeVisible({ timeout: 8000 });
});

test('the menu of the first project can be read and pressed', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto('#/new');
  await page.getByRole('button', { name: 'Start without a file' }).click();
  await expect(page.getByLabel('Project name')).toBeVisible();
  await page.goto('#/');
  for (const layout of ['List', 'Grid']) {
    const as = page.getByRole('radio', { name: layout }).or(page.getByRole('button', { name: layout, exact: true }));
    if (await as.count()) await as.first().click();
    await page.getByRole('main').getByRole('button', { name: /^More/ }).first().click();
    const item = page.getByRole('menuitem').first();
    await expect(item).toBeVisible();
    expect(await item.evaluate((el) => { const r = el.getBoundingClientRect(); return el.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2)); })).toBe(true);
    await page.keyboard.press('Escape');
  }
});

test('Make the video on a project that was never made leads to its storyboard', async ({ page }) => {
  await page.goto('');
  await choose(page, TAKE);
  await expect(make(page)).toHaveAttribute('aria-disabled', 'false');
  await page.goto('#/take/take/talking-head/run');
  await page.getByRole('button', { name: 'Make the video' }).first().click();
  await expect(page).toHaveURL(/\/storyboard$/);
});

test('a card says how long the finished video is', async ({ page }) => {
  await page.route('**/api/takes', async (r) => {
    const got = await (await r.fetch()).json();
    got.data = [{ take: 'boat', path: '', videos: ['boat.mp4'], sources: [{ file: 'boat.mp4', role: 'main', duration: 51 }], profiles: ['vlog'], hidden: false, runs: [{ profile: 'vlog', outdir: '', status: 'done', master: true, draft: false, running: null, name: 'Our boat', name_source: 'manual', updated: 1, length: 27.2 }] }];
    await r.fulfill({ json: got });
  });
  await page.goto('');
  await expect(page.locator('[data-take="boat"] p.meta')).toContainText('0:27');
  await expect(page.locator('[data-take="boat"] p.meta')).not.toContainText('0:51');
});

test('Finish later keeps the project, also without footage, and it can be deleted', async ({ page }) => {
  await page.goto('');
  await page.getByRole('button', { name: 'Start without a file' }).click();
  await expect(page.getByText('Add a recording first.')).toBeVisible();
  await expect(make(page)).toHaveAttribute('aria-disabled', 'true');
  await page.getByRole('group', { name: 'Subtitles' }).getByLabel('Off').check();
  await page.getByLabel('Project name').fill('Shoot'); await page.getByLabel('Project name').press('Enter');
  await page.getByLabel('What should this video be?').fill('A day at sea');
  await expect(page.getByTestId('saved')).toHaveText('Saved');
  await page.getByRole('link', { name: 'Finish later' }).click();
  const card = page.locator('[data-take]');
  await expect(card).toHaveCount(1);
  await expect(card.getByRole('heading')).toHaveText('Shoot');
  await expect(card.getByTestId('project-status')).toHaveText('No footage yet');
  // the whole card opens it, not only its button
  await card.getByRole('heading').click();
  await expect(page.getByLabel('Project name')).toHaveValue('Shoot');
  await page.goBack();
  await card.getByRole('button', { name: 'More for Shoot' }).click();
  await expect(page.getByRole('menuitem', { name: 'Rename' })).toBeVisible();
  await page.getByRole('menuitem', { name: 'Delete' }).click();
  await expect(page.getByTestId('drop-zone')).toBeVisible();
  await expect(page.locator('.recent a, .recent .row')).toHaveCount(0);
  // what was written in it comes back
  await page.getByRole('button', { name: 'Undo' }).click();
  await card.getByRole('heading').click();
  await expect(page.getByLabel('What should this video be?')).toHaveValue('A day at sea');
  await expect(page.getByRole('group', { name: 'Subtitles' }).getByLabel('Off')).toBeChecked();
});

test.describe('without the speech model', () => {
  test.use({ flags: ['--speech', 'missing'] });
  test('it is offered beforehand with its size, and its progress moves', async ({ page }) => {
    await page.goto('');
    await choose(page, TAKE);
    const line = page.getByTestId('speech-model');
    await expect(line).toContainText('Rushes needs its speech model once, 463 MB');
    await line.getByRole('button', { name: 'Get it now' }).click();
    const bar = line.getByRole('progressbar');
    await expect(bar).toBeVisible();
    const first = Number(await bar.getAttribute('value'));
    await expect(async () => expect(Number(await bar.getAttribute('value'))).toBeGreaterThan(first)).toPass();
    await expect(line).toContainText(/MB of 463 MB, /);
    await line.getByRole('button', { name: 'Pause' }).click();
    await expect(line).toContainText('Download paused.');
    await line.getByRole('button', { name: 'Resume' }).click();
    await line.getByRole('button', { name: 'Stop getting the speech model' }).click();
    await expect(line).toContainText('needs its speech model once');
    await line.getByRole('button', { name: 'Get it now' }).click();
    await expect(page.getByText('The speech model is ready.')).toBeVisible({ timeout: 8000 });
  });
  test('Make storyboard gets it first and goes on by itself, still two clicks', async ({ page }) => {
    await page.goto('');
    await choose(page, TAKE);
    await make(page).click();
    await expect(page.getByRole('heading', { name: 'Getting the speech model' })).toBeVisible();
    await expect(page.getByRole('progressbar', { name: 'The speech model on its way' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Approve and build' })).toBeVisible({ timeout: 15_000 });
  });
});

test.describe('without a network', () => {
  test.use({ flags: ['--speech', 'offline'] });
  test('one sentence says so, that the footage is safe, and what helps', async ({ page }) => {
    await page.goto('');
    await choose(page, TAKE);
    await page.getByLabel('What should this video be?').fill('Our boat');
    await make(page).click();
    await expect(page.getByRole('heading', { name: 'Rushes needs its speech model' })).toBeVisible();
    const said = page.getByRole('alert').filter({ hasText: 'speech model' });
    await expect(said).toHaveText('Your footage is safe, but Rushes could not download the speech model, so check your internet connection.');
    await expect(page.locator('main, .centre').first()).not.toContainText(/403|Forbidden|http|Error/i);
    await expect(page.getByRole('button', { name: 'Try again' })).toBeVisible();
    expect(await white(page)).toBe(1);
    await expect(page.getByTestId('asked')).toHaveText('Our boat');
    await expect(page.locator('footer').getByText('Needs the speech model')).toBeVisible();
    // the way without a model: one press, and the storyboard is made
    await page.getByLabel('Transcript file').setInputFiles({ name: 'mine.srt', mimeType: 'text/plain', buffer: Buffer.from('1\n00:00:00,000 --> 00:00:01,000\nHello\n') });
    await expect(page.getByRole('button', { name: 'Approve and build' })).toBeVisible();
    await page.getByRole('link', { name: 'Change', exact: true }).click();
    await expect(page.getByTestId('transcript')).toContainText('Rushes uses your transcript');
    await expect(page.getByLabel('What should this video be?')).toHaveValue('Our boat');
  });
  test('a video nobody speaks in needs no model', async ({ page }) => {
    await page.goto('');
    await choose(page, TAKE);
    await make(page).click();
    await page.getByRole('button', { name: 'Nobody speaks in it' }).click();
    await expect(page.getByRole('button', { name: 'Approve and build' })).toBeVisible();
  });
  test('what the page worked out follows the words again after a failure; what the person picked stays', async ({ page }) => {
    await page.goto('');
    await choose(page, TAKE);
    const about = page.getByLabel('What should this video be?');
    await about.fill('An upright video of 20 seconds');
    await make(page).click();
    await page.getByRole('link', { name: 'Change', exact: true }).click();
    await expect(page.getByRole('radio', { name: /Upright/ })).toBeChecked();
    await about.fill('A wide video of 40 seconds');
    await expect(page.getByRole('radio', { name: /Wide/ })).toBeChecked();
    await expect(page.getByRole('radio', { name: /^40 sec/ })).toBeChecked();
  });
});

test.describe('a recording that takes long', () => {
  test.use({ flags: ['--slow-upload', '25'] });
  test('goes on when somebody leaves and returns, shows on Home and in Tasks, and ends as one row', async ({ page }) => {
    await page.goto('');
    await choose(page, join(dir, 'big day.mp4'));
    const bar = page.getByTestId('take-files').getByRole('progressbar', { name: 'big day.mp4 on its way' }); // Tasks shows one too while it closes
    await expect(bar).toBeVisible();
    await page.getByRole('link', { name: 'Settings', exact: true }).click();
    const tasks = page.getByRole('button', { name: 'Tasks: 1 running' });
    await tasks.click();
    await expect(page.getByTestId('tasks-uploads')).toContainText(/big day\.mp4.*of 38 MB, under 1 min left/);
    await expect(page.getByTestId('tasks-uploads').getByRole('button', { name: 'Cancel sending big day.mp4' })).toBeVisible();
    await page.keyboard.press('Escape');
    await page.getByRole('link', { name: 'Projects', exact: true }).click();
    await expect(page.locator('[data-take="big day"]').getByTestId('project-status')).toHaveText(/^\d+% here$/);
    await page.locator('[data-take="big day"]').getByRole('heading').click();
    await expect(bar).toBeVisible();
    const seen = Number(await bar.getAttribute('value'));
    await expect(async () => expect(Number(await bar.getAttribute('value'))).toBeGreaterThan(seen)).toPass();
    await expect(bar).toHaveCount(0, { timeout: 30_000 });
    await expect(page.locator('.facts')).toContainText('big day.mp4');
    await expect(page.locator('.up')).toHaveCount(0);
  });
  test('the button can be pressed before the file is here: it starts by itself', async ({ page }) => {
    await page.goto('');
    await choose(page, join(dir, 'long day.mp4'));
    await expect(page.getByLabel('Project name')).toHaveValue('long day');
    await make(page).click();
    await expect(page.getByText(/starts by itself when your file is here.*You can look around meanwhile/)).toBeVisible();
    await expect(page.getByRole('button', { name: 'Approve and build' })).toBeVisible({ timeout: 20_000 });
  });
  test('it starts by itself also when the page was left', async ({ page }) => {
    await page.goto('');
    await choose(page, join(dir, 'long day.mp4'));
    await expect(page.getByLabel('Project name')).toHaveValue('long day');
    await make(page).click();
    await page.getByRole('link', { name: 'Finish later' }).click();
    // whatever the moment, the card never says that there is nothing
    const said = page.locator('[data-take="long day"]').getByTestId('project-status');
    const seen = new Set<string>();
    await expect(async () => { seen.add(await said.innerText()); expect([...seen].at(-1)).toBe('Storyboard'); }).toPass({ timeout: 25_000, intervals: [60] });
    expect([...seen].filter((x) => !/^(\d+% here|Starting|Making the storyboard|Storyboard)$/.test(x))).toEqual([]);
    await expect(page.getByText('Making the storyboard of long day', { exact: true })).toBeVisible({ timeout: 20_000 });
    await expect(page.getByText(/could not be started/)).toHaveCount(0);
    await expect(page.locator('[data-take="long day"]').getByRole('button', { name: 'Open storyboard', exact: true })).toBeVisible({ timeout: 10_000 });
  });
  test('a reload in the middle says so, and choosing the file again goes on', async ({ page }) => {
    await page.goto('');
    page.on('dialog', (d) => void d.accept());
    await choose(page, join(dir, 'big day.mp4'));
    await expect(page.locator('.up')).toContainText(/(1\d|2\d) MB of 38 MB/, { timeout: 15_000 });
    await page.reload();
    await expect(page.locator('.up')).toContainText('It was not finished when the page closed. It goes on from there when you choose it again.');
    await expect(make(page)).toHaveAttribute('aria-disabled', 'true');
    await expect(page.getByText('Choose your recording again first.')).toBeVisible();
    const picker = page.waitForEvent('filechooser');
    await page.getByRole('button', { name: 'Choose it again' }).click();
    const next = page.waitForRequest((q) => q.method() === 'PUT' && !!q.headers()['content-range']);
    await (await picker).setFiles(join(dir, 'big day.mp4'));
    await expect(page.getByRole('progressbar', { name: 'big day.mp4 on its way' })).toBeVisible();
    expect((await next).headers()['content-range']).toMatch(/^bytes [1-9]\d*-/); // what had arrived is not sent again
  });
  test('another file of the same name and size begins at its own start', async ({ page }) => {
    const sent: string[][] = [];
    page.on('request', (q) => { if (q.method() === 'PUT') sent.push([new URL(q.url()).searchParams.get('mark')!, q.headers()['content-range']]); });
    await page.goto('');
    await choose(page, join(dir, 'big day.mp4'));
    await expect.poll(() => sent.length).toBeGreaterThan(1);
    await page.getByRole('button', { name: 'Cancel sending big day.mp4' }).click();
    writeFileSync(join(dir, 'other', 'big day.mp4'), Buffer.alloc(40_000_000, 2));
    await choose(page, join(dir, 'other', 'big day.mp4'));
    const first = () => sent.find(([mark]) => mark !== sent[0][0]);
    await expect.poll(first).toBeTruthy();
    expect(first()![1]).toMatch(/^bytes 0-/);
  });
  test('what is chosen while it waits for the file is what is made', async ({ page }) => {
    await page.goto('');
    await choose(page, join(dir, 'long day.mp4'));
    await make(page).click();
    await expect(page.getByText(/It starts by itself when your file is here/)).toBeVisible();
    await page.getByRole('radio', { name: /Vlog/ }).check();
    await page.getByRole('group', { name: 'Subtitles' }).getByLabel('Off').check();
    await page.getByLabel('What should this video be?').fill('a 30 second upright video');
    const saved = page.waitForRequest((q) => q.url().endsWith('/start') && q.method() === 'POST' && !!q.postDataJSON().likely?.includes('length') && q.postDataJSON().length === 30, { timeout: 20_000 });
    const made = page.waitForRequest((q) => q.url().endsWith('/storyboard/make'), { timeout: 20_000 });
    expect((await saved).postDataJSON()).toMatchObject({ shape: 'upright', length: 30 });
    expect((await saved).postDataJSON()).not.toHaveProperty('subtitles');
    expect((await made).postDataJSON()).toMatchObject({ profile: 'vlog' });
    await expect(page).toHaveURL(/\/vlog\/storyboard$/);
  });
  test('cancelling the only file ends the wait without an error', async ({ page }) => {
    await page.goto('');
    await choose(page, join(dir, 'big day.mp4'));
    await make(page).click();
    await page.getByRole('button', { name: 'Cancel sending big day.mp4' }).click();
    await expect(page.getByText('Add a recording first.')).toBeVisible();
    await expect(page.getByText(/could not be started/)).toHaveCount(0);
  });
  test('its project can be deleted meanwhile', async ({ page }) => {
    await page.goto('');
    await choose(page, join(dir, 'big day.mp4'));
    await expect(page.locator('.up')).toContainText(/ of 38 MB/);
    await page.getByRole('link', { name: 'Finish later' }).click();
    const card = page.locator('[data-take="big day"]');
    await card.getByRole('button', { name: /^More/ }).click();
    await page.getByRole('menuitem', { name: 'Delete' }).click();
    await expect(card).toHaveCount(0);
    await expect(page.getByText('Deleted big day', { exact: true })).toBeVisible();
    await page.getByRole('button', { name: 'Undo' }).click(); // the file goes on, too
    await expect(card.getByTestId('project-status')).toHaveText(/\d+% here/);
  });
  test('a second window says that the first one sends it', async ({ page, context }) => {
    await page.goto('');
    await choose(page, join(dir, 'big day.mp4'));
    await expect(page.locator('.up')).toContainText(/ of 38 MB/);
    const second = await context.newPage();
    await second.goto(page.url());
    await expect(second.locator('.up')).toContainText('Another window of this browser is sending it.');
    await expect(second.getByText('Your recording is on its way from another window.')).toBeVisible();
    await page.getByRole('button', { name: 'Cancel sending big day.mp4' }).click();
    await expect(second.locator('.up')).toHaveCount(0);
  });
  test('a lost connection says Paused, and it goes on by itself', async ({ page }) => {
    await page.goto('');
    await page.route('**/upload/**', (r) => (r.request().method() === 'PUT' ? r.abort() : r.continue()));
    await choose(page, join(dir, 'long day.mp4'));
    await expect(page.locator('.up')).toContainText('Paused at 0 B of 2.9 MB. It goes on by itself when Rushes can be reached.');
    await expect(page.getByRole('alert')).toHaveCount(0);
    await page.unroute('**/upload/**');
    await expect(page.locator('.up')).toHaveCount(0, { timeout: 25_000 });
    await expect(page.locator('.facts')).toContainText('long day.mp4');
  });
  test('it can be cancelled', async ({ page }) => {
    await page.goto('');
    await choose(page, join(dir, 'big day.mp4'));
    await page.getByRole('button', { name: 'Cancel sending big day.mp4' }).click();
    await expect(page.getByText('No footage yet')).toBeVisible();
  });
});

test('the same file again is already here, and no error', async ({ page }) => {
  await page.goto('');
  await choose(page, TAKE);
  await expect(page.locator('.facts')).toContainText('take.mp4');
  await expect(page.locator('.up')).toHaveCount(0);
  await choose(page, TAKE);
  await expect(page.locator('.up')).toContainText('Already here');
  await expect(page.locator('main').getByRole('alert')).toHaveCount(0);
});

test('one quiet line says what would make it better', async ({ page }) => {
  await page.goto('');
  await choose(page, TAKE);
  await expect(page.locator('.quiet')).toHaveText('');
});
test.describe('with built-in writing chosen', () => {
  test.use({ flags: ['--no-service'] });
  test('the quiet line respects the choice to keep AI off', async ({ page }) => {
    await page.goto('');
    const read = page.waitForResponse(r => new URL(r.url()).pathname === '/api/ai' && !r.url().includes('job='));
    await choose(page, TAKE);
    await read;
    await expect(page.locator('.facts')).toContainText('take.mp4');
    await expect(page.locator('.quiet')).toHaveText('');
  });
});

test.describe('without an AI service', () => {
  test.use({ flags: ['--no-local-server'] });
  test('the quiet line names it, and leads there', async ({ page }) => {
    await page.goto('');
    await choose(page, TAKE);
    await expect(page.locator('.quiet')).toHaveText('An AI service finds a better story. Choose one');
    await page.getByRole('link', { name: 'Choose one' }).click();
    await expect(page.getByRole('heading', { name: 'AI services' }).first()).toBeVisible();
  });
});

test.describe('on a phone', () => {
  test.use({ hasTouch: true, isMobile: true, viewport: { width: 390, height: 844 } });
  test('the words are for a phone, and all of it fits', async ({ page }) => {
    await page.goto('');
    await expect(page.getByRole('button', { name: 'Choose from this phone' })).toBeVisible();
    await expect(page.locator('main')).not.toContainText(/Drop|computer|folder/);
    expect(await fits(page)).toBe(true);
    await choose(page, TAKE);
    await expect(make(page)).toBeInViewport();
    await expect(page.locator('main')).not.toContainText(/Drop |\/home\//);
    expect(await fits(page)).toBe(true);
    const small = await page.locator('main button:visible, main a.btn:visible, main summary:visible').evaluateAll((all) => all.filter((e) => e.getBoundingClientRect().height < 44).map((e) => e.textContent));
    expect(small).toEqual([]);
    await page.getByText('More', { exact: true }).click(); // every level of asking is inside the screen
    await page.getByLabel(/How often to ask:/).click();
    for (const r of await page.locator('.rows').getByRole('radio').all()) { const b = (await r.boundingBox())!; expect(b.x).toBeGreaterThanOrEqual(0); expect(b.x + b.width).toBeLessThanOrEqual(390); }
    await expect(page.locator('#folder-path')).toHaveCount(0);
  });
});

test('the bar covers nothing at 1280 x 800, and nothing moves when an answer comes late', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.route('**/api/profiles?**', async (r) => { await new Promise((go) => setTimeout(go, 1200)); await r.continue(); });
  await page.route('**/api/ai', async (r) => { await new Promise((go) => setTimeout(go, 1200)); await r.continue(); });
  await page.addInitScript(() => { const see = Object.getOwnPropertyDescriptor(HTMLMediaElement.prototype, 'src')!; Object.defineProperty(HTMLMediaElement.prototype, 'src', { ...see, set(v) { setTimeout(() => see.set!.call(this, v), 1500); } }); }); // the recording's length is known late
  await page.goto('');
  await choose(page, TAKE);
  await expect(page.locator('.facts')).toContainText('KB');
  const where = () => page.evaluate(() => ['.nav', '.name', '#about', '.grid'].map((s) => Math.round(document.querySelector(s)!.getBoundingClientRect().top)));
  const early = await where();
  await expect(page.getByRole('radio', { name: /Talking head/ })).toBeVisible();
  await expect(page.locator('.facts')).toContainText('0:51');
  await expect(page.getByTestId('recording').locator('img')).toBeVisible();
  await page.waitForTimeout(400);
  expect(await where()).toEqual(early);
  await page.getByText('More', { exact: true }).click();
  await page.locator('.rows > div').first().scrollIntoViewIfNeeded();
  await page.locator('.page').evaluate((e) => e.scrollTo(0, e.scrollHeight));
  const [row, bar] = await page.evaluate(() => [document.querySelector('.rows > div:last-child')!.getBoundingClientRect().bottom, document.querySelector('.nav')!.getBoundingClientRect().top]);
  expect(row).toBeLessThanOrEqual(bar);
});

test('keyboard only: file, words, shape, button', async ({ page }) => {
  await page.goto('');
  const picker = page.waitForEvent('filechooser');
  await page.getByRole('button', { name: 'Choose a video' }).focus();
  await page.keyboard.press('Enter');
  await (await picker).setFiles(TAKE);
  await page.getByLabel('What should this video be?').focus();
  await page.keyboard.type('Our boat');
  await page.keyboard.press('Tab');
  await expect(page.getByRole('radio', { name: /Wide/ })).toBeFocused();
  await page.keyboard.press('ArrowRight');
  await expect(page.getByRole('radio', { name: /Upright/ })).toBeChecked();
  await expect(page.getByLabel('What should this video be?')).toHaveValue('Our boat');
  for (let i = 0; i < 25 && !(await make(page).evaluate((b) => b === document.activeElement)); i++) await page.keyboard.press('Tab');
  await expect(make(page)).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(page.getByTestId('asked')).toHaveText('Our boat');
});

test('a mixed drop on Home explains each refusal and keeps the ratio out of the length', async ({ page }) => {
  await page.goto('');
  await page.getByLabel('Video files').setInputFiles([
    { name: 'old.3gp', mimeType: 'video/3gpp', buffer: Buffer.from('abc') },
    { name: 'empty.mp4', mimeType: 'video/mp4', buffer: Buffer.alloc(0) },
    { name: 'Park.mp4', mimeType: 'video/mp4', buffer: Buffer.from('abc') },
  ]);
  await expect(page.getByLabel('Project name')).toHaveValue('Park');
  await expect(page.getByRole('region', { name: 'Notices' }).getByText(/old\.3gp is not .*empty\.mp4 is empty/)).toBeVisible();
  await page.getByLabel('What should this video be?').fill('Make it 9:16 and 30 seconds long.');
  const saved = page.waitForRequest((r) => r.method() === 'POST' && r.url().endsWith('/start') && !!r.postDataJSON().likely);
  await make(page).click();
  expect((await saved).postDataJSON()).toMatchObject({ shape: 'upright', length: 30 });
});

test('a new recording cannot take a name someone typed', async ({ page }) => {
  await page.goto('');
  await choose(page, TAKE);
  const name = page.getByLabel('Project name');
  await name.fill('Sunset');
  await name.press('Enter');
  await expect(page.getByTestId('saved')).toHaveText('Saved');
  await page.getByRole('link', { name: 'Finish later' }).click();
  await page.goto('#/new');
  await page.getByLabel('Video files').setInputFiles({ name: 'Sunset.mp4', mimeType: 'video/mp4', buffer: Buffer.from('abc') });
  await expect(name).toHaveValue('Sunset 2');
});

test('two recordings with identical file details both reach the project', async ({ page }) => {
  await page.goto('');
  const data = await page.evaluateHandle(() => {
    const drop = new DataTransfer();
    for (const bytes of ['one', 'two']) drop.items.add(new File([bytes], 'Park.mp4', { type: 'video/mp4', lastModified: 1 }));
    return drop;
  });
  await page.getByTestId('drop-zone').dispatchEvent('drop', { dataTransfer: data });
  const files = page.getByTestId('take-files').locator('.file');
  await expect(files).toHaveCount(2);
  for (const name of ['Park.mp4', 'Park 2.mp4']) await expect(files.getByText(name, { exact: true })).toBeVisible();
});

test('an explicit subtitle choice survives a change of style and shape', async ({ page }) => {
  await page.goto('');
  await choose(page, TAKE);
  const subs = page.getByRole('group', { name: 'Subtitles' });
  await expect(subs.getByLabel('Only in Shorts')).toBeChecked();
  await subs.getByLabel('Off').check();
  await page.getByRole('radio', { name: /Vlog/ }).check();
  await expect(subs.getByLabel('Off')).toBeChecked();
  await page.getByRole('radio', { name: /^Upright/ }).check();
  await expect(subs.getByLabel('Off')).toBeChecked();
  await expect(subs.getByLabel('Only in Shorts')).toHaveCount(0);
  await expect(make(page)).toHaveAttribute('aria-disabled', 'false');
  await expect(page.getByTestId('saved')).toHaveText('Saved');
  const sent = page.waitForRequest((r) => r.method() === 'POST' && r.url().endsWith('/start') && r.postDataJSON().likely);
  await make(page).click();
  expect((await sent).postDataJSON()).not.toHaveProperty('subtitles');
});
