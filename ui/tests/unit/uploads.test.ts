import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '../../src/lib/api';
import { app } from '../../src/lib/app.svelte';
import { calmer, leftText, rateOf, sentOf, uploads, uploadText, type Calm } from '../../src/lib/uploads.svelte';
import type { TakeFile } from '../../src/lib/types';

const MB = 1024 * 1024;
const big = (name: string, size: number) => { const f = new File(['x'], name); Object.defineProperty(f, 'size', { value: size }); return f; };
const here = (name: string, size: number): TakeFile => ({ name, size, mtime: 1, kind: 'video' });
const row = (name = 'big.mp4') => uploads.rows.filter((u) => u.name === name).at(-1)!;
const asked = () => { const e = new Event('beforeunload', { cancelable: true }); window.dispatchEvent(e); return e.defaultPrevented; };

let there: TakeFile[] = [];
let away = false;
/** Every upload that was started, held until the test ends it. */
let sends: { name: string; signal?: AbortSignal; sent: (n: number) => void; done: () => void; drop: (status?: number) => void; paused?: (n: number) => void }[] = [];

beforeEach(() => {
  vi.useFakeTimers();
  there = []; away = false; sends = [];
  app.client.resumable = true;
  app.route = { view: 'new', take: 'Shoot', profile: 'talking-head' };
  vi.spyOn(app.client, 'files').mockImplementation(async (take) => { if (away) throw new ApiError(0, null); return { take, path: '', files: [...there], other: 0 }; });
  vi.spyOn(app.client, 'dropUpload').mockResolvedValue({ dropped: 1 });
  vi.spyOn(app.client, 'upload').mockImplementation((_take, file, progress, signal, paused) => new Promise((ok, no) => {
    signal?.addEventListener('abort', () => no(new ApiError(0, null)));
    sends.push({
      name: file.name, signal, paused, sent: (n) => progress(n, file.size),
      done: () => { there.push(here(file.name, file.size)); ok({ file: file.name, size: file.size }); },
      drop: (status = 0) => no(new ApiError(status, null)),
    });
  }));
});
afterEach(async () => {
  for (const u of uploads.rows) uploads.cancel(u.id);
  await vi.advanceTimersByTimeAsync(20_000);
  uploads.rows = [];
  vi.unstubAllGlobals();
  vi.useRealTimers();
  vi.restoreAllMocks();
});
const settle = () => vi.advanceTimersByTimeAsync(0);

describe('words', () => {
  it('says how much of a file has gone in the unit of the whole', () => {
    expect(sentOf(16.4 * MB, 57 * MB)).toBe('16 of 57 MB');
    expect(sentOf(0, 57 * MB)).toBe('0 of 57 MB');
    expect(sentOf(0.4 * MB, 5.7 * MB)).toBe('0.4 of 5.7 MB');
    expect(sentOf(1.25 * 1024 * MB, 12 * 1024 * MB)).toBe('1.3 of 12.0 GB');
    expect(sentOf(57 * MB, 57 * MB)).toBe('57 of 57 MB');
    expect(sentOf(300, 900)).toBe('300 of 900 B');
  });
  it('says the time left in round steps', () => {
    expect([0, 10, 20, 60, 180, 7200].map(leftText)).toEqual(['under 10 s left', 'about 10 s left', 'about 20 s left', 'about 1 min left', 'about 3 min left', 'about 2 h left']);
  });
  it('names each state', () => {
    const u = { sent: 16 * MB, size: 57 * MB, left: 20, error: null };
    expect(uploadText({ ...u, state: 'sending' })).toBe('16 of 57 MB · about 20 s left');
    expect(uploadText({ ...u, state: 'sending', left: null })).toBe('16 of 57 MB');
    expect(uploadText({ ...u, state: 'paused' })).toBe('Paused at 16 MB, goes on by itself');
    expect(uploadText({ ...u, state: 'waiting', sent: 0 })).toBe('0 of 57 MB · waiting');
  });
});

