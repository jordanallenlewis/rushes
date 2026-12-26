import { expect, test, type Page } from '@playwright/test';
import { readFileSync } from 'node:fs';

test.use({ colorScheme: 'dark', deviceScaleFactor: 2 });

const take = 'sample-take';
const profile = 'talking-head';
const frame = readFileSync('../docs/assets/thumbs-target/nasa-ice-age/plate.jpg').toString('base64');
const stages = ['ingest', 'matte', 'skin', 'cut', 'audio', 'render', 'qa'];
const unneeded = { matte: 'Turned off in this style', skin: 'Turned off in this style' };
const envelope = (data: unknown) => ({ rushes_json: 1, command: 'mock', ok: true, data, warnings: [] });

async function open(page: Page, state: 'running' | 'before' | 'failed' | 'finished', vertical = false) {
  const live = state === 'running' || state === 'before';
  const started = Date.now() / 1000 - 15;
  const active = { take, profile, started, state: 'running', run_id: 'ride', events_run: 'ride', argv: [] };
  await page.route(/\/api\/runs(\?|$)/, r => r.fulfill({ json: envelope(live ? [active] : []) }));
  await page.route(/\/api\/takes\/sample-take\/status/, r => r.fulfill({ json: envelope({
    take, profile, unneeded, stages: Object.fromEntries(stages.map(n => [n, { secs: n in unneeded ? 600 : 20 }])),
  }) }));
  await page.route(/\/live\/cut\.jpg/, r => r.fulfill({ contentType: 'image/svg+xml',
    body: `<svg xmlns="http://www.w3.org/2000/svg" width="${vertical ? 405 : 1280}" height="720"><image width="100%" height="100%" preserveAspectRatio="xMidYMid slice" href="data:image/jpeg;base64,${frame}"/></svg>` }));
  await page.routeWebSocket(/\/api\/events\/sample-take/, socket => {
    let seq = 0;
    const send = (type: string, stage: string | null, extra = {}) => socket.send(JSON.stringify({
      schema: 'rushes.event/1', run: 'ride', seq: seq++, t: started + seq, type, stage, ...extra,
    }));
    send('run_start', null, { take, profile, stages, unneeded, cut_mode: 'highlights' });
    for (const [index, name] of stages.entries()) {
      send('start', name, { index, of: stages.length });
      if (name === 'cut') {
        send('progress', name, { fraction: 0.5, eta_s: 10 });
        send('decided', name, { message: 'chapter titles', chosen: { tier: 'rules' }, reason: 'plan.llm = false' });
        if (state !== 'before') send('frame', name, { seq, t_out: 12, path: 'work/frame.jpg' });
        if (live) break;
        if (state === 'failed') {
          send('error', name, { kind: 'stage_failed', detail: 'A recording could not be read.', message: 'Read failed', fix: '' });
          send('run_end', null, { ok: false, failed: name, secs: 14 });
          break;
        }
      }
      if (name === 'qa') send('gate', name, { gate: 'duration', ok: true });
      send('done', name, { cache: name in unneeded ? 'skip' : 'miss', secs: 10 });
    }
    if (state === 'finished') send('run_end', null, { ok: true, failed: null, secs: 50 });
  });
  await page.goto('#/take/sample-take/talking-head/run');
  await expect(page.locator('.run-view .preview img, .run-view .preview video')).toBeVisible();
  await page.evaluate(() => document.fonts.ready);
}
async function capture(page: Page, name: string) {
  if (process.env.RUN_SHOTS) await page.screenshot({ path: `${process.env.RUN_SHOTS}/${name}.png`, animations: 'disabled' });
}
async function fits(page: Page) {
  const video = (await page.locator('.run-view > .preview').boundingBox())!;
  // The finished video has its own controls, so the timeline is only there before that.
  const timeline = (await page.locator('.scrub').count()) ? (await page.locator('.scrub').boundingBox())! : { y: page.viewportSize()!.height, height: 0 };
  expect(video.height).toBeGreaterThan(100);
  expect(video.y + video.height).toBeLessThanOrEqual(timeline.y);
  expect(timeline.y + timeline.height).toBeLessThanOrEqual(page.viewportSize()!.height);
  const panel = page.locator('.side .agent-panel:visible'); // on a phone the conversation is a sheet of its own
  if (await panel.count()) {
    const box = (await panel.boundingBox())!;
    expect(box.x >= video.x + video.width || box.y >= timeline.y + timeline.height).toBeTruthy();
  }
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await expect(page.locator('body')).not.toContainText(/Evening the skin|Separating you|plan\.llm|tier rules|Running (broll|moves|sfx|chapterstrip|cards)/);
}
for (const [width, height] of [[1440, 900], [1100, 760], [390, 844]]) {
  for (const vertical of [false, true]) {
    test(`Run fits ${width} × ${height}, ${vertical ? 'vertical' : 'wide'}`, async ({ page }) => {
      await page.setViewportSize({ width, height });
      await open(page, 'running', vertical);
      await expect(page.getByAltText('Latest preview')).toHaveJSProperty('naturalWidth', vertical ? 405 : 1280);
      await expect(page.locator('.run-line')).toContainText('Choosing the best moments');
      await expect(page.locator('body')).not.toContainText(/Step \d+ of \d+/); // the time and the bar say it
      await expect(page.locator('.status-strip h1')).toHaveText('Choosing the best moments');
      await expect(page.getByRole('progressbar', { name: 'Edit progress' })).toHaveAttribute('aria-valuenow', /^(3\d|4[0-5])$/); // half of this step was done, and it goes on with the clock
      if (width === 1440) await capture(page, vertical ? 'running-vertical' : 'running-wide');
      if (width === 390 && vertical) await capture(page, 'phone');
      for (let i = 0; i < 2; i++) {
        await fits(page);
        const phase = page.locator('.phases [aria-current]');
        await phase.press('Enter');
        await expect(page.locator('.run-view')).not.toContainText(/Not needed|Turned off/);
        await fits(page);
        if (width === 1440 && !vertical && !i) await capture(page, 'phases-opened');
        await phase.press('Enter');
        if (!i) {
          const panel = page.locator('.agent-panel');
          const wasOpen = await panel.isVisible();
          await page.locator(width === 390 ? '.agent-link' : '.insp-toggle').click();
          await expect(panel).toBeVisible({ visible: !wasOpen });
          if (width === 390) {
            await capture(page, vertical ? 'phone-conversation' : 'phone-conversation-wide');
            await page.keyboard.press('Escape');
            await expect(panel).toBeHidden();
          }
        }
      }
    });
  }
}
for (const state of ['before', 'failed', 'finished'] as const) {
  test(`Run preview · ${state}`, async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await open(page, state);
    const picture = page.getByAltText(state === 'before' ? 'Source recording' : 'Latest preview');
    if (state !== 'finished') await expect.poll(() => picture.evaluate(img => (img as HTMLImageElement).naturalWidth)).toBeGreaterThan(0);
    if (state === 'failed') await expect(page.locator('.status-strip')).toContainText('A recording could not be read');
    if (state === 'finished') {
      const master = page.locator('.run-view .preview video.master');
      await expect.poll(() => master.evaluate(video => (video as HTMLVideoElement).videoWidth)).toBeGreaterThan(0);
    }
    await fits(page);
    await capture(page, state);
  });
}
