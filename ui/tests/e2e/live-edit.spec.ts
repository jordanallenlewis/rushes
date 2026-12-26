// The planned edit plays in Review before the film is made (#1050), a change shows on it at once, and while a run works
// the run picks the change up or says why not. The plan is built here from the example's review pack.
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { expect, test, type Page } from '@playwright/test';
import { applyButton, resetFeedback, seekOverview } from './util';

const LIMIT = process.env.CI ? 800 : 200; // ms from the key to the picture; a shared runner without a graphics card stalls
const read = (p: string) => JSON.parse(readFileSync(join(process.cwd(), 'mock/fixtures/root/sample-take/_rushes/talking-head/work', p), 'utf8'));
const pack = read('draft/review.json');
const FPS = 30;
let clip: Buffer;

test.beforeAll(({}, info) => {
  const dir = join(info.project.outputDir, 'live-edit');
  mkdirSync(dir, { recursive: true });
  const f = join(dir, 'light.mp4');
  execFileSync('ffmpeg', ['-v', 'error', '-y', '-f', 'lavfi', '-i', `testsrc2=s=320x180:r=${FPS}:d=60`, '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', '-g', '15', '-movflags', '+faststart', f]);
  clip = readFileSync(f);
});

type Word = [number, number, string];
/** The words of a caption or a sentence, spread over its time. */
const spread = (text: string, t0: number, t1: number): Word[] => text.split(/\s+/).filter(Boolean).map((w, i, all) => [t0 + ((t1 - t0) * i) / all.length, t0 + ((t1 - t0) * (i + 0.9)) / all.length, w]);
interface Turn { waiting: object[]; stamps?: Record<string, string>; film?: boolean }
const plan = (now: Turn) => ({
  state: 'ready', rev: JSON.stringify(now), width: 1920, height: 1080, fps: [FPS, 1], frames: Math.round(pack.runtime * FPS), fit: 'pad', source_size: [1920, 1080],
  sources: { main: { key: 'k', files: ['000.mp4'], chunk: 600, fps: FPS } },
  pieces: pack.cuts.map((c: { f0: number; f1: number; src0: number; src1: number }) => ({ at: c.f0, frames: c.f1 - c.f0, start: Math.round(c.src0 * FPS), src0: c.src0, src1: c.src1, runs: [[0, Math.round(c.src0 * FPS), c.f1 - c.f0, false]] })),
  colour: {}, shades: [], moves: [], dissolves: [],
  layers: [{ id: 'gfx-0', owner: 'graphics', kind: 'lower-third', out0: 0.5, out1: 6.5, box: [0.04, 0.74, 0.36, 0.14], z: 20, key: 'c', still: 'card.png' }],
  captions: {
    w: 1920, h: 1080, styles: { cap: { font: 'none', metrics: [1000, 900, 300], size: 60, bold: true, fill: '#ffffff', fill_a: 1, line: '#000000', line_a: 1, bord: 2, an: 2, spacing: 0 } },
    events: pack.captions.map((c: { t0: number; t1: number; text: string }) => ({ t0: c.t0, t1: c.t1, layer: 0, style: 'cap', spans: [{ text: c.text, tags: { pos: [960, 980] } }] })),
    // what the step laid them out from, as serve sends it
    lay: {
      runtime: pack.runtime, restarts: [], pictures: [],
      cues: pack.captions.map((c: { src: number; t0: number; t1: number; text: string }) => ({ src: c.src, to: c.src, words: spread(c.text, c.t0, c.t1 - 0.18) })),
      left: pack.removed.filter((r: { sid?: number }) => r.sid !== undefined).map((r: { sid: number; src0: number; src1: number; text: string }) => ({ sid: r.sid, src0: r.src0, src1: r.src1, cues: [{ src: r.src0, to: r.src1, words: spread(r.text, r.src0, r.src1) }] })),
      rules: { min_s: 0.83, max_s: 7, max_cps: 28, gap_frames: 2, fps: FPS, hold_s: 0.18, chain_s: 0.5, max_late_s: 0.25, flash: 15 },
      look: { max_chars: 32, lines: 1, case: 'as_spoken', word: false, still: true, lit: null, mark: null, text: '#ffffff' },
    },
  },
  sound: { mix: null, voice: null, offset: 0, stamp: 's' }, fade_in: 0, fade_out: 0, intro: null, pip: null, beats: [],
  stamps: { cut: '1', captions: '1', graphics: '1', moves: '1', audio: '1', ...now.stamps }, ready: { film: !!now.film },
  stand_ins: [{ id: 'skin', say: 'The skin retouch comes with the finished picture.', ready: false }], making: 0, waiting: now.waiting,
});

