import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AGAIN_MS, AutoSave, REST_MS, SLOW_MS, type SaveEnd } from '../../src/lib/autosave.svelte';

/** A page with one number to store, and a server that answers when it is told to. */
function page() {
  const at = { now: 0, stored: 0, sent: [] as number[], answers: [] as ((end: SaveEnd) => void)[] };
  const saver = new AutoSave(() => at.now !== at.stored, (last) => {
    const what = at.now;
    at.sent.push(last ? -what : what);
    return new Promise((done) => at.answers.push((end) => { if (end === 'ok') at.stored = what; done(end); }));
  });
  const change = () => { at.now++; saver.touch(); };
  const answer = async (end: SaveEnd) => { at.answers.shift()!(end); await vi.advanceTimersByTimeAsync(0); };
  return { at, saver, change, answer };
}
beforeEach(() => void vi.useFakeTimers());
afterEach(() => void vi.useRealTimers());

describe('saving by itself', () => {
  it('sends once, a moment after the last of several changes, and then says saved', async () => {
    const { at, saver, change, answer } = page();
    change(); await vi.advanceTimersByTimeAsync(REST_MS - 50); change();
    await vi.advanceTimersByTimeAsync(REST_MS - 50);
    expect(at.sent).toEqual([]);
    expect(saver.state).toBe('waiting'); // not "saved": that would not be true
    await vi.advanceTimersByTimeAsync(50);
    expect(at.sent).toEqual([2]);
    await answer('ok');
    expect(saver.state).toBe('saved');
  });
  it('says that it is saving only when it takes a second, and never says saved over a newer change', async () => {
    const { at, saver, change, answer } = page();
    change(); await vi.advanceTimersByTimeAsync(SLOW_MS);
    expect(saver.state).toBe('saving');
    change(); await answer('ok');
    expect(saver.state).not.toBe('saved');
    await vi.advanceTimersByTimeAsync(REST_MS);
    expect(at.sent).toEqual([1, 2]);
    await answer('ok');
    expect(saver.state).toBe('saved');
  });
  it('tries again after 2, 5 and 10 seconds, says so all the time, and sends the newest', async () => {
    const { at, saver, change, answer } = page();
    change(); await vi.advanceTimersByTimeAsync(REST_MS); await answer('failed');
    for (const [i, ms] of [...AGAIN_MS, AGAIN_MS.at(-1)!].entries()) {
      expect(saver.state).toBe('failed');
      change(); // a change in between does not hurry it, and is not lost
      await vi.advanceTimersByTimeAsync(ms - 1);
      expect(at.sent).toHaveLength(i + 1);
      await vi.advanceTimersByTimeAsync(1);
      expect(at.sent).toHaveLength(i + 2);
      await answer(i === 3 ? 'ok' : 'failed');
    }
    expect(at.stored).toBe(at.now);
    expect(saver.state).toBe('saved');
  });
  it('goes on at once when the connection is back', async () => {
    const { at, saver, change, answer } = page();
    change(); await vi.advanceTimersByTimeAsync(REST_MS); await answer('failed');
    saver.again(); await vi.advanceTimersByTimeAsync(0);
    expect(at.sent).toHaveLength(2);
  });
  it('asks a person instead of trying again when somebody else changed the same', async () => {
    const { at, saver, change, answer } = page();
    change(); await vi.advanceTimersByTimeAsync(REST_MS); await answer('theirs');
    change(); await vi.advanceTimersByTimeAsync(60_000);
    expect([saver.state, at.sent.length]).toEqual(['theirs', 1]);
    saver.resolved(); await vi.advanceTimersByTimeAsync(REST_MS);
    expect(at.sent).toHaveLength(2);
  });
  it('does not repeat what the server refused, but tries the next change', async () => {
    const { at, saver, change, answer } = page();
    change(); await vi.advanceTimersByTimeAsync(REST_MS); await answer('refused');
    await vi.advanceTimersByTimeAsync(60_000);
    expect([saver.state, at.sent.length]).toEqual(['refused', 1]);
    change(); await vi.advanceTimersByTimeAsync(REST_MS); await answer('ok');
    expect(saver.state).toBe('saved');
  });
  it('sends what waits when the page closes, and only then says that it may be lost', async () => {
    const { at, saver, change, answer } = page();
    change();
    expect(saver.leave()).toBe(false);
    expect(at.sent).toEqual([-1]);
    const b = page();
    b.change(); await vi.advanceTimersByTimeAsync(REST_MS); await b.answer('failed');
    expect(b.saver.leave()).toBe(true);
    await answer('ok');
  });
  it('flush stores everything, also what changes while it is on its way', async () => {
    const { at, saver, change, answer } = page();
    change();
    const all = saver.flush();
    change(); await answer('ok'); await answer('ok');
    expect(await all).toBe(true);
    expect(at.stored).toBe(2);
  });
  it('says nothing more to save when a change was taken back', async () => {
    const { at, saver, change } = page();
    change(); at.now = at.stored; saver.touch();
    await vi.advanceTimersByTimeAsync(5000);
    expect(at.sent).toEqual([]);
  });
});
