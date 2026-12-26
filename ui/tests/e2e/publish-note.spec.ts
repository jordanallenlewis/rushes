import { expect, test, type Page } from '@playwright/test';

// #1117: a run that ended at the check leaves the title, the description, the chapters and the thumbnails of the edit
// before. SHOT=<path prefix> saves the pictures the page was checked with.
const RUN = '#/take/sample-take/talking-head';
const WHY = 'the title, the description, the chapters and the thumbnails are from a different edit than the finished video';
const shot = async (page: Page, name: string) => { if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-${name}.png` }); };

/** The mock approves no storyboard; a real server does, and a page that then asked for one would update nothing. */
test.beforeEach(async ({ page }) => {
  await page.route('**/api/contract', async (route) => {
    const got = await (await route.fetch()).json();
    got.data.serve.capabilities.storyboard_approval = true;
    await route.fulfill({ json: got });
  });
});

/** The server says it until `now()` is null. */
async function says(page: Page, now: () => string | null) {
  await page.route(/\/api\/takes\/sample-take\/status/, async (route) => {
    const r = await route.fetch();
    const body = await r.json();
    const why = now();
    if (why && body.data) body.data.publish_outdated = { why, fix: 'rushes run sample-take --only package thumbnails', run: { only: ['package', 'thumbnails'] } };
    await route.fulfill({ response: r, json: body });
  });
}

test('the Run and Outputs pages say what is not of the finished video, and one button brings it up to date', async ({ page }) => {
  let why: string | null = WHY;
  let asked: Record<string, unknown> | null = null;
  await says(page, () => why);
  await page.route(/\/api\/takes\/sample-take\/run(\?|$)/, async (route) => {
    asked = route.request().postDataJSON();
    why = null;
    await route.fulfill({ status: 202, json: { ok: true, data: { run_id: 'r1', take: 'sample-take', profile: 'talking-head', state: 'running' } } });
  });
  const note = page.getByTestId('publish-outdated');
  await page.goto(`${RUN}/run`);
  await expect(note).toBeVisible();
  await shot(page, 'run');
  await page.goto(`${RUN}/outputs`);
  await expect(note).toContainText('Not ready to publish. The title, the description, the chapters and the thumbnails are from a different edit than the finished video.');
  await expect(page.getByRole('navigation', { name: 'Outputs' }).locator('[data-output]').first()).toBeVisible();
  await shot(page, 'outputs');
  const box = (await note.boundingBox())!;
  expect(box.x + box.width).toBeLessThanOrEqual(page.viewportSize()!.width);
  await note.getByRole('button', { name: 'Bring them up to date' }).click();
  await expect.poll(() => asked).not.toBeNull();
  expect(asked!).toMatchObject({ profile: 'talking-head', only: ['package', 'thumbnails'] });
  expect(asked!).not.toHaveProperty('copilot');
  expect(asked!).not.toHaveProperty('storyboard'); // it would wait for an approval and update nothing
});

test('Outputs says that changes wait, also those made while the page is open', async ({ page }) => {
  const why = 'your last changes wait for the next run, so this video does not have them yet';
  let waits = false;
  let asked: Record<string, unknown> | null = null;
  await page.route(/\/api\/takes\/sample-take\/status/, async (route) => {
    const r = await route.fetch();
    const body = await r.json();
    if (waits && body.data) body.data.publish_waits = { why, fix: 'rushes run sample-take', run: {} };
    await route.fulfill({ response: r, json: body });
  });
  await page.route(/\/api\/takes\/sample-take\/run(\?|$)/, async (route) => {
    asked = route.request().postDataJSON();
    await route.fulfill({ status: 202, json: { ok: true, data: { run_id: 'r1', take: 'sample-take', profile: 'talking-head', state: 'running' } } });
  });
  const note = page.getByTestId('publish-waits');
  await page.goto(`${RUN}/run`);
  await expect(page.locator('.phases button').first()).toBeVisible();
  waits = true;
  await page.evaluate((hash) => { location.hash = hash; }, `${RUN}/outputs`);
  await expect(note).toContainText('Your last changes wait for the next run, so this video does not have them yet.');
  await shot(page, 'waits');
  await note.getByRole('button', { name: 'Update the video' }).click();
  await expect.poll(() => asked).not.toBeNull();
  expect(asked!).not.toHaveProperty('only');
  expect(asked!).not.toHaveProperty('storyboard');
});

test('nothing is said about a video whose text is its own', async ({ page }) => {
  await page.goto(`${RUN}/outputs`);
  await expect(page.getByRole('navigation', { name: 'Outputs' }).locator('[data-output]').first()).toBeVisible();
  await expect(page.getByTestId('publish-outdated')).toHaveCount(0);
});
