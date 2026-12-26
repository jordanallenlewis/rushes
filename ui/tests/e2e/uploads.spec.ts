import { closeSync, mkdirSync, openSync, ftruncateSync } from 'node:fs';
import { createServer } from 'node:net';
import path from 'node:path';
import { expect, test, type Page, type TestInfo } from '@playwright/test';
import { startMock } from './mock';

// Footage on its way (#1148): it belongs to the app and not to the page it was added on, it outlives a server that goes
// away, the same file is not sent twice, and a project without footage stays in the list.
const MB = 1024 * 1024;
const RATE = 5 * MB; // bytes a second the mock takes

/** A file with nothing in it but its size. */
function footage(info: TestInfo, name: string, size: number, folder = '.'): string {
  const file = info.outputPath(folder, name);
  mkdirSync(path.dirname(file), { recursive: true });
  const fd = openSync(file, 'w');
  ftruncateSync(fd, size);
  closeSync(fd);
  return file;
}
const post = (page: Page, url: string, data: unknown) => page.request.post(url, { headers: { Authorization: 'Bearer e2e' }, data });
const pace = (page: Page, rate: number) => post(page, '__mock/upload', { rate });
const add = (page: Page, ...files: string[]) => page.locator('input[type=file]').setInputFiles(files);
const row = (page: Page, name = 'big.mp4') => page.locator('.file-list .file', { hasText: name });
const files = (page: Page) => page.getByTestId('take-files').getByRole('listitem');
/** The megabytes a text such as "16 of 57 MB" says have gone. */
const gone = async (at: ReturnType<Page['locator']>) => Number(/([\d.]+) of 57 MB/.exec(await at.innerText())?.[1] ?? NaN);

async function start(page: Page, name: string): Promise<void> {
  await page.goto('#/new');
  await page.getByLabel('Project name').fill(name);
  await page.getByRole('button', { name: 'Create folder' }).click();
  await expect(page.getByRole('button', { name: 'Choose files' })).toBeVisible();
}
const card = (page: Page, name: string) => page.locator(`article[data-take="${name}"]`);

test.beforeEach(async ({ page }) => { await pace(page, RATE); });

test('an upload goes on while another page is open, is counted there, and is one ready file at the end', async ({ page }, info) => {
  await start(page, 'Leaving');
  const sent = new Set<string>();
  page.on('request', (r) => { if (r.method() === 'PUT') sent.add(r.headers()['content-range']); });
  await add(page, footage(info, 'big.mp4', 57 * MB));
  await expect(row(page)).toContainText(/\d+ of 57 MB · (about \d+ s|under 10 s) left/);
  await expect(row(page).getByRole('button', { name: 'Cancel big.mp4' })).toBeVisible();
  const before = await gone(row(page));

  await page.evaluate(() => { location.hash = '#/settings'; });
  await expect(page.getByRole('heading', { name: 'Settings' }).first()).toBeVisible();
  const tasks = page.locator('.sidebar').getByRole('button', { name: 'Tasks: 1 file on the way' });
  await expect(tasks.locator('.count')).toHaveText('1');
  await tasks.click();
  const popover = page.getByRole('dialog', { name: 'Background tasks' });
  await expect(popover.locator('[data-upload="big.mp4"]')).toContainText(/of 57 MB/);
  await expect(popover.getByRole('button', { name: 'Cancel big.mp4' })).toBeVisible();
  await popover.getByRole('button', { name: /^big\.mp4/ }).click();

  await expect(row(page)).toHaveCount(1);
  await expect.poll(() => gone(row(page))).toBeGreaterThan(before);
  await expect(files(page)).toHaveCount(1, { timeout: 25_000 });
  await expect(files(page)).toContainText(/big\.mp4.*57 MB.*ready/);
  await expect(row(page)).toHaveCount(0);
  await expect(page.locator('.sidebar').getByRole('button', { name: 'Tasks: nothing running' })).toBeVisible();
  expect(sent.size).toBe(8); // each part of the file went once
});

