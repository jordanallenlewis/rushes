import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { ApiError } from '../../src/lib/api';
import { app } from '../../src/lib/app.svelte';
import * as look from '../../src/lib/firstLook';
import { markOf } from '../../src/lib/mark';
import { uploads, warnOnClose } from '../../src/lib/uploads.svelte';

const file = (name = 'cut.mp4', size = 4) => new File(['x'.repeat(size)], name, { lastModified: 1 });
const settled = () => vi.waitFor(() => expect(uploads.active).toEqual([]));
beforeEach(() => { vi.useFakeTimers({ shouldAdvanceTime: true }); });
afterEach(() => { uploads.forget('a'); uploads.forget('b'); vi.useRealTimers(); vi.restoreAllMocks(); });

it('pauses while Rushes cannot be reached and goes on by itself', async () => {
  const send = vi.spyOn(app.client, 'upload').mockRejectedValueOnce(new ApiError(0, null)).mockRejectedValueOnce(new ApiError(0, null)).mockResolvedValue({ file: 'cut.mp4', size: 4 });
  uploads.add('a', [file()]);
  await vi.waitFor(() => expect(uploads.of('a')[0].state).toBe('paused'));
  await vi.advanceTimersByTimeAsync(5000);
  await settled();
  expect(uploads.of('a')[0].state).toBe('done');
  expect(send).toHaveBeenCalledTimes(3);
});

it('takes a recording that is there already for what it is', async () => {
  vi.spyOn(app.client, 'upload').mockRejectedValue(new ApiError(409, null));
  const files = vi.spyOn(app.client, 'files').mockResolvedValue({ take: 'a', path: '', other: 0, files: [{ name: 'cut.mp4', size: 4, mtime: 1, kind: 'video' }] });
  const before = vi.spyOn(app.client, 'sentBefore').mockResolvedValue('cut.mp4');
  uploads.add('a', [file()]);
  await settled();
  expect(uploads.of('a')[0].state).toBe('here');
  expect(before).toHaveBeenCalledWith('a', 'cut.mp4', await markOf(file()));
});

it('keeps both files when there is no mark for a copy in the folder', async () => {
  const there = [{ name: 'copied.mp4', size: 4, mtime: 0.001, kind: 'video' as const }, { name: 'song.wav', size: 4, mtime: 900, kind: 'audio' as const }];
  vi.spyOn(app.client, 'files').mockResolvedValue({ take: 'a', path: '', other: 0, files: there });
  vi.spyOn(app.client, 'sentBefore').mockResolvedValue('');
  vi.spyOn(app.client, 'upload').mockImplementation(async (_t, f) => { if (there.some((x) => x.name === f.name)) throw new ApiError(409, null); return { file: f.name, size: f.size }; });
  uploads.add('a', [file('copied.mp4'), file('song.wav')]);
  await settled();
  expect(uploads.of('a').map((u) => [u.as, u.state])).toEqual([['copied 2.mp4', 'done'], ['song 2.wav', 'done']]);
});

it('knows a file by what is in it, not only by its name and size', async () => {
  const big = (n: number, at = 0) => { const b = new Uint8Array(900_000); b[at] = n; return new File([b], 'C0001.mp4', { lastModified: 1 }); };
  const marks = await Promise.all([big(0), big(1), big(1, 899_999), file()].map(markOf));
  expect(new Set(marks).size).toBe(4);
  expect(marks.every((m) => /^[0-9a-f]{16}$/.test(m))).toBe(true);
  expect(await markOf(new File([big(0)], 'copy.mp4', { lastModified: 2 }))).toBe(marks[0]); // a phone hands over a fresh copy
  const huge = (at: number) => { const b = new Uint8Array(40 << 20); b[at] = 1; return new File([b], 'x.mp4'); };
  expect(await markOf(huge(0))).not.toBe(await markOf(huge((40 << 20) - 1)));
});

it('deletes a project while its recording is on its way, and goes on sending when it stays', async () => {
  const send = vi.spyOn(app.client, 'upload').mockImplementation((_t, _f, _p, signal) => new Promise((_, no) => signal!.addEventListener('abort', () => no(new ApiError(0, null)))));
  const gone = vi.spyOn(app.client, 'discard').mockRejectedValue(new ApiError(400, null));
  uploads.add('a', [file()]);
  await vi.waitFor(() => expect(send).toHaveBeenCalledTimes(1));
  const no = expect(uploads.discard('a')).rejects.toBeInstanceOf(ApiError);
  await vi.advanceTimersByTimeAsync(2000); await no;
  expect(gone).toHaveBeenLastCalledWith('a', [await markOf(file())]);
  await vi.waitFor(() => expect(send).toHaveBeenCalledTimes(2));
  gone.mockResolvedValue({ removed: true });
  await uploads.discard('a');
  expect(uploads.of('a')).toEqual([]);
});

