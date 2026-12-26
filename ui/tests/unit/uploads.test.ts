import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { ApiError } from '../../src/lib/api';
import { app } from '../../src/lib/app.svelte';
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
  uploads.add('a', [file()]);
  await settled();
  expect(uploads.of('a')[0].state).toBe('here');
});

it('gives another recording of the same name one of its own, and loses neither', async () => {
  const there = [{ name: 'recording.mp4', size: 4, mtime: 1, kind: 'video' as const }, { name: 'clip.mp4', size: 9, mtime: 1, kind: 'video' as const }];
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

it('says after a reload what was not finished, and goes on when the file is chosen again', async () => {
  localStorage.setItem('rushes.uploads', JSON.stringify({ a: [{ name: 'our boat (1).mp4', as: 'our boat 1.mp4', size: 4 }] }));
  vi.resetModules();
  const { uploads: next } = await import('../../src/lib/uploads.svelte');
  const { app: again } = await import('../../src/lib/app.svelte');
  expect(next.of('a')).toMatchObject([{ name: 'our boat (1).mp4', state: 'lost' }]);
  expect(next.active).toEqual([]);
  vi.spyOn(again.client, 'upload').mockResolvedValue({ file: 'x', size: 4 });
  next.add('a', [file('our boat (1).mp4')]);
  await vi.waitFor(() => expect(next.of('a')).toMatchObject([{ as: 'our boat 1.mp4', state: 'done' }]));
  expect(localStorage.getItem('rushes.uploads')).toBeNull();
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
