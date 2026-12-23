// The storyboard player (#849) on a fixed example board, measured: every animation frame the frame number drawn in the
// picture on screen is read back and compared with what the board says should be there at the player's (sound) time.
import { createReadStream, statSync } from 'node:fs';
import { createServer, type Server } from 'node:http';
import { join } from 'node:path';
import type { AddressInfo } from 'node:net';
import { expect, test, type Page } from '@playwright/test';
import { build } from 'vite';
import type { BoardPlayer, PlayBoard } from '../../src/lib/boardPlayer';
import { exampleBoard, FILES, FPS } from './fixtures/example-board';
import { makeMedia } from './fixtures/media';

// The targets of #849 hold on a normal computer: frames, ms, ms. A shared CI runner without a graphics card stalls for
// longer than a frame by itself, so there the test only catches a player that is clearly broken.
const LIMIT = process.env.CI ? { p95: 4, firstNew: 120, change: 500 } : { p95: 2, firstNew: 34, change: 200 };

declare global {
  interface Window {
    player: BoardPlayer;
    make: (board: unknown, options?: unknown) => BoardPlayer;
    samples: { t: number; playing: boolean; code: number | null; at: number }[];
    starts: { when: number; offset: number; duration: number }[];
    read: () => number | null;
  }
}

test.describe.configure({ timeout: 180_000 });

let server: Server;
let origin = '';
/** Per file name: 'missing' answers 404, a number delays the answer by that many ms. */
const faults = new Map<string, 'missing' | number>();

test.beforeAll(async ({}, info) => {
  const media = join(info.project.outputDir, 'board-media');
  await makeMedia(media);
  const out = await build({
    configFile: false, logLevel: 'error',
    build: { write: false, minify: false, lib: { entry: join(process.cwd(), 'src/lib/boardPlayer.ts'), formats: ['es'], fileName: 'player' } },
  });
  const script = (Array.isArray(out) ? out[0] : (out as { output: { code?: string }[] })).output[0].code!;
  const types: Record<string, string> = { mp4: 'video/mp4', wav: 'audio/wav', svg: 'image/svg+xml' };
  server = createServer((req, res) => {
    const name = new URL(req.url!, 'http://x').pathname.slice(1);
    if (!name) {
      res.writeHead(200, { 'Content-Type': 'text/html', 'Content-Security-Policy': "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'" });
      return res.end('<!doctype html><style>body{margin:0;background:black}#box{width:640px}</style><button id="play">play</button><div id="box"></div><script type="module" src="/harness.js"></script>');
    }
    if (name === 'player.js' || name === 'harness.js') {
      res.writeHead(200, { 'Content-Type': 'text/javascript' });
      return res.end(name === 'player.js' ? script : HARNESS);
    }
    const fault = faults.get(name);
    const send = () => {
      let size: number;
      try {
        if (fault === 'missing') throw new Error('missing');
        size = statSync(join(media, name)).size;
      } catch {
        res.writeHead(404);
        return res.end();
      }
      const range = /bytes=(\d+)-(\d*)/.exec(req.headers.range ?? '');
      const from = range ? Number(range[1]) : 0;
      const to = range && range[2] ? Math.min(size - 1, Number(range[2])) : size - 1;
      res.writeHead(range ? 206 : 200, {
        'Content-Type': types[name.split('.').pop()!] ?? 'application/octet-stream', 'Content-Length': to - from + 1, 'Accept-Ranges': 'bytes', 'Cache-Control': 'no-store',
        ...(range ? { 'Content-Range': `bytes ${from}-${to}/${size}` } : {}),
      });
      createReadStream(join(media, name), { start: from, end: to }).pipe(res);
    };
    if (typeof fault === 'number') setTimeout(send, fault);
    else send();
  });
  await new Promise<void>((r) => server.listen(0, '127.0.0.1', r));
  origin = `http://127.0.0.1:${(server.address() as AddressInfo).port}/`;
});
test.afterAll(() => {
  server?.closeAllConnections();
  server?.close();
});
test.beforeEach(() => faults.clear());