it('deletes a project right after its upload was cancelled', async () => {
  const send = vi.spyOn(app.client, 'upload').mockImplementation((_t, _f, _p, signal) => new Promise((_, no) => signal!.addEventListener('abort', () => no(new ApiError(0, null)))));
  const gone = vi.spyOn(app.client, 'discard').mockResolvedValue({ removed: true });
  uploads.add('a', [file()]);
  await vi.waitFor(() => expect(send).toHaveBeenCalled());
  uploads.cancel(uploads.of('a')[0].id);
  await uploads.discard('a');
  expect(gone).toHaveBeenCalledWith('a', [await markOf(file())]);
});

it('knows the second of two files of one name again', async () => {
  const there = [{ name: 'clip.mp4', size: 9, mtime: 1, kind: 'video' as const }, { name: 'clip 2.mp4', size: 4, mtime: 1, kind: 'video' as const }];
  vi.spyOn(app.client, 'files').mockResolvedValue({ take: 'a', path: '', other: 0, files: there });
  vi.spyOn(app.client, 'upload').mockRejectedValue(new ApiError(409, null));
  vi.spyOn(app.client, 'sentBefore').mockResolvedValue('clip 2.mp4');
  uploads.add('a', [file('clip.mp4')]);
  await settled();
  expect(uploads.of('a')).toMatchObject([{ as: 'clip 2.mp4', state: 'here' }]);
});

it('gives another recording of the same name one of its own, and loses neither', async () => {
  const there = [{ name: 'recording.mp4', size: 4, mtime: 900, kind: 'video' as const }, { name: 'clip.mp4', size: 9, mtime: 1, kind: 'video' as const }];
  vi.spyOn(app.client, 'files').mockResolvedValue({ take: 'a', path: '', other: 0, files: there });
  const sent: string[] = [];
  vi.spyOn(app.client, 'upload').mockImplementation(async (_t, f) => { if (there.some((x) => x.name === f.name)) throw new ApiError(409, null); sent.push(f.name); return { file: f.name, size: f.size }; });
  uploads.add('a', [file('山.mp4'), file('clip.mp4', 5), file('clip.mp4', 6)]);
  await settled();
  expect(sent).toEqual(['recording 2.mp4', 'clip 3.mp4', 'clip 2.mp4']);
});

it('says why a file is not taken', () => {
  expect(uploads.add('a', [file('old.3gp'), new File([], 'none.mp4')])).toEqual(['old.3gp is not a kind of file Rushes can read.', 'none.mp4 is empty.']);
});

it('sends one file after the other, each once, under a name of its own', async () => {
  const sent: string[] = [];
  vi.spyOn(app.client, 'upload').mockImplementation(async (_take, f) => { sent.push(f.name); return { file: f.name, size: f.size }; });
  expect(uploads.add('a', [file('é.mp4'), file('e.mp4', 5), file('notes.pdf'), file('é.mp4')])).toEqual(['notes.pdf is not a kind of file Rushes can read.']);
  await settled();
  expect(sent).toEqual(['e.mp4', 'e 2.mp4']);
});

it('stops at once when it is cancelled, and the next one goes on', async () => {
  vi.spyOn(app.client, 'upload').mockImplementation((_t, f, _p, signal) => (f.name === 'long.mp4' ? new Promise((_, no) => signal!.addEventListener('abort', () => no(new ApiError(0, null)))) : Promise.resolve({ file: f.name, size: f.size })));
  uploads.add('a', [file('long.mp4'), file('short.mp4')]);
  uploads.cancel(uploads.of('a')[0].id);
  await settled();
  expect(uploads.of('a').map((u) => [u.as, u.state])).toEqual([['short.mp4', 'done']]);
});