/** The mock as a server that has `live_edit`; the returned turn is what /live answers from now on. */
async function live(page: Page): Promise<Turn> {
  const now: Turn = { waiting: [] };
  await page.route('**/api/contract*', async (route) => {
    const got = await (await route.fetch()).json();
    got.data.serve.capabilities.live_edit = true;
    await route.fulfill({ json: got });
  });
  await page.route('**/api/takes/sample-take/live*', (route) => {
    const rev = new URL(route.request().url()).searchParams.get('rev');
    const doc = plan(now);
    return route.fulfill({ json: { ok: true, command: 'live', data: rev === doc.rev ? { state: 'ready', same: true, rev, making: 0, waiting: now.waiting } : doc } });
  });
  await page.route('**/@light/k/light/000.mp4', (route) => {
    const m = /bytes=(\d+)-(\d*)/.exec(route.request().headers().range ?? '');
    if (!m) return route.fulfill({ body: clip, contentType: 'video/mp4', headers: { 'accept-ranges': 'bytes' } });
    const [a, b] = [Number(m[1]), m[2] ? Number(m[2]) : clip.length - 1];
    return route.fulfill({ status: 206, body: clip.subarray(a, b + 1), contentType: 'video/mp4', headers: { 'accept-ranges': 'bytes', 'content-range': `bytes ${a}-${b}/${clip.length}` } });
  });
  await page.route('**/@light/**/card.png', (route) => route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="36" height="14"><rect width="36" height="14" fill="#fff"/></svg>' }));
  await page.route('**/@light/k/still.jpg*', (route) => route.fulfill({ status: 404 }));
  return now;
}
const open = async (page: Page) => {
  await page.goto('#/take/sample-take/talking-head/review');
  await expect(page.getByTestId('live-player').locator('video').first()).toBeVisible();
};
const card = (page: Page) => page.getByTestId('live-player').locator('[data-layer]:has(img[src*="card.png"])');
/** Presses a key and says how long it took until `done` (an expression of the page) held on a drawn frame. */
async function pressed(page: Page, key: string, done: string): Promise<number> {
  await page.evaluate((done) => {
    const holds = new Function(`return ${done}`) as () => boolean;
    window.addEventListener('keydown', () => {
      const from = performance.now();
      const look = () => (holds() ? requestAnimationFrame(() => ((window as unknown as { took: number }).took = performance.now() - from)) : requestAnimationFrame(look));
      look();
    }, { capture: true, once: true });
  }, done);
  await page.keyboard.press(key);
  return await (await page.waitForFunction(() => (window as unknown as { took?: number }).took)).jsonValue() as number;
}
const mark = (page: Page, id: string) => page.locator(`[data-mark="${id}"]`);
const WORDS = `document.querySelector('[data-letters]').textContent`;

test.afterEach(async ({ page }) => { await resetFeedback(page); });

test('the planned edit is what Review shows, it plays, and it says what is still to come', async ({ page }) => {
  await live(page);
  await open(page);
  await expect(page.getByRole('tab', { name: 'Live' })).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByText('The skin retouch comes with the finished picture.')).toBeVisible();
  for (const name of ['Cuts', 'Type', 'Scenes']) await expect(page.locator(`[data-track=${name}] .mark`).first()).toBeAttached();
  const video = page.getByTestId('live-player').locator('video');
  const at = () => video.evaluateAll((all) => Math.max(...all.map((v) => (v as HTMLVideoElement).currentTime)));
  const from = await at();
  await page.keyboard.press('Space');
  await expect.poll(at).toBeGreaterThan(from + 0.4);
  await page.keyboard.press('Space');
});

test('a caption or a card that is turned off is gone from the picture at once, and undo brings it back', async ({ page }) => {
  await live(page);
  await open(page);
  await mark(page, pack.captions[0].id).click();
  await expect(page.locator('[data-letters]')).toHaveText(pack.captions[0].text);
  expect(await pressed(page, 'x', `${WORDS} === ''`)).toBeLessThan(LIMIT);
  await page.evaluate(() => { delete (window as unknown as { took?: number }).took; });
  expect(await pressed(page, 'u', `${WORDS} !== ''`)).toBeLessThan(LIMIT);
  await mark(page, 'graphic:lower-third:4a7c19e2b0').click();
  await expect(card(page)).toHaveCSS('opacity', '1');
  await page.keyboard.press('x');
  await expect(card(page)).toHaveCount(0);
});

test('a card dragged on its track is there on the picture, and a change during a run is picked up or says why not', async ({ page }) => {
  const now = await live(page);
  const sent: Record<string, unknown>[] = [];
  await page.route('**/feedback/apply*', async (route) => {
    const body = route.request().postDataJSON() as Record<string, unknown>;
    if (body?.dry_run) return route.fallback();
    sent.push(body);
    const item = { id: 'w1', kind: 'review', say: '1', state: 'waiting', why: null, result: null };
    now.waiting = [item];
    return route.fulfill({ status: 202, json: { ok: true, command: 'feedback apply', data: { dry_run: true, applied: [], changes: [{}], conflicts: [], warnings: [], edits_changed: true, waiting: item } } });
  });
  await open(page);
  const l3 = mark(page, 'graphic:lower-third:4a7c19e2b0');
  await l3.click();
  await page.waitForTimeout(300); // the timeline has scrolled to it
  const box = (await l3.boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width / 2 + 120, box.y + box.height / 2, { steps: 6 });
  await page.mouse.up();
  await expect(page.getByText(/^Lower third at 0:0[1-9]/)).toBeVisible();
  await page.locator('[data-testid=overview]').click({ position: { x: 2, y: 10 } });
  await expect(card(page)).toHaveCount(0); // it starts later now
  await applyButton(page).click();
  await expect(page.getByText('The run picks your change up.').first()).toBeVisible();
  expect(sent).toEqual([expect.objectContaining({ during: true })]);
  await expect(card(page)).toHaveCount(0); // still as the person left it
  now.waiting = [{ id: 'w1', kind: 'review', say: '1', state: 'refused', why: 'That card is no longer in the edit.', result: null }];
  now.stamps = { cut: '2' };
  await expect(page.getByText(/That card is no longer in the edit\./).first()).toBeVisible();
});