test('the browser asks before the tab closes only while a file is on its way', async ({ page }, info) => {
  const asks = () => page.evaluate(() => { const e = new Event('beforeunload', { cancelable: true }); window.dispatchEvent(e); return e.defaultPrevented; });
  await start(page, 'Closing');
  expect(await asks()).toBe(false);
  await add(page, footage(info, 'big.mp4', 57 * MB));
  await expect(row(page)).toContainText('of 57 MB');
  await page.evaluate(() => { location.hash = '#/'; });
  await expect(card(page, 'Closing')).toBeVisible();
  expect(await asks()).toBe(true);
  await page.evaluate(() => { location.hash = '#/new/Closing'; });
  await row(page).getByRole('button', { name: 'Cancel big.mp4' }).click();
  await expect(row(page)).toHaveCount(0);
  expect(await asks()).toBe(false);
});

test('the same file again is "Already here", and another file under its name says what to do', async ({ page }, info) => {
  await start(page, 'Again');
  const puts: string[] = [];
  page.on('request', (r) => { if (r.method() === 'PUT') puts.push(r.url()); });
  const big = footage(info, 'big.mp4', 57 * MB), small = footage(info, 'cut.mp4', 2 * MB);
  await add(page, small);
  await expect(files(page)).toContainText(/cut\.mp4.*ready/);
  expect(puts).toHaveLength(1);
  await add(page, small);
  await expect(files(page)).toHaveCount(1);
  await expect(files(page)).toContainText('Already here');
  await expect(page.getByRole('alert')).toHaveCount(0);
  await expect(page.locator('.file-list .file')).toHaveCount(0);
  expect(puts).toHaveLength(1);

  await add(page, big);
  await expect(row(page)).toContainText('of 57 MB');
  await add(page, big); // on its way
  await expect(row(page)).toHaveCount(1);
  await expect(row(page)).toContainText('Already here');
  await expect(page.getByRole('alert')).toHaveCount(0);

  await add(page, footage(info, 'cut.mp4', 3 * MB, 'other'));
  await expect(page.locator('.file-list').getByRole('alert')).toHaveText('Another cut.mp4 is already in this project. Rename this one, then add it again.');
  await page.getByRole('button', { name: 'Remove cut.mp4 from this list' }).click();
  await expect(page.locator('.file-list').getByRole('alert')).toHaveCount(0);
  await expect(files(page).filter({ hasText: 'cut.mp4' })).toHaveCount(1);
  expect(puts.filter((u) => u.includes('cut.mp4'))).toHaveLength(1);
});

test('after a reload the same file goes on, and another one under its name never ends up in the same file', async ({ page }, info) => {
  await start(page, 'Names');
  const ranges: string[] = [];
  page.on('request', (r) => { if (r.method() === 'PUT') ranges.push(r.headers()['content-range']); });
  const first = footage(info, 'big.mp4', 57 * MB, 'a');
  await add(page, first);
  await expect.poll(() => gone(row(page)), { timeout: 20_000 }).toBeGreaterThan(9);
  await page.reload();
  await expect(page.locator('.file-list')).toContainText('big.mp4 was not sent to its end. Add it again: it goes on where it stopped.');
  let from = ranges.length;
  await add(page, first);
  await expect.poll(() => ranges.length).toBeGreaterThan(from);
  expect(ranges[from]).toMatch(/^bytes [1-9]/); // the same one goes on
  await expect.poll(() => gone(row(page)), { timeout: 20_000 }).toBeGreaterThan(17);
  await page.reload();
  from = ranges.length;
  await pace(page, 40 * MB);
  await add(page, footage(info, 'big.mp4', 60 * MB, 'b'));
  await expect.poll(() => ranges.length, { timeout: 15_000 }).toBeGreaterThan(from); // once the first one is surely not being sent any more
  expect(ranges[from]).toMatch(/^bytes 0-/); // another one starts at its first byte
  await expect(files(page)).toContainText(/big\.mp4.*60 MB.*ready/, { timeout: 25_000 });
});

test('two windows that send two recordings of one name never make one file of them', async ({ page, context }, info) => {
  await start(page, 'Two');
  await add(page, footage(info, 'big.mp4', 57 * MB, 'a'));
  await expect.poll(() => gone(row(page)), { timeout: 20_000 }).toBeGreaterThan(9);
  const other = await context.newPage();
  await other.goto(page.url());
  await expect(other.getByRole('button', { name: 'Choose files' })).toBeVisible();
  await add(other, footage(info, 'big.mp4', 60 * MB, 'b'));
  await expect(other.locator('.file-list').getByRole('alert')).toContainText('Rename this one, then add it again.', { timeout: 20_000 });
  await expect(files(page)).toContainText(/big\.mp4.*57 MB.*ready/, { timeout: 25_000 });
});

