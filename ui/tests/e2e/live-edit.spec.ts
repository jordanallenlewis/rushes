// The planned edit plays in Review before the film is made (#1050), a change shows on it at once, and while a run works
// the run picks the change up or says why not. The plan is built here from the example's review pack.
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { expect, test, type Page } from '@playwright/test';
import { applyButton, resetFeedback } from './util';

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

test('removing a word shortens the transport, closes the waveform and auditions only the join', async ({ page }) => {
  await live(page);
  await open(page);
  await page.locator('li.dec[data-id="' + pack.cuts[0].id + '"] button.body').click();
  const tc = page.getByTestId('timecode');
  const original = (await tc.innerText()).split('/')[1];
  const voice = page.locator('.lane.wave path').first();
  const before = await voice.getAttribute('d');
  await page.locator('.words .row button').nth(4).click();
  await expect(page.locator('.join-info')).toContainText('after this change');
  await expect(tc).not.toContainText('/' + original);
  await expect(voice).not.toHaveAttribute('d', before!);
  await expect(page.locator('.lane.wave .seam')).toHaveCount(1);
  const detail = page.locator('.tl .detail');
  expect(Number(await detail.getAttribute('data-t1')) - Number(await detail.getAttribute('data-t0'))).toBeLessThanOrEqual(4.01);
  const playhead = page.getByRole('slider', { name: 'Playhead' });
  await page.getByRole('button', { name: 'Listen to join' }).focus(); // arrows inside the transcript navigate words
  const joinTime = await playhead.getAttribute('aria-valuetext');
  await page.keyboard.press('ArrowLeft');
  await expect(playhead).not.toHaveAttribute('aria-valuetext', joinTime!);
  await page.keyboard.press('ArrowRight');
  await expect(playhead).toHaveAttribute('aria-valuetext', joinTime!);
  await page.getByRole('button', { name: 'Listen to join' }).click();
  const play = page.locator('[data-command="review.play"]');
  await expect(play).toHaveAccessibleName('Pause');
  await expect(play).toHaveAccessibleName('Play');
  await page.keyboard.press('Control+z');
  await expect(page.locator('.join-info')).toHaveCount(0);
  await expect(tc).toContainText('/' + original);
  await expect(voice).toHaveAttribute('d', before!);
});