// Runs in the page. `read` decodes the number in the topmost visible video; null when a still or a panel is on top.
const HARNESS = `
import { createBoardPlayer } from './player.js';
window.make = (board, options) => createBoardPlayer(document.getElementById('box'), options);
window.starts = [];
const start = AudioBufferSourceNode.prototype.start;
AudioBufferSourceNode.prototype.start = function (when, offset, duration) {
  window.starts.push({ when, offset: offset ?? 0, duration: duration ?? this.buffer.duration });
  return start.apply(this, arguments);
};
const canvas = document.createElement('canvas');
canvas.width = 16; canvas.height = 1;
const g = canvas.getContext('2d', { willReadFrequently: true });
window.read = () => {
  const top = [...document.querySelectorAll('[data-layer]')]
    .filter((e) => Number(e.style.opacity || 1) > 0.5 && e.style.display !== 'none')
    .sort((a, b) => Number(b.style.zIndex) - Number(a.style.zIndex))[0];
  const video = top && top.querySelector('video');
  if (!video || video.readyState < 2) return null;
  g.drawImage(video, 0, 0, video.videoWidth, video.videoHeight / 6, 0, 0, 16, 1);
  const data = g.getImageData(0, 0, 16, 1).data;
  let value = 0;
  for (let bit = 0; bit < 16; bit++) if (data[bit * 4] > 127) value |= 1 << bit;
  return value;
};
window.samples = [];
// It looks after the frame's callbacks have run, the player's among them: what was just drawn, at the time it was drawn.
const sample = () => {
  const p = window.player;
  if (p) window.samples.push({ t: p.time, playing: p.playing, code: window.read(), at: performance.now() });
  if (window.samples.length > 5000) window.samples.shift();
};
const probe = () => {
  setTimeout(sample);
  requestAnimationFrame(probe);
};
document.getElementById('play').onclick = () => window.player.play();
window.startProbe = () => requestAnimationFrame(probe);
`;

async function open(page: Page, board: PlayBoard = exampleBoard(), options: { videos?: number } = {}): Promise<void> {
  await page.goto(origin);
  await page.waitForFunction(() => !!window.make);
  await page.evaluate(([b, o]) => {
    window.player = window.make(b, o);
    window.player.load(b as PlayBoard);
    (window as unknown as { startProbe: () => void }).startProbe();
  }, [board, options] as const);
}

/** The number that should be on screen at output time t, from the board alone. */
function expected(board: PlayBoard, t: number): { shot: number; code: number } {
  let i = board.shots.findIndex((s) => t < s.at + s.dur);
  if (i < 0) i = board.shots.length - 1;
  const shot = board.shots[i];
  const pic = shot.picture as { source: string; from: number };
  const from = pic.from + Math.min(t - shot.at, shot.dur - 0.001);
  const chunk = Math.floor(from / 30);
  const file = FILES.find((f) => f.name === `${pic.source}${chunk}.mp4`)!;
  return { shot: i, code: (file.code << 12) | Math.floor((from - chunk * 30) * FPS + 1e-6) };
}

/** The picture on screen is the one the board asks for at the player's time, within `frames`. */
async function shows(page: Page, board: PlayBoard, frames = 1): Promise<void> {
  await expect.poll(async () => {
    const { t, code } = await page.evaluate(() => ({ t: window.player.time, code: window.read() }));
    return code === null ? Infinity : Math.abs(code - expected(board, t).code);
  }, { intervals: [20], timeout: 10_000 }).toBeLessThanOrEqual(frames);
}

interface Measured { p50: number; p95: number; worst: number; firstNew: number[]; samples: number; notVideo: number }

/** Errors in frames for every sample taken while playing. A sample that shows another shot, or no picture at all,
 * counts as late by the time since the cut: nothing is left out. */
function measure(board: PlayBoard, samples: Window['samples']): Measured {
  const errors: number[] = [];
  const firstNew: number[] = [];
  let notVideo = 0;
  let waiting = -1;
  let last = -1;
  for (const s of samples.filter((x) => x.playing && x.t > 0.05 && x.t < 14)) {
    const want = expected(board, s.t);
    const cut = board.shots[want.shot].at;
    if (want.shot !== last) {
      if (last >= 0) waiting = want.shot;
      last = want.shot;
    }
    const right = s.code !== null && s.code >> 12 === want.code >> 12 && Math.abs(s.code - want.code) <= 12;
    if (s.code === null) notVideo++;
    errors.push(right ? Math.abs(s.code! - want.code) : (s.t - cut) * FPS + 1);
    if (waiting === want.shot && right) {
      firstNew.push((s.t - cut) * 1000);
      waiting = -1;
    }
  }
  errors.sort((a, b) => a - b);
  const q = (p: number) => errors[Math.min(errors.length - 1, Math.floor(p * errors.length))];
  return { p50: q(0.5), p95: q(0.95), worst: errors.at(-1)!, firstNew, samples: errors.length, notVideo };
}

