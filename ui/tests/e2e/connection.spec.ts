// The server goes away and comes back (#1148, behaviour 10), with a real one that is stopped and started on its port.
import { spawn, type ChildProcess } from 'node:child_process';
import { createServer } from 'node:net';
import { createInterface } from 'node:readline';
import { expect, test, type Page } from '@playwright/test';
import { runLine } from './util';

/** A port of its own: the cookie of a page carries its number, so the server that comes back has to be on the same. */
const freePort = () => new Promise<number>((done) => { const s = createServer(); s.listen(0, '127.0.0.1', () => { const { port } = s.address() as { port: number }; s.close(() => done(port)); }); });
async function serve(port: number): Promise<{ url: string; port: number; stop: () => Promise<void> }> {
  const p: ChildProcess = spawn(process.execPath, ['mock/server.mjs', '--port', String(port), '--token', 'e2e', '--speed', '1', '--signoff', '--ui', process.env.RUSHES_UI_DIST ?? 'dist'], { stdio: ['ignore', 'pipe', 'inherit'] });
  const line = await new Promise<string>((done) => createInterface({ input: p.stdout! }).once('line', done));
  const url = (JSON.parse(line) as { url: string }).url;
  return { url, port: Number(new URL(url).port), stop: () => new Promise((done) => { if (p.exitCode !== null || p.signalCode !== null) return done(); p.once('exit', () => done()); p.kill('SIGKILL'); }) };
}
const covered = (page: Page) => page.evaluate(() => {
  const line = [...document.querySelectorAll('.run-line, .run-line button, .status-strip')].map((e) => e.getBoundingClientRect());
  return [...document.querySelectorAll('.notice')].filter((n) => { const r = n.getBoundingClientRect(); return line.some((b) => r.left < b.right && r.right > b.left && r.top < b.bottom && r.bottom > b.top); }).length;
});

for (const [width, height] of [[1280, 800], [390, 844]] as const) {
  test(`one message while Rushes is gone, none when it is back, and everything is read again at ${width}`, async ({ browser }) => {
    test.slow(); // it waits out the real seconds of a lost connection
    let server = await serve(await freePort());
    const context = await browser.newContext({ baseURL: server.url, viewport: { width, height }, colorScheme: 'dark' });
    const page = await context.newPage();
    try {
      await page.goto(server.url + '#/take/sample-take/talking-head/run');
      await expect(runLine(page)).toHaveAttribute('data-line', 'ready');
      await page.evaluate(() => fetch('api/takes/sample-take/run', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ profile: 'talking-head' }) }));
      await expect(runLine(page).getByRole('button', { name: 'Pause' })).toBeVisible();
      await server.stop();
      await expect(runLine(page)).toContainText('Connection to Rushes lost. Trying again…', { timeout: 6000 });
      await expect(runLine(page).getByRole('button')).toHaveCount(0); // no Pause that could not pause
      await expect(page.locator('.col').getByText('Building').locator('visible=true')).toHaveCount(0);
      // a person tries things: still one message
      await page.getByRole('tab', { name: 'Review' }).locator('visible=true').first().click();
      await page.getByRole('tab', { name: 'Outputs' }).locator('visible=true').first().click();
      await page.getByRole('tab', { name: 'Run' }).locator('visible=true').first().click();
      await page.waitForTimeout(1500);
      await expect(page.locator('.notice.error')).toHaveCount(0);
      await expect(page.getByText(/not reachable|did not answer/)).toHaveCount(0);
      await expect(runLine(page)).toContainText('Is Rushes still running?', { timeout: 18_000 });
      await expect(runLine(page).getByRole('button', { name: 'Try again' })).toBeVisible();
      expect(await covered(page)).toBe(0);
      server = await serve(server.port);
      await runLine(page).getByRole('button', { name: 'Try again' }).click();
      await expect(runLine(page)).toContainText('Connected again');
      const said = Date.now();
      await expect(runLine(page)).not.toContainText('Connected again', { timeout: 6000 });
      expect(Date.now() - said).toBeGreaterThan(2500); // long enough to read
      await expect(runLine(page)).toHaveAttribute('data-line', 'ready', { timeout: 10_000 }); // read again: that run is over
      await expect(page.locator('.notice.error')).toHaveCount(0);
      await expect(page.getByText(/Connection to Rushes lost/)).toHaveCount(0);
    } finally { await context.close(); await server.stop(); }
  });
}

test('a server that was started again with another key is told apart: the page says how to go on, once', async ({ page }) => {
  await page.goto('#/take/sample-take/talking-head/review');
  await expect(runLine(page)).toHaveAttribute('data-line', 'ready');
  await page.route(/\/api\//, (r) => r.fulfill({ status: 401, json: { rushes_json: 1, command: 'x', ok: false, data: null, warnings: [], error: { kind: 'usage', message: 'missing or wrong token', fix: '' } } }));
  await page.route('**/api/runs', (r) => r.abort());
  await expect(runLine(page)).toContainText('This address is no longer valid.', { timeout: 10_000 });
  await expect(page.getByText('This address is no longer valid.')).toHaveCount(1);
  await expect(runLine(page).getByRole('button')).toHaveCount(0);
});

test('while Rushes is gone, what needs it rests on every page, and a message waits in line and goes out afterwards', async ({ browser }) => {
  let server = await serve(await freePort());
  const context = await browser.newContext({ baseURL: server.url, viewport: { width: 1600, height: 1000 }, colorScheme: 'dark' });
  const page = await context.newPage();
  try {
    await page.goto(server.url + '#/take/sample-take/talking-head/run');
    await expect(runLine(page)).toHaveAttribute('data-line', 'ready');
    const second = await context.newPage();
    await second.goto(server.url);
    const act = second.locator('article[data-take="obs-take"] .btn').first();
    await expect(act).toBeEnabled();
    await server.stop();
    await expect(second.locator('.lost')).toContainText('Connection to Rushes lost.', { timeout: 12_000 }); // the list asks every few seconds
    await expect(act).toHaveAttribute('aria-disabled', 'true');
    await act.focus();
    await second.keyboard.press('Enter');
    await expect(second).toHaveURL(/\/(#\/)?$|\?t=e2e$/); // it did nothing
    await expect(runLine(page)).toContainText('Connection to Rushes lost.', { timeout: 6000 });
    const box = page.getByLabel('Message to Rushes');
    await box.fill('Why this opening?');
    await box.press('Enter');
    const mine = page.getByRole('log').locator('.you').filter({ hasText: 'Why this opening?' });
    await expect(mine).toContainText('Queued');
    server = await serve(server.port);
    await expect(second.locator('.lost')).toHaveCount(0, { timeout: 20_000 });
    await expect(act).not.toHaveAttribute('aria-disabled', 'true');
    await expect(mine).toHaveCount(1, { timeout: 20_000 });
    await expect(mine).not.toContainText('Queued');
  } finally { await context.close(); await server.stop(); }
});
