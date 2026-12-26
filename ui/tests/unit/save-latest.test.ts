import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { SaveLatest, type SaveState } from '../../src/lib/saveLatest';

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());
const held = () => { const calls: { v: string; ok: () => void; no: () => void }[] = []; return { calls, send: (v: string) => new Promise<void>((ok, no) => calls.push({ v, ok, no: () => no(new Error('x')) })) }; };
const flush = () => vi.advanceTimersByTimeAsync(0);

it('sends one request at a time, and the last choice wins', async () => {
  const { calls, send } = held();
  const told: [string, SaveState][] = [];
  const s = new SaveLatest(send);
  for (const v of ['a', 'b', 'c']) s.save(v, (x) => told.push([v, x]));
  expect(calls.map((c) => c.v)).toEqual(['a']);
  calls[0].ok(); await flush();
  expect(calls.map((c) => c.v)).toEqual(['a', 'c']); // b is past
  expect(told.filter((t) => t[1] === 'saved')).toEqual([]);
  calls[1].ok(); await flush();
  expect(told.filter((t) => t[1] === 'saved')).toEqual([['c', 'saved']]);
  s.save('d', () => undefined);
  expect(calls).toHaveLength(3);
});
it('tries again by itself after 2, 5 and 10 seconds, and at once with a new choice', async () => {
  const { calls, send } = held();
  const told: SaveState[] = [];
  const s = new SaveLatest(send);
  s.save('a', (x) => told.push(x));
  for (const [i, ms] of [2000, 5000, 10_000, 10_000].entries()) {
    calls[i].no(); await flush();
    expect(told.at(-1)).toBe('again');
    await vi.advanceTimersByTimeAsync(ms - 1);
    expect(calls).toHaveLength(i + 1);
    await vi.advanceTimersByTimeAsync(1);
    expect(calls).toHaveLength(i + 2);
  }
  calls[4].no(); await flush();
  s.save('b', (x) => told.push(x)); await flush();
  expect(calls[5].v).toBe('b');
  calls[5].ok(); await flush();
  expect(told.at(-1)).toBe('saved');
});
it('forgets what was not saved when something else was chosen', async () => {
  const { calls, send } = held();
  const s = new SaveLatest(send);
  s.save('a', () => undefined);
  calls[0].no(); await flush();
  s.drop();
  await vi.advanceTimersByTimeAsync(60_000);
  expect(calls).toHaveLength(1);
});
it('a request that was given up and arrives late does not stay: the last choice is sent again', async () => {
  const { calls, send } = held();
  const s = new SaveLatest(send);
  s.save('best', () => undefined);
  await vi.advanceTimersByTimeAsync(16_000); // no answer: given up
  s.save('local', () => undefined); await flush();
  expect(calls.map((c) => c.v)).toEqual(['best', 'local']);
  calls[1].ok(); await flush();
  calls[0].ok(); await flush(); // now the old one has arrived
  expect(calls.map((c) => c.v)).toEqual(['best', 'local', 'local']);
  calls[2].ok(); await flush();
  expect(calls).toHaveLength(3);
});