const report = (name: string, value: string) => {
  test.info().annotations.push({ type: name, description: value });
  console.log(`      ${name}: ${value}`);
};

async function playThrough(page: Page, name: string): Promise<Measured> {
  const board = exampleBoard();
  await page.locator('#play').click();
  await page.waitForFunction(() => window.player.ended, undefined, { timeout: 40_000 });
  const m = measure(board, await page.evaluate(() => window.samples));
  const f = [...m.firstNew].sort((a, b) => a - b);
  report(name, `error p50 ${m.p50.toFixed(1)} p95 ${m.p95.toFixed(1)} worst ${m.worst.toFixed(1)} frames over ${m.samples} samples (${m.notVideo} without video); first new frame after a cut: median ${f[Math.floor(f.length / 2)]?.toFixed(0)} ms, worst ${f.at(-1)?.toFixed(0)} ms of ${f.length} [${m.firstNew.map((x) => x.toFixed(0)).join(' ')}]`);
  return m;
}

test('12 cuts over two files play on time, in picture and sound', async ({ page }) => {
  await open(page);
  await shows(page, exampleBoard(), 0);
  let held = 0;
  const watch = setInterval(() => void page.evaluate(() => window.player.stats().heldSeconds).then((h) => (held = Math.max(held, h)), () => undefined), 500);
  const m = await playThrough(page, 'three video elements');
  clearInterval(watch);
  expect(m.firstNew).toHaveLength(11);
  expect(m.p95).toBeLessThanOrEqual(LIMIT.p95);
  expect(m.worst).toBeLessThanOrEqual(6);
  expect(Math.max(...m.firstNew)).toBeLessThanOrEqual(LIMIT.firstNew);
  expect(held).toBeGreaterThan(0);
  expect(held).toBeLessThanOrEqual(12); // 10 s ahead, and the part being heard
  report('sound held', `${held.toFixed(1)} s at most`);
  // the sound is scheduled gapless: each part starts where the one before ends, at exact times
  const starts = (await page.evaluate(() => window.starts)).sort((a, b) => a.when - b.when);
  const gaps = starts.slice(1).map((s, i) => Math.abs(s.when - (starts[i].when + starts[i].duration)));
  expect(Math.max(...gaps)).toBeLessThan(0.001);
  expect(starts.reduce((a, s) => a + s.duration, 0)).toBeCloseTo(13.4, 1);
});

test('pause holds the exact frame, seek shows the exact frame, the end stops', async ({ page }) => {
  const board = exampleBoard();
  await open(page);
  await page.locator('#play').click();
  await page.waitForFunction(() => window.player.time > 1.5);
  await page.evaluate(() => window.player.pause());
  await shows(page, board, 0);
  const at = await page.evaluate(() => window.player.time);
  await page.waitForTimeout(400);
  expect(await page.evaluate(() => window.player.time)).toBe(at);
  const took: number[] = [];
  for (const t of [7.9, 8.6, 0.2, 12.9, 5.05]) {
    await page.evaluate((x) => window.player.seek(x), t);
    const t0 = Date.now();
    await shows(page, board, 0);
    took.push(Date.now() - t0);
  }
  report('paused seek to exact frame', `${took.join(', ')} ms`);
  await page.evaluate(() => window.player.seek(12.8));
  await page.locator('#play').click();
  await page.waitForFunction(() => window.player.ended);
  expect(await page.evaluate(() => [window.player.playing, window.player.time])).toEqual([false, 13.4]);
  await shows(page, board, 1);
  await page.locator('#play').click(); // again, from the start
  await page.waitForFunction(() => window.player.playing && window.player.time > 0.2 && window.player.time < 3);
});