const boat = { take: 'a', name: 'our boat (1).mp4', as: 'our boat 1.mp4', size: 4, mark: '' };
const other = (at: number, closed?: true) => localStorage.setItem('rushes.uploads.other', JSON.stringify({ at, closed, rows: [boat] }));
async function reloaded() {
  vi.resetModules();
  const { uploads: next } = await import('../../src/lib/uploads.svelte');
  const { app: again } = await import('../../src/lib/app.svelte');
  return { next, again };
}
it('says after a reload what was not finished, and goes on when that very file is chosen again', async () => {
  boat.mark = await markOf(file(boat.name));
  other(Date.now(), true);
  const { next, again } = await reloaded();
  expect(next.of('a')).toMatchObject([{ name: 'our boat (1).mp4', state: 'lost' }]);
  expect(next.active).toEqual([]);
  vi.spyOn(again.client, 'upload').mockResolvedValue({ file: 'x', size: 4 });
  next.add('a', [file('our boat (1).mp4', 5)]); // another file of that name: it takes nobody's place
  await vi.waitFor(() => expect(next.of('a')).toMatchObject([{ state: 'lost' }, { as: 'our boat 1 2.mp4', state: 'done' }]));
  next.add('a', [file('our boat (1).mp4')]);
  await vi.waitFor(() => expect(next.of('a').map((u) => [u.as, u.state])).toEqual([['our boat 1 2.mp4', 'done'], ['our boat 1.mp4', 'done']]));
  expect(Object.keys(localStorage).filter((k) => k.startsWith('rushes.uploads'))).toEqual([]);
});

it('knows that another window sends it, and says when that window is gone', async () => {
  boat.mark = await markOf(file(boat.name));
  other(Date.now());
  const { next } = await reloaded();
  expect(next.of('a')).toMatchObject([{ state: 'elsewhere' }]);
  next.add('a', [file('our boat (1).mp4')]); // not sent twice
  await vi.waitFor(() => expect(next.of('a')).toHaveLength(1));
  other(Date.now() - 100_000);
  await vi.advanceTimersByTimeAsync(6000);
  expect(next.of('a')).toMatchObject([{ state: 'lost' }]);
  localStorage.removeItem('rushes.uploads.other');
  dispatchEvent(new StorageEvent('storage', { key: 'rushes.uploads.other' }));
  expect(next.of('a')).toEqual([]);
});

it('asks before the tab closes only while something is on its way', async () => {
  const off = warnOnClose();
  const closing = () => { const e = new Event('beforeunload', { cancelable: true }); dispatchEvent(e); return e.defaultPrevented; };
  expect(closing()).toBe(false);
  let done!: () => void;
  vi.spyOn(app.client, 'upload').mockReturnValue(new Promise((ok) => { done = () => ok({ file: 'cut.mp4', size: 4 }); }));
  uploads.add('a', [file()]);
  expect(closing()).toBe(true);
  done(); await settled();
  expect(closing()).toBe(false);
  off();
});

it('compares contents even when every file detail matches, including after the list refreshes', async () => {
  const sent: string[] = [];
  vi.spyOn(app.client, 'upload').mockImplementation(async (_take, f) => {
    sent.push(f.name);
    return { file: f.name, size: f.size };
  });
  const clips = Array.from({ length: 20 }, (_, i) => new File([String(i).padStart(2, '0')], 'Park.mp4', { lastModified: 1 }));
  uploads.add('a', [...clips, clips[0]]);
  await settled();
  expect(new Set(sent).size).toBe(20);
  uploads.settle('a', await Promise.all(sent.map(async (name, i) => ({ name, mark: await markOf(clips[i]) }))));
  expect(uploads.of('a')).toMatchObject([{ state: 'here', as: 'Park.mp4' }]);
  uploads.cancel(uploads.of('a')[0].id);
  uploads.add('a', [clips[4]]);
  await settled();
  uploads.add('a', [new File(['xx'], 'Park.mp4', { lastModified: 1 })]);
  await settled();
  expect(sent).toHaveLength(21);
  expect(uploads.of('a').map((u) => [u.as, u.state])).toEqual([['Park 5.mp4', 'here'], ['Park 21.mp4', 'done']]);
});

it('matches each preview to the mark the server lists, even when all the names change', async () => {
  vi.spyOn(look, 'firstLook').mockImplementation(async (f) => ({
    duration: f.size, width: 640, height: 360, still: null,
  }));
  vi.spyOn(app.client, 'upload').mockImplementation(async (_t, f) => ({ file: f.name, size: f.size }));
  const clips = Array.from({ length: 20 }, (_, i) => file('Park.mp4', i + 1));
  uploads.add('a', clips);
  await settled();
  const rows = await Promise.all(clips.map(async (f, i) => ({
    name: `Park ${20 - i}.mp4`, size: f.size, mtime: 1, kind: 'video' as const, mark: await markOf(f),
  })));
  uploads.settle('a', rows);
  for (const row of rows) {
    expect(uploads.recording('a', row).duration).toBe(row.size);
    expect(uploads.recording('a', { ...row, mark: undefined }).duration).toBeUndefined();
  }
});
