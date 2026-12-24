// What the players show before anybody plays: a picture of the video, never a black frame of a fade or the newest live
// frame of the run (its end). And a moment of the recording for a part that is not in the video. The clip is made with
// ffmpeg, as VP9, which every Chromium plays.
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { expect, test, type Page } from '@playwright/test';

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
