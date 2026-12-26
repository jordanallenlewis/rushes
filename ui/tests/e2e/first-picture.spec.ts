// What the players show before anybody plays: a picture of the video, never a black frame of a fade or the newest live
// frame of the run (its end). And a moment of the recording for a part that is not in the video. The clip is made with
// ffmpeg, as VP9, which every Chromium plays.
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { expect, test, type Page } from '@playwright/test';
import { detailX, seekOverview } from './util';

let clip: Buffer;
test.beforeAll(async ({}, info) => {
  mkdirSync(info.project.outputDir, { recursive: true });
  const file = join(info.project.outputDir, `fade-${info.workerIndex}.webm`);
  execFileSync('ffmpeg', ['-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=0xd0a040:s=320x180:r=30:d=6', '-vf', 'fade=t=in:st=0:d=0.8', '-c:v', 'libvpx-vp9', '-deadline', 'realtime', '-cpu-used', '8', '-g', '15', '-threads', '2', file]);
  clip = readFileSync(file);
});

async function playable(page: Page) {
  await page.route(/\/media\/[^/]+\/[^/]+\/(master|draft)/, (route) => {
    const range = /bytes=(\d+)-(\d*)/.exec(route.request().headers().range ?? '');
    const from = range ? Number(range[1]) : 0;
    const to = range?.[2] ? Math.min(Number(range[2]), clip.length - 1) : clip.length - 1;
    return route.fulfill({
      status: range ? 206 : 200, body: clip.subarray(from, to + 1),
      headers: { 'Content-Type': 'video/webm', 'Accept-Ranges': 'bytes', ...(range ? { 'Content-Range': `bytes ${from}-${to}/${clip.length}` } : {}) },
    });
  });
}
/** The recording's place and length, which the server reads from the file: the mock lists its name only. */
async function measured(page: Page) {
  await page.route(/\/api\/takes(\?|$)/, async (route) => {
    const res = await route.fetch();
    const json = await res.json();
    for (const t of json.data) if (t.take === 'sample-take') t.sources = [{ file: 'take.mp4', role: 'main', duration: 51.03, width: 1920, height: 1080 }];
    await route.fulfill({ response: res, json });
  });
}
/** The mean light of what the player area shows. */
const light = async (page: Page) => {
  const png = (await page.locator('.stage').screenshot()).toString('base64');
  return page.evaluate(async (data) => {
    const img = new Image();
    img.src = `data:image/png;base64,${data}`;
    await img.decode();
    const c = document.createElement('canvas');
    [c.width, c.height] = [32, 18];
    const x = c.getContext('2d')!;
    x.drawImage(img, 0, 0, 32, 18);
    const px = x.getImageData(12, 6, 8, 6).data;
    let sum = 0;
    for (let i = 0; i < px.length; i += 4) sum += (px[i] + px[i + 1] + px[i + 2]) / 3;
    return sum / (px.length / 4);
  }, png);
};

for (const view of ['review', 'outputs']) {
  test(`${view} opens on a picture of the video, not on the black frame it fades up from`, async ({ page }) => {
    await playable(page);
    const end: string[] = [];
    page.on('request', (r) => { if (/live\/render\.jpg/.test(r.url())) end.push(r.url()); });
    await page.goto(`#/take/sample-take/talking-head/${view}`);
    const first = page.getByTestId('first-picture');
    await expect(first).toBeVisible();
    await expect.poll(() => light(page)).toBeGreaterThan(90);
    if (view === 'review') expect(end).toEqual([]); // the newest live frame is the end of the video
    await page.getByRole('button', { name: 'Play', exact: true }).click();
    await expect(first).toHaveCount(0); // from here on it is the video itself
  });
}

test('the panel beside an output names its folder; only a copy has the whole path', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  await page.goto('#/take/sample-take/talking-head/outputs');
  const about = page.locator('.about');
  await expect(about.locator('dd.path')).toHaveText('talking-head/out');
  await expect(about).not.toContainText('_rushes');
  await page.keyboard.press('Control+Shift+C');
  await expect(page.getByRole('status').filter({ hasText: 'Copied the path' })).toBeVisible();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toMatch(/_rushes.*talking-head.*master\.mp4$/);
});

test('a pulled edge shows the recording at its new place, until the playhead moves', async ({ page }) => {
  await measured(page);
  await page.goto('#/take/sample-take/talking-head/review');
  await page.getByRole('button', { name: 'Edit cuts' }).click();
  await seekOverview(page, 16.4);
  const h = (await page.getByRole('button', { name: 'Drag the start of piece 5' }).boundingBox())!;
  await page.mouse.move(h.x + h.width / 2, h.y + h.height / 2);
  await page.mouse.down();
  await page.mouse.move(await detailX(page, 16.4), h.y + h.height / 2, { steps: 6 });
  await page.mouse.up();
  const rec = page.getByTestId('source-picture');
  await expect(rec).toBeVisible();
  await expect(rec).toContainText(/Recording 0:3\d\.\d+, the new start/);
  await expect(rec.locator('img')).toHaveAttribute('src', /source\/take\.mp4\/poster\.jpg\?.*at=3\d/);
  await page.keyboard.press('Control+z'); // the edge is back: so is the video
  await expect(rec).toHaveCount(0);
});

test('a left-out part in source time says why it is out and can be brought back', async ({ page }) => {
  await measured(page);
  await page.goto('#/take/sample-take/talking-head/review');
  await page.getByRole('button', { name: 'Source time' }).click();
  const over = page.getByTestId('overview');
  await expect(over).toHaveAttribute('data-view', 'source');
  const press = async (says: string, n = 0) => {
    const part = over.locator(`.blk.gone[data-says="${says}"]`).nth(n);
    await expect.poll(async () => (await part.boundingBox())!.width).toBeGreaterThan(4);
    await page.waitForTimeout(400); // the blocks have slid to their places
    const b = (await part.boundingBox())!;
    await page.mouse.click(b.x + b.width / 2, b.y + b.height / 2);
  };
  const note = page.getByRole('dialog', { name: 'Left out of the video' });
  await press('Cut: says it again later');
  await expect(note).toContainText('Cut: says it again later.');
  await expect(note).toContainText('“The first thing you need to kn');
  await expect(page.getByTestId('source-picture')).toContainText('not in the video');
  await page.keyboard.press('Escape');
  await expect(note).toHaveCount(0);
  await expect(page.getByTestId('source-picture')).toHaveCount(0);
  await press('Cut: says it again later');
  await note.getByRole('button', { name: /What stays: “The first thing you need to know is”/ }).click();
  await expect(note).toHaveCount(0);
  await expect(page.getByRole('slider', { name: 'Playhead' })).toHaveAttribute('aria-valuetext', /^0:07\.9/);
  await press('Cut: says it again later');
  await note.getByRole('button', { name: 'Bring it back' }).click();
  await expect(note).toHaveCount(0);
  await expect(page.getByRole('region', { name: 'Shape the video' })).toContainText(/Piece \d ends \d+\.\d\d s later: brings back/);
  await expect(page.getByTestId('source-picture')).toContainText('the new end');
});