test('a change that was sent to the run can be taken back, also when it was the only one', async ({ page }) => {
  const now = await live(page);
  const files: { decisions?: object[] }[] = [];
  await page.route('**/feedback/apply*', async (route) => {
    const body = route.request().postDataJSON() as Record<string, unknown>;
    if (body?.dry_run) return route.fallback();
    const file = await (await page.request.get(route.request().url().replace('/feedback/apply', '/feedback'))).json() as { data: { decisions?: object[] } };
    files.push(file.data);
    const item = file.data.decisions?.length ? { id: `w${files.length}`, kind: 'review', say: '1', state: 'waiting', why: null, result: null } : null;
    now.waiting = item ? [item] : [];
    return route.fulfill({ status: item ? 202 : 200, json: { ok: true, command: 'feedback apply', data: { dry_run: true, applied: [], changes: [], conflicts: [], warnings: [], edits_changed: !!item, waiting: item } } });
  });
  await open(page);
  await mark(page, 'graphic:lower-third:4a7c19e2b0').click();
  await page.keyboard.press('x');
  await expect(card(page)).toHaveCount(0);
  await applyButton(page).click();
  await expect(page.getByRole('button', { name: 'Sent to the run' })).toBeDisabled();
  await page.keyboard.press('u');
  await expect(card(page)).toHaveCount(1);
  await page.getByRole('button', { name: 'Take it back' }).click();
  await expect(page.getByText('Taken back. The run does not make it.').first()).toBeVisible();
  expect(files.map((f) => f.decisions?.length ?? 0)).toEqual([1, 0]);
  await expect(page.getByRole('button', { name: 'Apply', exact: true })).toBeDisabled();
});

test('on a phone the planned edit fits and plays', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await live(page);
  await open(page);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  const box = (await page.getByTestId('live-player').boundingBox())!;
  expect(box.width).toBeGreaterThan(300);
});

test('the finished video and the live edit open at the same moment', async ({ page }) => {
  await live(page);
  await open(page);
  await mark(page, pack.captions[4].id).click();
  const time = page.getByTestId('timecode');
  const at = (await time.innerText()).split(' ')[0];
  await page.getByRole('tab', { name: 'Master' }).click();
  await page.getByRole('tab', { name: 'Live' }).click();
  await expect(time).toHaveText(new RegExp(`^${at.replace('.', '\\.')}`));
});

// #1069: Bring back on a cut, then Play. The recording's own clock (testsrc2 counts it) is not needed: every light copy
// frame is the recording's, so the time of the video on screen says what is seen.
/** Plays for `ms` and notes, on every frame drawn, the time of the video on screen and what stood in for it. */
const watch = (page: Page, ms: number) => page.evaluate((ms) => new Promise<{ seen: number[]; still: number; gap: number }>((done) => {
  const live = document.querySelector('[data-testid=live-player]')!;
  const [seen, start]: [number[], number] = [[], performance.now()];
  let [still, gap, last] = [0, 0, start];
  const look = () => {
    const now = performance.now();
    const on = [...live.querySelectorAll('video')].find((v) => v.parentElement!.style.opacity === '1');
    if (on) seen.push(on.currentTime);
    if ([...live.querySelectorAll('[data-flat]')].some((x) => /on its way/.test(x.textContent ?? ''))) still++;
    gap = Math.max(gap, now - last);
    last = now;
    if (now - start < ms) requestAnimationFrame(look);
    else done({ seen, still, gap });
  };
  look();
}), ms);
const partInSource = async (page: Page, t: number) => {
  const box = (await page.getByTestId('overview').boundingBox())!;
  await page.mouse.click(box.x + (t / pack.source_duration) * box.width, box.y + box.height / 2);
};

test('Bring it back, then Play, plays the part that came back and goes on after it, without a reload', async ({ page }) => {
  await live(page);
  await open(page);
  let loads = 0;
  page.on('load', () => loads++);
  await page.getByRole('button', { name: 'Source time' }).click();
  await page.waitForTimeout(300); // the overview has opened
  await partInSource(page, 10.5);
  await page.getByRole('button', { name: 'Bring it back' }).click();
  await expect(page.getByTestId('timecode')).toContainText('0:07.63 +0.0 s');
  await page.keyboard.press('Space');
  await expect(page.getByTestId('timecode')).toContainText(/\+0\.[3-9] s/);
  const { seen, still } = await watch(page, 4500);
  expect(seen[0]).toBeGreaterThan(8.83);
  expect(seen[0]).toBeLessThan(10.2); // it began in the part, not after it
  expect(still).toBe(0);
  expect(seen.some((t) => t > 12.7), 'it goes on after the part').toBe(true);
  // one run through the recording: every frame is the last one or a little later, over the join too
  const back = seen.slice(1).map((t, i) => t - seen[i]);
  expect(Math.min(...back)).toBeGreaterThan(-0.1);
  await expect(page.getByTestId('timecode')).not.toContainText('+');
  await page.keyboard.press('Space');
  expect(loads).toBe(0);
});