test('a server that goes away pauses the upload, and it goes on where it was', async ({ browser }, info) => {
  test.setTimeout(90_000);
  const port = await new Promise<number>((done) => { const s = createServer().listen(0, '127.0.0.1', () => { const { port: p } = s.address() as { port: number }; s.close(() => done(p)); }); });
  const flags = ['--upload-rate', String(RATE), '--keep-in', info.outputPath('kept.json')];
  let server = await startMock(flags, port);
  const context = await browser.newContext({ baseURL: server.url });
  try {
    const page = await context.newPage();
    await page.goto(server.url);
    await start(page, 'Away');
    const ranges: string[] = [];
    page.on('request', (r) => { if (r.method() === 'PUT') ranges.push(r.headers()['content-range']); });
    await add(page, footage(info, 'big.mp4', 57 * MB));
    await expect.poll(() => gone(row(page)), { timeout: 20_000 }).toBeGreaterThan(16);
    server.stop();
    await expect(row(page)).toContainText(/Paused at \d+ MB, goes on by itself/);
    await expect(row(page).getByRole('button', { name: 'Cancel big.mp4' })).toBeVisible();
    await page.waitForTimeout(18_000); // longer than its five tries once took
    await expect(row(page)).toContainText(/Paused at \d+ MB, goes on by itself/);
    const paused = Number(/Paused at (\d+)/.exec(await row(page).innerText())![1]);
    expect(paused).toBeGreaterThanOrEqual(8);
    const before = ranges.length;
    server = await startMock(flags, port);
    await expect(files(page)).toContainText(/big\.mp4.*57 MB.*ready/, { timeout: 30_000 });
    await expect(files(page)).toHaveCount(1);
    const first = Number(/bytes (\d+)-/.exec(ranges[before])![1]);
    expect(first).toBeGreaterThanOrEqual(paused * MB); // nothing is sent twice

    // cancelled while it is paused: it goes at once, and what had arrived goes when the server is back
    await add(page, footage(info, 'second.mp4', 57 * MB));
    await expect.poll(() => gone(row(page, 'second.mp4')), { timeout: 20_000 }).toBeGreaterThan(9);
    server.stop();
    await expect(row(page, 'second.mp4')).toContainText('goes on by itself');
    await row(page, 'second.mp4').getByRole('button', { name: 'Cancel second.mp4' }).click();
    await expect(row(page, 'second.mp4')).toHaveCount(0);
    server = await startMock(flags, port);
    const left = async () => (await (await page.request.get(`http://127.0.0.1:${port}/api/takes/Away/upload/second.mp4`, { headers: { Authorization: 'Bearer e2e' } })).json()).data.offset;
    await expect.poll(left, { timeout: 15_000 }).toBe(0);
  } finally {
    await context.close();
    server.stop();
  }
});