test('a board changed while playing shows its new picture within 200 ms', async ({ page }) => {
  const board = exampleBoard();
  await open(page);
  await page.locator('#play').click();
  await page.waitForFunction(() => window.player.time > 0.3);
  // first a file an element already holds, then one none has opened
  for (const [name, source, from, code] of [['a file already open', 'field', 11, 3], ['a file not opened yet', 'talk', 35, 2]] as const) {
    const changed = structuredClone(board);
    changed.shots[0].picture = { ...changed.shots[0].picture, source, from };
    await page.evaluate(() => window.player.seek(0.3));
    const ms = await page.evaluate(async ([b, start, file]) => {
      const t0 = performance.now();
      window.player.load(b);
      for (;;) {
        await new Promise((r) => requestAnimationFrame(() => setTimeout(r)));
        const seen = window.read();
        if (seen !== null && seen >> 12 === file && Math.abs((seen & 4095) - ((start % 30) + window.player.time) * 30) <= 6) return performance.now() - t0;
        if (performance.now() - t0 > 5000) return Infinity;
      }
    }, [changed, from, code] as const);
    report(`changed board to new picture, ${name}`, `${ms.toFixed(0)} ms`);
    expect(ms).toBeLessThanOrEqual(LIMIT.change);
    expect(await page.evaluate(() => window.player.playing)).toBe(true);
  }
});

test('a missing file shows its still and says so while the sound goes on', async ({ page }) => {
  faults.set('field0.mp4', 'missing');
  await open(page);
  await page.evaluate(() => window.player.seek(1.5));
  await expect(page.getByText('Picture on its way')).toBeVisible();
  await expect(page.locator('[data-flat] img')).toHaveAttribute('src', 'still.svg');
  await page.locator('#play').click();
  await page.waitForFunction(() => window.player.time > 2.4); // into the next shot, which is there
  await shows(page, exampleBoard(), 6);
  await expect(page.getByText('Picture on its way')).toBeHidden();
});

test('a slow file shows the still until the picture arrives, then catches up', async ({ page }) => {
  faults.set('field0.mp4', 3000);
  await open(page);
  await page.locator('#play').click();
  await page.waitForFunction(() => window.player.time > 1.6);
  await expect(page.getByText('Picture on its way')).toBeVisible();
  await page.waitForFunction(() => window.player.time > 6.4);
  await shows(page, exampleBoard(), 6);
});

test('one video element still plays, cutting through the still', async ({ page }) => {
  await open(page, exampleBoard(), { videos: 1 });
  await expect(page.locator('video')).toHaveCount(1);
  await expect(page.getByText('Sketch · simple playback')).toBeVisible();
  const m = await playThrough(page, 'one video element (fallback, no target)');
  expect(m.p50).toBeLessThanOrEqual(3);
});

test('a phone uses two video elements and keeps the same times', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 800 });
  await open(page);
  await expect(page.locator('video')).toHaveCount(2);
  const m = await playThrough(page, 'two video elements (phone size)');
  expect(m.p95).toBeLessThanOrEqual(LIMIT.p95);
  expect(m.worst).toBeLessThanOrEqual(6);
  expect(Math.max(...m.firstNew)).toBeLessThanOrEqual(LIMIT.firstNew);
});