test('a sentence that is put back has its captions and the framing beside it at once, and the line says what still comes', async ({ page }) => {
  await live(page);
  const removed = pack.removed.find((r: { id: string }) => r.id === 'removed:b06157b4f7') as { src0: number; src1: number; text: string };
  const before = pack.cuts.filter((c: { src1: number }) => c.src1 <= removed.src0 + 0.2).at(-1) as { f1: number };
  const zoomed = { f0: before.f1 - 60, f1: before.f1, s0: 1.2, s1: 1.2, c0: [0.5, 0.5], c1: [0.5, 0.5], ease: 'hold' };
  await page.route('**/api/takes/sample-take/live*', (route) => {
    const p = plan({ waiting: [] });
    const [first, ...rest] = p.pieces;
    return route.fulfill({ json: { ok: true, command: 'live', data: {
      ...p, moves: [zoomed], pieces: [{ ...first, finished: 'piece0' }, ...rest], sources: { ...p.sources, piece0: { key: 'k', files: ['000.mp4'], chunk: 600, fps: FPS } },
      stand_ins: [{ id: 'matte', say: 'The clean cut-out of the person comes with the finished picture.', ready: true }],
    } } });
  });
  await open(page);
  await expect(page.getByText(/clean cut-out/)).toHaveCount(0);
  await page.locator('.dl li[data-id="removed:b06157b4f7"] .body').click();
  await page.keyboard.press('x');
  await expect(page.getByTestId('timecode')).toContainText('+0.0 s');
  await expect.poll(() => zoom(page)).toBeCloseTo(1.2, 3);
  await expect(page.getByText(/The clean cut-out of the person comes with the update\./)).toBeVisible();
  await page.keyboard.press('Space');
  await expect(page.getByTestId('timecode')).toContainText(/\+0\.[3-9] s/);
  await expect(page.locator('[data-letters]')).toHaveText(removed.text);
  await expect.poll(() => zoom(page)).toBeCloseTo(1.2, 3);
  await page.keyboard.press('Space');
});

test('a removed sentence that is put back in the list plays next, and undo closes over it', async ({ page }) => {
  await live(page);
  await open(page);
  await page.locator('.dl li[data-id="removed:b06157b4f7"] .body').click();
  await page.keyboard.press('x');
  await expect(page.getByTestId('timecode')).toContainText('+0.0 s');
  await page.keyboard.press('Space');
  const { seen } = await watch(page, 1000);
  expect(seen[0]).toBeGreaterThan(20.8);
  expect(seen.at(-1)).toBeLessThan(25.4);
  await page.keyboard.press('Space');
  await page.keyboard.press('Control+z');
  await expect(page.getByTestId('timecode')).not.toContainText('+');
});

test('a light copy that did not load is asked for again, without a reload', async ({ page }) => {
  await live(page);
  let refused = 0;
  await page.route('**/@light/k/light/000.mp4', (route) => (refused++ < 2 ? route.fulfill({ status: 503 }) : route.fallback()));
  await page.goto('#/take/sample-take/talking-head/review');
  const ready = () => page.getByTestId('live-player').locator('video').evaluateAll((all) => all.some((v) => (v as HTMLVideoElement).readyState > 1 && v.parentElement!.style.opacity === '1'));
  await expect.poll(ready, { timeout: 12_000 }).toBe(true);
  expect(refused).toBeGreaterThan(1);
});

// #1069: captions and camera moves at another time. The example has no camera move, so one is put into its review.
const MOVE = { id: 'move:0123456789', rev: '01234567', n: 1, anchor: 'take', key: ['push-in', 'main', 3600], stale: false, kind: 'push-in', out0: 2.4, out1: 4.4, src: 3.6, scale0: 1, scale1: 1.2, ease: 'ease-in-out', reason: '', ref: 'move:0123456789', least: 0.5, centre: [[0.5, 0.5], [0.5, 0.5]] };
const CAMERA = {
  moves: [{ f0: 72, f1: 132, s0: 1, s1: 1.2, c0: [0.5, 0.5], c1: [0.5, 0.5], ease: 'ease-in-out' }],
  camera: { moves: [{ id: MOVE.id, kind: 'push-in', t: 3.6, f0: 72, f1: 132, scale0: 1, scale1: 1.2, centre: [[0.5, 0.5], [0.5, 0.5]], ease: 'ease-in-out', least: 15, room: [1, 2] }], blocked: [], asks: [] },
};
async function timedReview(page: Page) {
  await page.route('**/review-pack*', async (route) => {
    const got = await (await route.fetch()).json();
    got.data.captions = got.data.captions.map((c: { t0: number }) => ({ ...c, word_t0: c.t0 }));
    got.data.moves = [MOVE];
    await route.fulfill({ json: got });
  });
  await page.route('**/api/takes/sample-take/live*', (route) => route.fulfill({ json: { ok: true, command: 'live', data: { ...plan({ waiting: [] }), ...CAMERA } } }));
}
const drag = async (page: Page, id: string, by: number) => {
  await mark(page, id).click();
  await page.waitForTimeout(300); // the timeline has scrolled to it
  const box = (await mark(page, id).boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width / 2 + by, box.y + box.height / 2, { steps: 6 });
  await page.mouse.up();
};
const zoom = (page: Page) => page.getByTestId('live-player').locator('video').evaluateAll((all) => {
  const on = all.find((v) => v.parentElement!.style.opacity === '1');
  return Number(/scale\(([\d.]+)\)/.exec((on as HTMLElement)?.style.transform ?? '')?.[1] ?? 1);
});

