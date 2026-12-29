import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { createBoardPlayer, type BoardPlayer, type PlayBoard } from '../../src/lib/boardPlayer';

const board: PlayBoard = {
  width: 16, height: 9, fps: 30, sources: { a: { light: ['a.mp4'] } },
  shots: [
    { at: 0, dur: 1, picture: { kind: 'video', source: 'a' } },
    { at: 1, dur: 2, picture: { kind: 'missing', say: 'second part' } },
  ],
};
let root: HTMLElement;
let player: BoardPlayer;

beforeEach(() => {
  vi.useFakeTimers();
  vi.spyOn(HTMLMediaElement.prototype, 'load').mockImplementation(() => undefined);
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => undefined);
  vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined);
  vi.spyOn(HTMLMediaElement.prototype, 'readyState', 'get').mockReturnValue(2);
  vi.spyOn(HTMLMediaElement.prototype, 'duration', 'get').mockReturnValue(10);
  root = document.createElement('div');
  player = createBoardPlayer(root);
  player.load(board);
});
afterEach(() => {
  player.destroy();
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function audio(time: () => number, options: Partial<AudioContext> = {}) {
  vi.stubGlobal('AudioContext', class {
    state = options.state ?? 'running';
    get currentTime() { return time(); }
    getOutputTimestamp = options.getOutputTimestamp;
    resume = options.resume ?? (() => Promise.resolve());
    close() { return Promise.resolve(); }
  });
}

async function playFor(ms: number) {
  void player.play();
  await vi.advanceTimersByTimeAsync(ms);
}

it('plays the picture on the page clock when a running context stands still', async () => {
  audio(() => 4);
  await playFor(500);
  expect(player.time).toBeGreaterThan(0);
  expect(HTMLMediaElement.prototype.play).toHaveBeenCalled();
  const at = player.time;
  vi.advanceTimersByTime(1000);
  expect(player.time).toBeCloseTo(at + 1);
  expect(root.textContent).toContain('second part');
  player.seek(0.2);
  expect(player.time).toBeCloseTo(0.2);
  expect(root.textContent).not.toContain('second part');
  player.pause();
  const paused = player.time;
  vi.advanceTimersByTime(500);
  expect(player.time).toBe(paused);
  await playFor(3500);
  expect([player.time, player.ended]).toEqual([3, true]);
});

it('starts within half a second even if resume never settles', async () => {
  audio(() => 0, { state: 'suspended', resume: () => new Promise(() => {}) });
  await playFor(500);
  expect(player.time).toBeGreaterThan(0);
  expect(HTMLMediaElement.prototype.play).toHaveBeenCalled();
});

it('counts the wait for the first sound in the half second if the clock stalls during the lead', async () => {
  audio(() => Math.min(0.04, performance.now() / 1000));
  vi.stubGlobal('fetch', () => new Promise(() => {}));
  player.load({ ...board, sound: [{ at: 0, dur: 3, url: 'a.wav', from: 0 }] });
  await playFor(500);
  expect(player.time).toBeGreaterThan(0);
});

it('continues from the current frame if sound stops in the middle of a part', async () => {
  audio(() => Math.min(0.8, performance.now() / 1000));
  await playFor(800);
  expect(player.time).toBeCloseTo(0.72);
  vi.advanceTimersByTime(1000);
  expect(player.time).toBeGreaterThan(1);
  expect(root.textContent).toContain('second part');
});

it('does not jump back or wait for sound to catch up when the context starts late', async () => {
  audio(() => Math.max(0, performance.now() / 1000 - 1));
  await playFor(1000);
  const at = player.time;
  expect(at).toBeGreaterThan(0.5);
  vi.advanceTimersByTime(200);
  expect(player.time).toBeCloseTo(at + 0.2, 1);
  player.pause();
  const paused = player.time;
  await playFor(500);
  expect(player.time).toBeCloseTo(paused + 0.5 - 0.08);
});

it('follows the sound reaching the output, including its timestamp and the 80 ms lead', async () => {
  const clock = () => 4 + performance.now() / 2000;
  audio(clock, { getOutputTimestamp: () => ({ contextTime: clock() - 0.05, performanceTime: performance.now() - 10 }) });
  await playFor(1000);
  expect(player.time).toBeCloseTo(0.5 - 0.05 + 0.01 - 0.08);
});

it('uses the running sound clock when every output timestamp pairs zero with a fresh page time', async () => {
  audio(() => performance.now() / 2000, { getOutputTimestamp: () => ({ contextTime: 0, performanceTime: performance.now() }) });
  await playFor(1000);
  expect(player.time).toBeCloseTo(0.5 - 0.08);
});

it('keeps sound in charge when WebKitGTK puts the output a whole context lifetime in the future', async () => {
  const clock = () => performance.now() / 1000;
  audio(clock, { getOutputTimestamp: () => ({ contextTime: clock(), performanceTime: 2 * performance.now() }) });
  await playFor(450);
  expect(player.time).toBeCloseTo(0.45 - 0.08);
  player.seek(1);
  vi.advanceTimersByTime(500);
  expect(player.time).toBeCloseTo(1.5 - 0.08);
});