test('cards, captions, stills, missing shots, joins, camera and music are on the picture', async ({ page }) => {
  const board: PlayBoard = {
    width: 16, height: 9, fps: FPS,
    sources: { talk: { light: ['talk0.mp4'], voice: 'talk.wav' }, field: { light: ['field0.mp4'] } },
    shots: [
      { at: 0, dur: 3, voice: { source: 'talk', from: 0 }, picture: { kind: 'video', source: 'talk', from: 0 }, camera: { from: [1, 0, 0], to: [1.3, 0.05, 0] } },
      { at: 3, dur: 2, voice: { source: 'talk', from: 8 }, picture: { kind: 'missing', say: 'the instrument close up' } },
      { at: 5, dur: 2, voice: { source: 'talk', from: 12 }, picture: { kind: 'still', url: 'still.svg' }, join: { style: 'dip', s: 0.4 } },
    ],
    inserts: [{ at: 1, dur: 1, picture: { kind: 'video', source: 'field', from: 2 }, join: { style: 'dissolve', s: 0.4 }, leave: { style: 'whip', s: 0.2 } }],
    cards: [{ at: 0, dur: 2, title: 'A title', text: 'and a line', box: [0.05, 0.6, 0.5, 0.2] }],
    captions: [{ at: 0, dur: 3, lines: ['We measured it', 'by hand'], y: 0.9, size: 0.06 }],
    music: { url: 'music.wav', gain: 0.5, under: 0.3 },
  };
  await open(page, board);
  await page.evaluate(() => window.player.seek(0.5));
  await expect(page.getByText('A title')).toBeVisible();
  await expect(page.getByText('by hand')).toBeVisible();
  await expect(page.getByText('Sketch', { exact: true })).toBeVisible();
  const scale = () => page.evaluate(() => [...document.querySelectorAll<HTMLElement>('[data-layer]')].map((e) => (e.firstElementChild as HTMLElement).style.transform).join(' '));
  await expect.poll(scale).toContain('scale(1.05)');
  await page.evaluate(() => window.player.seek(1.2)); // half way into the dissolve: the speaker shows through
  await expect.poll(() => page.evaluate(() => [...document.querySelectorAll<HTMLElement>('[data-layer]')].map((e) => Number(e.style.opacity)).filter((o) => o > 0.01).sort())).toEqual([0.5, 1]);
  await page.evaluate(() => window.player.seek(1.9));
  await expect(page.getByText('approximate')).toBeVisible();
  await page.evaluate(() => window.player.seek(3.5));
  await expect(page.getByText('Missing shot: the instrument close up')).toBeVisible();
  await expect(page.getByText('by hand')).toBeHidden();
  await page.evaluate(() => window.player.seek(5));
  await expect.poll(() => page.evaluate(() => Number(document.querySelector<HTMLElement>('[data-dip]')!.style.opacity))).toBeCloseTo(1, 1);
  await page.evaluate(() => window.player.seek(5.8));
  await expect(page.locator('[data-flat] img')).toBeVisible();
  await page.evaluate(() => window.player.seek(0));
  await page.locator('#play').click();
  await page.waitForFunction(() => window.player.time > 0.8);
  const music = await page.evaluate(() => window.player.stats().music!);
  expect(music.gain).toBeLessThan(0.3); // lowered under speech
  expect(Math.abs(music.time - (await page.evaluate(() => window.player.time)))).toBeLessThan(0.3);
});

test('50 loads and 50 players leave nothing behind', async ({ page }) => {
  await open(page);
  const cdp = await page.context().newCDPSession(page);
  await cdp.send('Performance.enable');
  const count = async () => {
    await cdp.send('HeapProfiler.collectGarbage');
    await cdp.send('HeapProfiler.collectGarbage');
    const { metrics } = await cdp.send('Performance.getMetrics');
    const get = (n: string) => metrics.find((m) => m.name === n)!.value;
    return { nodes: get('Nodes'), listeners: get('JSEventListeners'), heap: get('JSHeapUsedSize') / 1e6 };
  };
  const cycle = (n: number) => page.evaluate(async ([b, times]) => {
    for (let i = 0; i < (times as number); i++) {
      window.player.load(b as PlayBoard);
      window.player.seek((i % 13) + 0.1);
      await window.player.play();
      await new Promise((r) => setTimeout(r, 30));
      window.player.pause();
    }
  }, [exampleBoard(), n] as const);
  await page.locator('#play').click();
  await cycle(5);
  const before = await count();
  await cycle(50);
  const after = await count();
  await expect(page.locator('video')).toHaveCount(3);
  expect(await page.evaluate(() => window.player.stats().heldSeconds)).toBeLessThanOrEqual(12);
  await page.evaluate(async (b) => {
    window.player.destroy();
    for (let i = 0; i < 50; i++) {
      const p = window.make(b);
      p.load(b as PlayBoard);
      await p.play();
      p.destroy();
    }
    window.player = undefined as never;
    window.samples = [];
    window.starts = [];
  }, exampleBoard());
  await expect(page.locator('#box > *')).toHaveCount(0);
  await page.waitForTimeout(500);
  const gone = await count();
  report('leaks', `nodes ${before.nodes} -> ${after.nodes} after 50 loads -> ${gone.nodes} after 50 players; listeners ${before.listeners} -> ${after.listeners} -> ${gone.listeners}; heap ${before.heap.toFixed(1)} -> ${after.heap.toFixed(1)} -> ${gone.heap.toFixed(1)} MB`);
  expect(after.nodes).toBeLessThan(before.nodes + 60);
  expect(after.listeners).toBeLessThan(before.listeners + 20);
  expect(gone.nodes).toBeLessThan(before.nodes + 60);
  expect(gone.listeners).toBeLessThanOrEqual(before.listeners);
  expect(gone.heap).toBeLessThan(before.heap + 8);
});