describe('the time left', () => {
  it('is calm: a guess that jumps about changes nothing, a slower line does after a while', () => {
    let c: Calm = { step: null, at: 0, higher: null };
    const shown: (number | null)[] = [];
    for (let t = 0; t < 20; t++) { c = calmer(c, 30 - t + (t % 2 ? 7 : -7), t); shown.push(c.step); }
    const changes = shown.filter((s, i) => i && s !== shown[i - 1]).length;
    expect(changes).toBeLessThanOrEqual(3);
    expect(shown).toEqual([...shown].sort((a, b) => b! - a!)); // it only goes down
    c = { step: 20, at: 0, higher: null };
    for (let t = 1; t <= 5; t++) { c = calmer(c, 170, t); expect(c.step).toBe(20); }
    expect(calmer(c, 170, 6).step).toBe(180);
  });
  it('is not guessed from less than two seconds', () => {
    expect(rateOf([{ at: 0, sent: 0 }, { at: 1, sent: 5 }])).toBeNull();
    expect(rateOf([{ at: 0, sent: 0 }, { at: 2, sent: 10 }])).toBe(5);
    expect(rateOf([])).toBeNull();
  });
});

describe('uploads', () => {
  it('sends one file after the other and asks before the tab closes only meanwhile', async () => {
    expect(asked()).toBe(false);
    uploads.add('Shoot', [big('a.mp4', MB), big('b.mp4', MB)]);
    await settle();
    expect(sends.map((s) => s.name)).toEqual(['a.mp4']);
    expect([row('a.mp4').state, row('b.mp4').state]).toEqual(['sending', 'waiting']);
    expect(uploads.active).toHaveLength(2);
    expect(asked()).toBe(true);
    sends[0].sent(MB / 2);
    expect(uploads.progress('Shoot')).toEqual({ sent: MB / 2, size: 2 * MB, paused: false });
    sends[0].done(); await settle();
    expect(sends.map((s) => s.name)).toEqual(['a.mp4', 'b.mp4']);
    expect(uploads.progress('Shoot')).toMatchObject({ sent: MB, size: 2 * MB }); // what is done still counts
    sends[1].done(); await settle();
    expect(uploads.rows.map((u) => u.state)).toEqual(['done', 'done']);
    expect(uploads.active).toEqual([]);
    expect(uploads.progress('Shoot')).toBeNull();
    expect(asked()).toBe(false);
  });

  it('shows the rate and the time left of what is being sent', async () => {
    uploads.add('Shoot', [big('big.mp4', 57 * MB)]);
    await settle();
    for (let s = 0; s <= 8; s++) { sends[0].sent((s * 2 + 1) * MB); await vi.advanceTimersByTimeAsync(1000); }
    expect(row().rate).toBeGreaterThan(1.7 * MB);
    expect(row().rate).toBeLessThan(2.3 * MB);
    expect(uploadText(row())).toMatch(/^17 of 57 MB · about [23]0 s left$/);
  });

  it('waits for a server that is away for as long as that takes, then goes on where it was', async () => {
    uploads.add('Shoot', [big('big.mp4', 57 * MB)]);
    await settle();
    sends[0].sent(20 * MB);
    away = true;
    sends[0].paused!(16 * MB);
    expect(uploadText(row())).toBe('Paused at 16 MB, goes on by itself');
    sends[0].drop(); await settle();
    await vi.advanceTimersByTimeAsync(3600_000); // an hour
    expect(uploadText(row())).toBe('Paused at 16 MB, goes on by itself');
    expect(asked()).toBe(true);
    expect(sends).toHaveLength(1);
    away = false;
    await vi.advanceTimersByTimeAsync(3000);
    expect(sends).toHaveLength(2);
    sends[1].sent(18 * MB);
    expect(row()).toMatchObject({ state: 'sending', sent: 18 * MB });
    sends[1].done(); await settle();
    expect(row().state).toBe('done');
  });

  it('is done when the file is there and only the last answer was lost', async () => {
    vi.stubGlobal('fetch', async () => new Response('clip'));
    uploads.add('Shoot', [new File(['clip'], 'big.mp4')]);
    await settle();
    there = [here('big.mp4', 4)];
    sends[0].drop();
    await vi.advanceTimersByTimeAsync(2000);
    expect(row().state).toBe('done');
    expect(sends).toHaveLength(1);
  });

  it('fails in the end when the server answers and never takes a byte', async () => {
    uploads.add('Shoot', [big('big.mp4', MB)]);
    for (let n = 0; n < 4; n++) { await vi.advanceTimersByTimeAsync(3000); sends.at(-1)!.drop(); }
    await vi.advanceTimersByTimeAsync(3000);
    expect(row()).toMatchObject({ state: 'failed', error: 'big.mp4 could not be sent. Check that the file is still where it was, then try again.' });
    uploads.retry(row().id);
    await settle();
    expect(row().state).toBe('sending');
  });

  it('counts a connection on which nothing moves as lost', async () => {
    uploads.add('Shoot', [big('big.mp4', 57 * MB)]);
    await settle();
    sends[0].sent(16 * MB);
    away = true;
    await vi.advanceTimersByTimeAsync(50_000);
    expect(row().state).toBe('paused');
  });

  it('never says "being sent" for long while the page says that Rushes is not reachable', async () => {
    uploads.add('Shoot', [big('big.mp4', 57 * MB)]);
    await settle();
    sends[0].sent(16 * MB);
    await vi.advanceTimersByTimeAsync(10_000);
    expect(row().state).toBe('sending');
    app.lost = 'away'; away = true;
    await vi.advanceTimersByTimeAsync(4000);
    app.lost = false;
    expect(uploadText(row())).toBe('Paused at 16 MB, goes on by itself');
  });

  it('cancels in every state, takes away what had arrived, and sends the next file', async () => {
    uploads.add('Shoot', [big('a.mp4', 57 * MB), big('b.mp4', 57 * MB), big('c.mp4', 57 * MB)]);
    await settle();
    uploads.cancel(row('b.mp4').id); // waiting
    expect(app.client.dropUpload).not.toHaveBeenCalled();
    uploads.cancel(row('a.mp4').id); // being sent
    await settle();
    expect(sends[0].signal!.aborted).toBe(true);
    expect(app.client.dropUpload).toHaveBeenCalledWith('Shoot', 'a.mp4');
    expect(sends.map((s) => s.name)).toEqual(['a.mp4', 'c.mp4']);
    away = true;
    sends[1].paused!(8 * MB); sends[1].drop(); await settle();
    expect(row('c.mp4').state).toBe('paused');
    uploads.cancel(row('c.mp4').id); // paused
    expect(row('c.mp4').state).toBe('cancelled');
    expect(uploads.of('Shoot')).toEqual([]);
    expect(asked()).toBe(false);
  });

  it('takes the old part away before another file goes up under the same name', async () => {
    let gone!: () => void;
    vi.mocked(app.client.dropUpload).mockImplementation(() => new Promise((ok) => { gone = () => ok({ dropped: 1 }); }));
    uploads.add('Shoot', [big('big.mp4', 57 * MB)]);
    await settle();
    uploads.cancel(row().id);
    uploads.add('Shoot', [big('big.mp4', 90 * MB)]);
    await vi.advanceTimersByTimeAsync(500);
    expect(sends).toHaveLength(1);
    gone(); await settle();
    expect(sends).toHaveLength(2);
    vi.mocked(app.client.dropUpload).mockResolvedValue({ dropped: 1 });
  });

  it('sends the same file once: here already, or on its way', async () => {
    vi.stubGlobal('fetch', async () => new Response('clip'));
    there = [here('big.mp4', 4)];
    uploads.add('Shoot', [new File(['clip'], 'big.mp4')]);
    await settle();
    expect(uploads.already('Shoot', 'big.mp4')).toBe(true);
    expect(uploads.of('Shoot')).toEqual([]);
    uploads.add('Shoot', [new File(['clip'], 'new.mp4')]);
    await settle();
    uploads.add('Shoot', [new File(['clip'], 'new.mp4')]);
    await settle();
    expect(uploads.of('Shoot').map((u) => [u.name, u.again])).toEqual([['new.mp4', true]]);
    expect(sends.map((s) => s.name)).toEqual(['new.mp4']);
    uploads.left('Shoot');
    expect(uploads.already('Shoot', 'big.mp4')).toBe(false);
  });

  it('says what to do about another file under a taken name', async () => {
    there = [here('big.mp4', 5)];
    uploads.add('Shoot', [big('big.mp4', 57 * MB)]);
    await settle();
    expect(row()).toMatchObject({ state: 'failed', taken: true, error: 'Another big.mp4 is already in this project. Rename this one, then add it again.' });
    uploads.add('Shoot', [big('new.mp4', MB)]);
    await settle();
    uploads.add('Shoot', [big('new.mp4', 2 * MB)]);
    expect(row('new.mp4').error).toBe('Another new.mp4 is already on its way. Rename this one, then add it again.');
    expect(sends.map((s) => s.name)).toEqual(['new.mp4']);
  });

  it('says a failure on the page that is open when its own row is not', async () => {
    const toast = vi.spyOn(app, 'toast').mockImplementation(() => undefined);
    app.route = { view: 'settings', take: null, profile: 'talking-head' };
    uploads.add('Shoot', [big('big.mp4', MB)]);
    await settle();
    sends[0].drop(507); await settle();
    expect(toast).toHaveBeenCalledWith('error', 'There is not enough space for big.mp4. Free some space on the disk, then try again.');
  });
});