test('a caption is moved in time by dragging and by one frame, and the picture shows it at once', async ({ page }) => {
  await live(page);
  await timedReview(page);
  await open(page);
  const c = pack.captions[3]; // “a finished video.”, 6.41 to 7.47 s, with room after it
  await drag(page, c.id, 40);
  const row = page.getByText(/^Caption starts at 0:0[67]\.\d\d/).first();
  await expect(row).toBeVisible();
  const starts = Number(/0:0(\d\.\d\d)/.exec(await row.innerText())![1]);
  expect(starts).toBeGreaterThan(c.t0 + 0.1);
  await seekOverview(page, c.t0 + 0.03);
  await expect(page.locator('[data-letters]')).not.toHaveText(c.text);
  await mark(page, c.id).click();
  await page.getByRole('button', { name: 'Caption one frame later' }).click();
  await expect(page.locator('[data-letters]')).toHaveText(c.text);
  const later = Number(/0:0(\d\.\d\d)/.exec(await row.innerText())![1]) - starts;
  expect(later).toBeGreaterThan(0.02);
  expect(later).toBeLessThan(0.05);
  // with new words it stays one change, and both are saved
  await page.getByRole('textbox', { name: 'Caption' }).fill('a film.');
  await page.getByRole('textbox', { name: 'Caption' }).press('Enter');
  await expect(page.locator('[data-letters]')).toHaveText('a film.');
  await expect(applyButton(page)).toHaveText('Apply 1 change');
  const saved = page.waitForResponse((r) => r.request().method() === 'POST' && r.url().includes('/feedback'));
  await page.getByRole('button', { name: /^Save feedback/ }).click();
  const doc = (await saved).request().postDataJSON() as { decisions: { id: string; time: number; text: string }[] };
  expect(doc.decisions).toMatchObject([{ id: c.id, action: 'change', text: 'a film.', time: expect.any(Number), on: { word: expect.any(Number) } }]); // it stays on its words when the cut changes
});

test('a camera move is dragged to another time, and the picture zooms there at once', async ({ page }) => {
  await live(page);
  await timedReview(page);
  await open(page);
  await seekOverview(page, 4.3);
  await expect.poll(() => zoom(page)).toBeGreaterThan(1.15);
  await drag(page, MOVE.id, 150);
  const row = page.getByText(/^Camera zoom starts at 0:0\d\.\d\d/).first();
  await expect(row).toBeVisible();
  const starts = Number(/0:0(\d\.\d\d)/.exec(await row.innerText())![1]);
  await seekOverview(page, starts - 0.2);
  await expect.poll(() => zoom(page)).toBe(1);
  await seekOverview(page, starts + 1.9);
  await expect.poll(() => zoom(page)).toBeGreaterThan(1.15);
  await page.keyboard.press('Control+z');
  await expect.poll(() => zoom(page)).toBe(1); // it is where it was
});

test('a change asked for in the chat while a run works is on the picture before the run has it', async ({ page }) => {
  const now = await live(page);
  await page.route('**/api/runs', (route) => route.fulfill({ json: { ok: true, command: 'runs', data: [{ run_id: 'r1', take: 'sample-take', profile: 'talking-head', state: 'running', argv: [], started: 1 }] } }));
  const g = { id: 'graphic:lower-third:4a7c19e2b0', rev: '01234567', out0: 0.5 };
  const item = { id: 'c1', kind: 'chat', say: 'remove this', state: 'waiting', why: null, result: null, changes: [{ decision: { id: g.id, rev: g.rev, action: 'reject' }, say: 'Remove the lower third', stage: 'graphics', t: g.out0 }] };
  const sent: Record<string, unknown>[] = [];
  await page.route('**/api/takes/sample-take/thread*', async (route) => {
    if (route.request().method() !== 'POST') return route.fulfill({ json: { ok: true, command: 'thread show', data: { messages: [], waiting: [] } } });
    sent.push(route.request().postDataJSON());
    now.waiting = [item];
    return route.fulfill({ status: 202, json: { ok: true, command: 'thread say', data: { message: null, reply: null, rerun_from: null, next: null, run: null, waiting: item } } });
  });
  await open(page);
  await mark(page, g.id).click();
  await expect(card(page)).toHaveCSS('opacity', '1');
  await page.keyboard.press('d');
  await page.getByLabel('Message to Rushes').fill('remove this');
  await page.keyboard.press('Enter');
  await expect(card(page)).toHaveCount(0); // the run still works on something else
  await expect(page.getByText('The run picks this up')).toBeVisible();
  expect(sent).toEqual([expect.objectContaining({ mode: 'change', during: true, id: g.id })]);
  // the run took it: it stays off until its step has made the edit without it
  now.waiting = [{ ...item, state: 'applied', result: { shows: item.changes, message: { id: 'm1' }, reply: { id: 'm2', from: 'rushes', status: 'applied', text: 'Done.' } } }];
  await page.waitForTimeout(2500);
  await expect(card(page)).toHaveCount(0);
  now.waiting = [{ ...item, state: 'refused', changes: [], why: 'That card is no longer in the edit.', result: null }];
});

