// What is not known yet looks different from what is empty (#1148, behaviour 4 and 5).
import { expect, test, type Page } from '@playwright/test';

const T = '#/take/sample-take/talking-head/';
const EMPTY = /\b0 kept|No decisions yet|The waveform appears|No output is selected|coming soon|Nothing to review|Nothing made yet|Not started|No projects yet|too old|Select an output|No decision here|Worth a look \d|Unsure \d/;
const hold = (page: Page) => page.route(/\/(api|media)\//, () => undefined);

for (const [width, height] of [[1920, 1080], [1280, 800], [390, 844]] as const) {
  test(`with every answer held, the frame is there at once and nothing claims to be empty at ${width}`, async ({ page }) => {
    test.slow();
    await page.setViewportSize({ width, height });
    await page.routeWebSocket(/\/api\/events\//, () => undefined);
    for (const at of ['#/', `${T}review`, `${T}run`, `${T}outputs`, `${T}storyboard`, '#/new', '#/profiles', '#/styles', '#/hardware', '#/settings']) {
      await page.goto('about:blank');
      await hold(page);
      await page.goto(at, { waitUntil: 'commit' });
      await page.waitForFunction(() => !!document.getElementById('app')); // the page itself has come
      const from = Date.now();
      await expect(page.locator('.toolbar').first()).toBeVisible({ timeout: 500 });
      if (width > 600) await expect(page.locator('.sidebar')).toBeVisible({ timeout: 100 });
      expect(Date.now() - from).toBeLessThan(700);
      for (let n = 0; n < 6; n++) {
        expect(await page.locator('body').innerText(), at).not.toMatch(EMPTY);
        await page.waitForTimeout(250);
      }
      await page.unrouteAll({ behavior: 'ignoreErrors' });
    }
  });
}

test('a project whose answers take long says so after a while, then offers to try again', async ({ page }) => {
  await page.goto('#/');
  await expect(page.locator('article[data-take]').first()).toBeVisible();
  await page.route(/\/api\/takes\/sample-take\//, () => undefined);
  await page.routeWebSocket(/\/api\/events\//, () => undefined);
  await page.evaluate((h) => { location.hash = h; }, `${T}review`);
  const line = page.locator('.run-line');
  await expect(line).toHaveAttribute('data-line', 'blank');
  await expect(page.locator('.dl .grey .dec')).toHaveCount(6);
  await expect(line).toContainText('Still loading…', { timeout: 7000 });
  await expect(line).toContainText('Rushes does not answer.', { timeout: 12_000 });
  await expect(line.getByRole('button', { name: 'Try again' })).toBeVisible();
  expect(await page.locator('.col').innerText()).not.toMatch(EMPTY); // the sidebar knows the list already
});

test('when only the events of a run are stopped on the way, the server is not blamed for it', async ({ page }) => {
  await page.routeWebSocket(/\/api\/events\//, (ws) => void ws.close());
  await page.goto(`${T}run`);
  await expect(page.locator('.run-line')).toContainText('The progress does not get through.', { timeout: 15_000 });
  await expect(page.locator('body')).not.toContainText('Rushes does not answer');
});

test('before the choices were read nothing is called ready, and no server is called old', async ({ page }) => {
  await page.goto('#/');
  await expect(page.locator('article[data-take]').first()).toBeVisible();
  let go = () => {};
  const held = new Promise<void>((done) => { go = done; });
  await page.route(/\/feedback\?/, async (r) => { await held; await r.fallback(); });
  await page.evaluate((h) => { location.hash = h; }, `${T}review`);
  await page.waitForTimeout(1500);
  await expect(page.locator('.run-line')).toHaveAttribute('data-line', 'blank');
  await expect(page.locator('.statusbar')).not.toContainText('Ready');
  await expect(page.locator('body')).not.toContainText(/too old|No decision here|0 kept/);
  go();
  await expect(page.locator('.run-line')).toHaveAttribute('data-line', 'ready');
});
