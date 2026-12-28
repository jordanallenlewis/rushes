import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { ApiError } from '../../src/lib/api';
import { app } from '../../src/lib/app.svelte';
import { StartSession } from '../../src/lib/startSession.svelte';
import type { ProfileRow } from '../../src/lib/types';

const none = { name: 'a', named: 'file' as const, style: null, shape: null, length: null, about: '', likely: [] };
const styles = [{ name: 'talking-head', length: 8 }, { name: 'vlog' }] as ProfileRow[];
const before = app.caps.start;
beforeEach(() => { app.caps.start = true; localStorage.clear(); vi.useFakeTimers({ shouldAdvanceTime: true }); });
afterEach(() => { app.caps.start = before; vi.useRealTimers(); vi.restoreAllMocks(); });

it('leaves the length of a style to the style, also one that nobody could pick', async () => {
  vi.spyOn(app.client, 'start').mockResolvedValue(none);
  const save = vi.spyOn(app.client, 'saveStart').mockResolvedValue({ ...none, likely: ['style', 'shape', 'length'] });
  const s = new StartSession('a'); s.styles = styles;
  await s.settle();
  expect(s.lengthNow).toBe(8);
  expect(save).toHaveBeenCalledWith('a', { likely: ['style', 'shape', 'length'], style: 'talking-head', shape: 'wide', length: null });
});

it('takes over what was picked on another page meanwhile', async () => {
  vi.spyOn(app.client, 'start').mockResolvedValue(none);
  vi.spyOn(app.client, 'saveStart').mockResolvedValue({ ...none, style: 'vlog', shape: 'upright', likely: ['length'] });
  const s = new StartSession('a'); s.styles = styles;
  await s.settle();
  expect([s.styleNow, s.shapeNow]).toEqual(['vlog', 'upright']);
});

it('stops asking for choices that can never be read, and says why', async () => {
  const ask = vi.spyOn(app.client, 'start').mockRejectedValue(new ApiError(400, null));
  const s = new StartSession('a');
  await expect(s.settle()).rejects.toBeInstanceOf(ApiError);
  expect(ask).toHaveBeenCalledTimes(1);
  expect(s.unread).toContain('Your choices cannot be read.');
});

it('keeps what the network lost while it sends the choices one by one', async () => {
  vi.spyOn(app.client, 'start').mockResolvedValue(none);
  const said = vi.spyOn(app, 'error').mockImplementation(() => undefined as never);
  let down = true; const got: object[] = [];
  vi.spyOn(app.client, 'saveStart').mockImplementation(async (_t, some) => {
    if ('style' in some) throw new ApiError(400, null);
    if (down) throw new ApiError(0, null);
    got.push(some); return none;
  });
  const s = new StartSession('a'); await s.load();
  s.choose({ style: 'gone', shape: 'upright' });
  await vi.advanceTimersByTimeAsync(100);
  expect(s.saving).not.toBe('Saved');
  down = false;
  await vi.advanceTimersByTimeAsync(5000);
  expect(got).toEqual([{ shape: 'upright' }]);
  expect(s.saving).toBe('Saved');
  expect(said).toHaveBeenCalledTimes(1);
});

it('saves the ratio and length separately unless picked by hand', async () => {
  vi.spyOn(app.client, 'start').mockResolvedValue(none);
  const save = vi.spyOn(app.client, 'saveStart').mockResolvedValue(none);
  const s = new StartSession('a');
  await s.load();
  s.choose({ about: 'Make it 9:16 and 30 seconds long.' });
  await s.settle();
  expect(save).toHaveBeenCalledWith('a', expect.objectContaining({ shape: 'upright', length: 30 }));
  s.choose({ shape: 'wide', length: 0 });
  await s.settle();
  expect(save).toHaveBeenLastCalledWith('a', expect.objectContaining({ shape: 'wide', length: 0 }));
});

it('shows the free name returned by the server', async () => {
  vi.spyOn(app.client, 'start').mockResolvedValue(none);
  vi.spyOn(app.client, 'saveStart').mockResolvedValue({ ...none, named: 'person', name: 'Sunset 2' });
  const s = new StartSession('a');
  await s.load();
  s.choose({ name: 'Sunset' });
  await vi.advanceTimersByTimeAsync(50);
  expect(s.name).toBe('Sunset 2');
});

async function project(fresh = true, mode = 'running', captionLock = '') {
  vi.spyOn(app.client, 'start').mockResolvedValue({ ...none, fresh });
  const save = vi.spyOn(app.client, 'saveStart').mockResolvedValue(none);
  const s = new StartSession('a');
  s.styles = [{ name: 'talking-head', description: '', facts: { 'captions.mode': mode }, captionLock }];
  await s.load();
  return { s, save };
}

it('does not write the wide default until Start', async () => {
  const { s, save } = await project();
  expect(s.subtitlesNow).toBe('shorts');
  expect(save).not.toHaveBeenCalled();
  await s.settle();
  expect(save).toHaveBeenCalledWith('a', expect.objectContaining({ subtitles: 'shorts' }));
});

it('follows shape, preserves an explicit On or Off, and never sends Shorts for upright', async () => {
  const { s, save } = await project();
  s.choose({ shape: 'upright' });
  expect(s.subtitlesNow).toBe('on');
  s.choose({ subtitles: 'on' });
  s.choose({ shape: 'wide' });
  expect(s.subtitlesNow).toBe('on');
  s.choose({ subtitles: 'off' });
  s.choose({ shape: 'upright' });
  expect(s.subtitlesNow).toBe('off');
  s.choose({ shape: 'wide' });
  s.choose({ subtitles: 'shorts' });
  s.choose({ shape: 'upright' });
  expect(s.subtitlesNow).toBe('on');
  await s.settle();
  expect(save).toHaveBeenLastCalledWith('a', expect.objectContaining({ subtitles: 'on' }));
});

it.each([
  ['off', true, '', 'off'],
  ['running', true, 'Locked', 'on'],
  ['running', false, 'Locked', 'shorts'],
  ['off', true, 'Locked', 'off'],
] as const)('shows the style without sending a default (%s %s %s)', async (mode, burn, captionLock, shown) => {
  const { s, save } = await project(true, mode, captionLock);
  s.styles = [{ ...s.styles![0], facts: { 'captions.mode': mode, 'captions.burn': burn } }];
  expect(s.subtitlesNow).toBe(shown);
  await s.settle();
  expect(save.mock.calls[0][1]).not.toHaveProperty('subtitles');
});

it('can opt in on an off style and switch to a locked style without sending that pick', async () => {
  const { s, save } = await project(true, 'off');
  s.choose({ subtitles: 'on' });
  expect(s.subtitlesNow).toBe('on');
  s.styles = [...s.styles!, { name: 'locked', description: '', captionLock: 'Locked', facts: { 'captions.mode': 'off' } }];
  s.choose({ style: 'locked' });
  await s.settle();
  expect(s.subtitlesNow).toBe('off');
  expect(save.mock.calls.at(-1)![1]).not.toHaveProperty('subtitles');
});

it('leaves subtitles alone on existing projects', async () => {
  const { s, save } = await project(false);
  expect(s.subtitlesNow).toBeNull();
  await s.settle();
  expect(save.mock.calls[0][1]).not.toHaveProperty('subtitles');
});