test('the camera picture stands in the corner that was asked for last, in the chat or with the mouse', async ({ page }) => {
  const now = await live(page);
  const box = { x: 0.7, y: 0.7, w: 0.25, h: 0.25 };
  const cam = { id: 'overlay:camera:0123456789', rev: '01234567', key: ['camoverlay', 'camera', 'main', 0], anchor: 'take', owner: 'camoverlay', kind: 'camera', out0: 0, out1: 20, src0: 0, src1: 20, box, ref: 'cam', stale: false, corner: 'bottom-right' };
  await page.route('**/api/takes/sample-take/review-pack*', async (route) => {
    const got = await (await route.fetch()).json();
    got.data.overlays = [cam];
    await route.fulfill({ json: got });
  });
  await page.route('**/api/takes/sample-take/live*', (route) => {
    const doc = plan(now);
    const layer = { id: 'cam', owner: 'camoverlay', kind: 'camera', out0: 0, out1: 20, box: [box.x, box.y, box.w, box.h], z: 10, key: 'c', still: 'card.png' };
    return route.fulfill({ json: { ok: true, command: 'live', data: { ...doc, layers: [layer] } } });
  });
  await page.route('**/api/runs', (route) => route.fulfill({ json: { ok: true, command: 'runs', data: [{ run_id: 'r1', take: 'sample-take', profile: 'talking-head', state: 'running', argv: [], started: 1 }] } }));
  await open(page);
  const picture = page.getByTestId('live-player').locator('[data-layer]:has(img[src*="card.png"])');
  const stands = async () => { const [p, all] = [await picture.boundingBox(), await page.getByTestId('live-player').boundingBox()]; return p && all ? [p.x < all.x + all.width / 2 ? 'left' : 'right', p.y < all.y + all.height / 2 ? 'top' : 'bottom'].join(' ') : 'nowhere'; };
  await expect.poll(stands).toBe('right bottom');
  now.waiting = [{ id: 'c1', kind: 'chat', say: 'move the camera to the top left', state: 'waiting', why: null, result: null, changes: [{ profile: { 'camoverlay.corner': 'top-left' }, say: 'Move the camera to the top left corner', stage: 'camoverlay', t: null }] }];
  await expect.poll(stands, { timeout: 8000 }).toBe('left top');
  await expect(page.getByText('This change shows after the update.')).toHaveCount(0);
  // and back by hand to where the video has it: that is a choice now, not "no change"
  await page.getByRole('button', { name: 'Arrange', exact: true }).click();
  await page.getByRole('button', { name: /^Place camera: top left/ }).focus(); // its box is where the picture is
  await page.keyboard.press('ArrowRight');
  await page.keyboard.press('ArrowDown');
  await expect.poll(stands).toBe('right bottom');
  await expect(applyButton(page)).toHaveText('Apply 1 change');
});

test('a wish the player cannot draw is named under the picture, and one it can shows at once', async ({ page }) => {
  const now = await live(page);
  await page.route('**/api/runs', (route) => route.fulfill({ json: { ok: true, command: 'runs', data: [{ run_id: 'r1', take: 'sample-take', profile: 'talking-head', state: 'running', argv: [], started: 1 }] } }));
  const wishes: Record<string, object> = {
    'captions bigger': { profile: { 'captions.size': 0.05 }, say: 'captions bigger', stage: 'captions', t: 0 },
    'hide that caption': { decision: { id: pack.captions[0].id, rev: pack.captions[0].rev, action: 'reject' }, say: 'Remove the caption', stage: 'captions', t: 0 },
  };
  await page.route('**/api/takes/sample-take/thread*', async (route) => {
    if (route.request().method() !== 'POST') return route.fulfill({ json: { ok: true, command: 'thread show', data: { messages: [], waiting: [] } } });
    const { text } = route.request().postDataJSON() as { text: string };
    const item = { id: `c${now.waiting.length}`, kind: 'chat', say: text, state: 'waiting', why: null, result: null, changes: [wishes[text]] };
    now.waiting = [...now.waiting, item];
    return route.fulfill({ status: 202, json: { ok: true, command: 'thread say', data: { message: null, reply: null, rerun_from: null, next: null, run: null, waiting: item } } });
  });
  await open(page);
  await mark(page, pack.captions[0].id).click();
  await expect(page.getByText('This change shows after the update.')).toHaveCount(0);
  await expect(page.locator('[data-letters]')).toHaveText(pack.captions[0].text);
  await page.keyboard.press('d');
  await page.getByLabel('Message to Rushes').fill('captions bigger');
  await page.keyboard.press('Enter');
  await expect(page.getByText('This change shows after the update.')).toBeVisible();
  await page.getByLabel('Message to Rushes').fill('hide that caption');
  await page.keyboard.press('Enter');
  await expect(page.locator('[data-letters]')).toHaveText('');
});

for (const ok of [false, true])
  test(ok ? 'after a finished run the picture is the plan again' : 'after a failed run the picture keeps what is in the edit and was not made', async ({ page }) => {
    const now = await live(page);
    let runs = [{ run_id: 'r1', take: 'sample-take', profile: 'talking-head', state: 'running', argv: [], started: 1 }];
    await page.route('**/api/runs', (route) => route.fulfill({ json: { ok: true, command: 'runs', data: runs } }));
    let say = (_type: string, _more: object) => {};
    await page.routeWebSocket(/\/events/, (ws) => {
      let seq = 0;
      say = (type, more) => ws.send(JSON.stringify({ schema: 'rushes.event/1', seq: seq++, t: seq, run: 'r1', type, stage: null, ...more }));
      say('run_start', { stages: ['captions', 'render'], profile: 'talking-head' });
    });
    const c = pack.captions[0];
    const item = { id: 'c1', kind: 'chat', say: 'x', state: 'waiting', why: null, result: null, changes: [{ decision: { id: c.id, rev: c.rev, action: 'change', text: 'Other words' }, say: 'Other words', stage: 'captions', t: 0 }] };
    now.waiting = [item];
    await open(page);
    await mark(page, c.id).click();
    await expect(page.locator('[data-letters]')).toHaveText('Other words');
    now.waiting = [{ ...item, state: 'applied', result: { shows: item.changes, message: { id: 'm1' }, reply: { id: 'm2', from: 'rushes', status: 'applied', text: 'Done.' } } }];
    await page.waitForTimeout(1500);
    runs = []; // it stopped before the captions were made again
    say('run_end', { ok, failed: ok ? null : 'render', secs: 1 });
    await page.waitForTimeout(4000);
    await expect(page.locator('[data-letters]')).toHaveText(ok ? c.text : 'Other words');
  });