it('distinguishes recordings with identical names, sizes and dates, even while sending', async () => {
  for (let i = 0; i < 20; i++) {
    const name = 'take' + i + '.avi';
    const file = (body: string) => new File([body], name, { lastModified: 123 });
    const body = 'a'.repeat(20);
    const other = file(body.slice(0, i) + 'b' + body.slice(i + 1));
    uploads.add('Shoot', [file(body)]);
    await settle();
    uploads.add('Shoot', [other]);
    await settle();
    expect(row(name)).toMatchObject({ state: 'failed', taken: true });
    sends[i].done();
    await settle();
    vi.stubGlobal('fetch', async () => new Response(body));
    uploads.add('Shoot', [other]);
    await settle();
    expect(uploads.already('Shoot', name)).toBe(false);
    expect(row(name)).toMatchObject({ state: 'failed', taken: true });
    uploads.add('Shoot', [file(body)]);
    await settle();
    expect(uploads.already('Shoot', name)).toBe(true);
    expect(sends).toHaveLength(i + 1);
  }
});

it('leaves both files alone when it cannot compare them', async () => {
  there = [here('old.mp4', 4)];
  vi.stubGlobal('fetch', async () => new Response(null, { status: 404 }));
  uploads.add('Shoot', [new File(['clip'], 'old.mp4')]);
  await settle();
  expect(row('old.mp4').error).toContain('could not compare');
  expect(sends).toHaveLength(0);
  expect(uploads.already('Shoot', 'old.mp4')).toBe(false);
});

it('does not hold the queue when a comparison stops answering', async () => {
  there = [here('old.mp4', 4)];
  vi.stubGlobal('fetch', () => new Promise(() => {}));
  uploads.add('Shoot', [new File(['clip'], 'old.mp4'), new File(['next'], 'new.mp4')]);
  await vi.advanceTimersByTimeAsync(11_000);
  expect(row('old.mp4').error).toContain('could not compare');
  expect(sends.map((s) => s.name)).toEqual(['new.mp4']);
});
