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