test('a change asked for in the chat shows over a change made by hand before it', async ({ page }) => {
  const now = await live(page);
  await page.route('**/api/runs', (route) => route.fulfill({ json: { ok: true, command: 'runs', data: [{ run_id: 'r1', take: 'sample-take', profile: 'talking-head', state: 'running', argv: [], started: 1 }] } }));
  const c = pack.captions[3];
  const item = { id: 'c1', kind: 'chat', say: 'remove this', state: 'waiting', why: null, result: null, changes: [{ decision: { id: c.id, rev: c.rev, action: 'reject' }, say: 'Remove the caption', stage: 'captions', t: c.t0 }] };
  await page.route('**/api/takes/sample-take/thread*', async (route) => {
    if (route.request().method() !== 'POST') return route.fulfill({ json: { ok: true, command: 'thread show', data: { messages: [], waiting: [] } } });
    now.waiting = [item];
    return route.fulfill({ status: 202, json: { ok: true, command: 'thread say', data: { message: null, reply: null, rerun_from: null, next: null, run: null, waiting: item } } });
  });
  await open(page);
  await mark(page, c.id).click();
  await page.getByRole('textbox', { name: 'Caption' }).fill('a film.');
  await page.getByRole('textbox', { name: 'Caption' }).press('Enter');
  await expect(page.locator('[data-letters]')).toHaveText('a film.');
  await mark(page, c.id).click();
  await page.keyboard.press('d');
  await page.getByLabel('Message to Rushes').fill('remove this');
  await page.keyboard.press('Enter');
  await expect(page.locator('[data-letters]')).toHaveText('');
});

test('a browser that cannot play see-through video shows a still of it and says so', async ({ page }) => {
  const now: Turn = { waiting: [] };
  // as Safari does: the tiny clear clip comes out opaque
  await page.addInitScript(() => {
    const plain = CanvasRenderingContext2D.prototype.getImageData;
    CanvasRenderingContext2D.prototype.getImageData = function (...a) {
      const got = plain.apply(this, a as Parameters<typeof plain>);
      if (this.canvas.width === 16 && this.canvas.height === 16) got.data[3] = 255;
      return got;
    };
  });
  await live(page);
  await page.route('**/@light/c/picture.png', (route) => route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="36" height="14"><rect width="36" height="14" fill="#fff"/></svg>' }));
  await page.route('**/api/takes/sample-take/live*', (route) => {
    const doc = plan(now);
    const layers = doc.layers.map(({ still: _s, ...l }) => ({ ...l, file: '000.webm', ready: true, clear: 'picture.png' }));
    return route.fulfill({ json: { ok: true, command: 'live', data: { ...doc, layers } } });
  });
  await open(page);
  await expect(page.getByTestId('stand-ins')).toContainText('Moving graphics stand still in this browser.');
  await mark(page, 'graphic:lower-third:4a7c19e2b0').click();
  await expect(page.getByTestId('live-player').locator('[data-layer]:has(img[src*="picture.png"])')).toHaveCSS('opacity', '1');
});

test('this browser plays see-through video, so nothing stands still', async ({ page }) => {
  await live(page);
  await page.route('**/api/takes/sample-take/live*', (route) => {
    const doc = plan({ waiting: [] });
    return route.fulfill({ json: { ok: true, command: 'live', data: { ...doc, layers: doc.layers.map((l) => ({ ...l, clear: 'picture.png' })) } } });
  });
  await open(page);
  await page.waitForTimeout(1000);
  await expect(page.getByTestId('stand-ins')).not.toContainText('stand still');
});

test('a click on the timeline while it plays goes there', async ({ page }) => {
  await live(page);
  await open(page);
  await page.keyboard.press('Space');
  await expect(page.getByRole('button', { name: 'Pause' }).first()).toBeVisible();
  await seekOverview(page, 20);
  await expect(page.getByTestId('timecode')).toContainText(/^0:2\d/);
  await page.keyboard.press('Space');
});

// #1061: one word out of the edit, or back. #1025: the words of a caption.
const words = (page: Page) => page.getByRole('group', { name: 'Words' }).getByRole('button');
const wordOf = (page: Page, text: string) => page.getByRole('group', { name: 'Words' }).getByRole('button', { name: text, exact: true });

test('a word is taken out with the mouse, by dragging and with the keys; undo, redo and a reload keep it right', async ({ page }) => {
  await live(page);
  await open(page);
  const cut = pack.cuts[1];
  await mark(page, cut.id).click();
  await expect(words(page)).toHaveText(cut.words.map((w: { text: string }) => w.text));
  await expect(wordOf(page, 'uh,')).toHaveAttribute('aria-pressed', 'false'); // the cut left it out
  await wordOf(page, 'finished').click();
  await expect(wordOf(page, 'finished')).toHaveAttribute('aria-pressed', 'false');
  await expect(wordOf(page, 'finished')).toHaveCSS('text-decoration-line', 'line-through');
  await expect(applyButton(page)).toHaveText('Apply 1 change');
  await page.keyboard.press('Control+z');
  await expect(wordOf(page, 'finished')).toHaveAttribute('aria-pressed', 'true');
  await page.keyboard.press('Control+Shift+z');
  await expect(wordOf(page, 'finished')).toHaveAttribute('aria-pressed', 'false');

  await wordOf(page, 'want').hover();
  await page.mouse.down();
  await wordOf(page, 'to').hover();
  await wordOf(page, 'show').hover();
  await page.mouse.up();
  for (const w of ['want', 'to', 'show']) await expect(wordOf(page, w)).toHaveAttribute('aria-pressed', 'false');
  await wordOf(page, 'want').focus();
  for (let i = 0; i < 2; i++) await page.keyboard.press('Shift+ArrowRight');
  await expect(wordOf(page, 'show')).toBeFocused();
  await page.keyboard.press('Space');
  for (const w of ['want', 'to', 'show']) await expect(wordOf(page, w)).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByRole('button', { name: 'Play', exact: true })).toBeVisible(); // the space bar did not start the video

  await wordOf(page, 'a').first().click();
  await wordOf(page, 'recording').click({ modifiers: ['Shift'] });
  await expect(applyButton(page)).toHaveText('Apply 1 change'); // one piece, one change
  await expect(page.getByText('runs into the word beside it, so you may hear the cut')).toBeVisible();
  const saved = page.waitForResponse((r) => r.request().method() === 'POST' && r.url().includes('/feedback'));
  await page.getByRole('button', { name: /^Save feedback/ }).click();
  const doc = (await saved).request().postDataJSON() as { decisions: { id: string; words: { out: string[] } }[] };
  expect(doc.decisions).toHaveLength(1);
  expect(doc.decisions[0]).toMatchObject({ id: cut.id, action: 'change' });
  expect(doc.decisions[0].words.out).toHaveLength(4);
  await page.reload();
  await mark(page, cut.id).click();
  await expect(wordOf(page, 'recording')).toHaveAttribute('aria-pressed', 'false');
  await expect(applyButton(page)).toHaveText('Apply 1 change');
});