test('Finish later keeps the project in the list, with its footage on the way, and its name goes on with it', async ({ page }, info) => {
  await start(page, 'Shoot');
  await page.getByRole('link', { name: 'Finish later' }).click();
  await expect(card(page, 'Shoot').getByTestId('project-status')).toHaveText('No footage yet');
  await card(page, 'Shoot').getByRole('button', { name: 'Add footage', exact: true }).click();
  await add(page, footage(info, 'big.mp4', 57 * MB));
  await expect(row(page)).toContainText('of 57 MB');
  await page.getByRole('link', { name: 'Finish later' }).click();
  await expect(card(page, 'Shoot').getByTestId('project-status')).toHaveText('Sending footage');
  await expect(card(page, 'Shoot')).toContainText(/\d+ of 57 MB/);

  await page.goto('#/new');
  await page.getByLabel('Project name').fill('Shoot');
  await expect(page.getByText('You already started Shoot.')).toBeVisible();
  await page.getByRole('button', { name: 'Continue it' }).click();
  await expect(page).toHaveURL(/#\/new\/Shoot$/);
  await expect(page.getByRole('heading', { name: 'Add footage' })).toBeFocused();
  await expect(page.locator('.btn.primary')).toHaveCount(1);

  // a folder that is no project of this kind keeps its question
  await page.evaluate(() => { location.hash = '#/new'; });
  await page.getByLabel('Project name').fill('sample-take');
  await page.getByRole('button', { name: 'Create folder' }).click();
  await expect(page.getByText('A folder called sample-take already exists.')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Use it' })).toBeVisible();
});

test('a project that never ran can be deleted, and Undo brings it back', async ({ page }, info) => {
  await start(page, 'Gone');
  await add(page, footage(info, 'big.mp4', 57 * MB));
  await expect(row(page)).toContainText('of 57 MB');
  await page.getByRole('link', { name: 'Finish later' }).click();
  await card(page, 'Gone').getByRole('button', { name: 'More for Gone' }).click();
  await page.getByRole('menuitem', { name: 'Delete' }).click();
  const ask = page.getByRole('alertdialog', { name: 'Delete Gone?' });
  await expect(ask).toContainText('There is no footage in it yet.');
  await ask.getByRole('button', { name: 'Delete project' }).click();
  await expect(card(page, 'Gone')).toHaveCount(0);
  await expect(page.locator('.sidebar').getByRole('button', { name: 'Tasks: nothing running' })).toBeVisible();
  await page.getByRole('button', { name: 'Undo' }).click();
  await expect(card(page, 'Gone').getByTestId('project-status')).toHaveText('No footage yet');

  // with footage in it nothing is deleted: the card goes, the files stay
  await pace(page, 0);
  await card(page, 'Gone').getByRole('button', { name: 'Add footage', exact: true }).click();
  await add(page, footage(info, 'cut.mp4', 2 * MB));
  await expect(files(page)).toContainText(/cut\.mp4.*ready/);
  await page.getByRole('link', { name: 'Finish later' }).click();
  await card(page, 'Gone').getByRole('button', { name: 'More for Gone' }).click();
  await page.getByRole('menuitem', { name: 'Delete' }).click();
  await expect(ask).toContainText('Its footage stays in the project folder.');
  await ask.getByRole('button', { name: 'Delete project' }).click();
  await expect(card(page, 'Gone')).toHaveCount(0);
  const kept = await (await page.request.get('api/takes/Gone/files', { headers: { Authorization: 'Bearer e2e' } })).json();
  expect(kept.data.files.map((f: { name: string }) => f.name)).toEqual(['cut.mp4']);
});

test('on a phone and with the keyboard only', async ({ page }, info) => {
  page.on('filechooser', () => undefined); // the browser hands the dialog to the test from here on, not a moment after the key
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('#/new');
  const name = page.getByLabel('Project name');
  await expect(name).toBeFocused();
  await name.fill('Pocket');
  await name.press('Enter');
  await expect(page.getByRole('heading', { name: 'Add footage' })).toBeFocused();
  const choose = page.getByRole('button', { name: 'Choose files' });
  for (let n = 0; n < 5 && !(await choose.evaluate((el) => el === document.activeElement)); n++) await page.keyboard.press('Tab');
  const picker = page.waitForEvent('filechooser');
  await page.keyboard.press('Enter');
  await (await picker).setFiles([footage(info, 'big.mp4', 57 * MB), footage(info, 'a very long name of a recording from the second camera.mp4', 57 * MB)]);
  await expect(row(page, 'second camera')).toContainText('0 of 57 MB · waiting');
  await expect(row(page)).toContainText(/left/);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  const cancel = row(page).getByRole('button', { name: 'Cancel big.mp4' });
  const [name1, cancel1] = [(await row(page).locator('.name').boundingBox())!, (await cancel.boundingBox())!];
  expect(Math.abs(name1.y + name1.height / 2 - cancel1.y - cancel1.height / 2)).toBeLessThan(4); // beside the name
  expect(await page.locator('.file-list').evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
  await cancel.focus();
  await page.keyboard.press('Enter');
  await expect(row(page)).toHaveCount(0);
  const next = row(page, 'second camera').getByRole('button', { name: /^Cancel/ });
  await expect(next).toBeFocused(); // the focus is not lost with the row
  await expect(row(page, 'second camera')).not.toContainText('waiting');
  await page.keyboard.press('Enter');
  await expect(choose).toBeFocused();
});
