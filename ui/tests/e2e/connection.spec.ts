// The server goes away and comes back (#1148, behaviour 10), with a real one that is stopped and started on its port.
import { spawn, type ChildProcess } from 'node:child_process';
import { createInterface } from 'node:readline';
import { expect, test, type Page } from '@playwright/test';
import { runLine } from './util';

async function serve(port = 0): Promise<{ url: string; port: number; stop: () => Promise<void> }> {
  const p: ChildProcess = spawn(process.execPath, ['mock/server.mjs', '--port', String(port), '--token', 'e2e', '--speed', '1', '--signoff', '--ui', process.env.RUSHES_UI_DIST ?? 'dist'], { stdio: ['ignore', 'pipe', 'inherit'] });
  const line = await new Promise<string>((done) => createInterface({ input: p.stdout! }).once('line', done));
  const url = (JSON.parse(line) as { url: string }).url;
  return { url, port: Number(new URL(url).port), stop: () => new Promise((done) => { p.once('exit', () => done()); p.kill('SIGKILL'); }) };
}
const covered = (page: Page) => page.evaluate(() => {
  const line = [...document.querySelectorAll('.run-line, .run-line button, .status-strip')].map((e) => e.getBoundingClientRect());
  return [...document.querySelectorAll('.notice')].filter((n) => { const r = n.getBoundingClientRect(); return line.some((b) => r.left < b.right && r.right > b.left && r.top < b.bottom && r.bottom > b.top); }).length;
});

for (const [width, height] of [[1280, 800], [390, 844]] as const) {
  test(`one message while Rushes is gone, none when it is back, and everything is read again at ${width}`, async ({ browser }) => {
    let server = await serve();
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
      await expect(page.getByText('Building')).toHaveCount(0);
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
      await expect(runLine(page)).toHaveAttribute('data-line', 'ready', { timeout: 10_000 }); // read again: that run is over
      await expect(page.locator('.notice.error')).toHaveCount(0);
      await expect(page.getByText(/Connection to Rushes lost/)).toHaveCount(0);
    } finally { await context.close(); await server.stop(); }
  });
}