test('a tight word can leave the captions only, and what the cut left of a word can go too', async ({ page }) => {
  await live(page);
  await open(page);
  await mark(page, pack.cuts[1].id).click();
  await wordOf(page, 'raw').click();
  await page.getByRole('button', { name: 'Only out of the captions' }).click();
  await expect(wordOf(page, 'raw')).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByText('Caption “a recording becomes”').first()).toBeVisible();
  await wordOf(page, 'uh,').click();
  await expect(wordOf(page, 'uh,')).toHaveAttribute('aria-pressed', 'true');
  await wordOf(page, 'uh,').click();
  await expect(page.getByText('The cut left “uh” out. A part of it may still be heard.')).toBeVisible();
  await page.getByRole('button', { name: 'Cut it closer' }).click();
  await expect(applyButton(page)).toHaveText('Apply 2 changes');
});

test('a caption is corrected in its own field, an empty one is refused, and the picture shows it at once', async ({ page }) => {
  await live(page);
  await open(page);
  await mark(page, pack.captions[0].id).click();
  const field = page.getByRole('textbox', { name: 'Caption' });
  await expect(field).toHaveValue(pack.captions[0].text);
  await field.fill('Welcome to this tiny sample take.');
  await field.press('Enter');
  await expect(page.locator('[data-letters]')).toHaveText('Welcome to this tiny sample take.');
  await expect(applyButton(page)).toHaveText('Apply 1 change');
  await field.fill('  ');
  await field.press('Enter');
  await expect(page.getByRole('alert').filter({ hasText: 'A caption needs words. You can hide it instead.' })).toBeVisible();
  await page.getByRole('button', { name: 'Hide caption' }).click();
  await expect(page.locator('[data-letters]')).toHaveText('');
  await page.keyboard.press('Control+z');
  await expect(field).toHaveValue('Welcome to this tiny sample take.');
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });
  test('a tap takes a word out, and the words and the caption are big enough to hit', async ({ page }) => {
    await live(page);
    await open(page);
    await page.getByRole('button', { name: 'Piece 1 0:00 Welcome' }).tap();
    await expect(words(page).first()).toBeVisible();
    const first = words(page).first();
    const box = (await first.boundingBox())!;
    expect(Math.min(box.width, box.height)).toBeGreaterThanOrEqual(44);
    await first.tap();
    await expect(first).toHaveAttribute('aria-pressed', 'false');
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
    await page.getByRole('button', { name: 'Caption 0:00 Welcome' }).tap();
    const field = page.getByRole('textbox', { name: 'Caption' });
    expect((await field.boundingBox())!.height).toBeGreaterThanOrEqual(44);
    await field.tap();
    await field.fill('Welcome to this tiny sample take.');
    await field.blur(); // a tap beside it keeps the text too
    const saved = page.waitForResponse((r) => r.request().method() === 'POST' && r.url().includes('/feedback'));
    await page.getByRole('button', { name: /^Save/ }).first().tap();
    expect(((await saved).request().postDataJSON() as { decisions: unknown[] }).decisions).toContainEqual(expect.objectContaining({ id: pack.captions[0].id, action: 'change', text: 'Welcome to this tiny sample take.' }));
    await page.reload();
    await page.getByRole('button', { name: 'Caption 0:00 Welcome' }).tap();
    await expect(field).toHaveValue('Welcome to this tiny sample take.');
  });
});
