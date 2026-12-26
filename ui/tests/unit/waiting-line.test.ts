// The messages in line, shared by every tab of a project (lib/waitingLine.ts).
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { STALE_MS, taken, WaitingLine, type Turn } from '../../src/lib/waitingLine';

const PREFIX = 'rushes.waiting.t/p/';
const turn = (line: WaitingLine, text: string): Turn => ({ key: line.key(), text, point: null, mode: 'change' });
const kept = (key: string) => JSON.parse(localStorage.getItem(PREFIX + key) ?? 'null') as Turn | null;
const texts = (line: WaitingLine) => line.read().map((t) => t.text);

beforeEach(() => { vi.useFakeTimers(); localStorage.clear(); });
afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); });

describe('the line', () => {
  it('two tabs that write at the same moment lose nothing, and both keep the order', () => {
    const a = new WaitingLine('t', 'p'), b = new WaitingLine('t', 'p');
    a.read(); b.read(); // both know of an empty line
    const one = turn(a, 'one'), two = turn(b, 'two');
    a.write([one]);
    b.write([two]);
    expect(texts(new WaitingLine('t', 'p'))).toEqual(['one', 'two']);
    expect(a.merge([one])).toMatchObject({ turns: [{ text: 'one' }, { text: 'two' }], gone: [] });
  });

  it('what another tab sent or cancelled goes, what this tab just wrote stays', () => {
    const a = new WaitingLine('t', 'p'), b = new WaitingLine('t', 'p');
    const one = turn(a, 'one');
    a.write([one]);
    b.read();
    b.drop(one.key);
    const fresh = turn(a, 'fresh');
    const { turns, gone } = a.merge([one, fresh]);
    expect(gone.map((t) => t.text)).toEqual(['one']);
    expect(turns.map((t) => t.text)).toEqual(['fresh']);
    a.write([{ ...one, why: 'late' }, fresh]); // a late change of a message that is gone does not bring it back
    expect(kept(one.key)).toBeNull();
  });

  it('stays with its own project and profile, and reads nothing it does not know', () => {
    const a = new WaitingLine('t', 'p');
    a.write([turn(a, 'one')]);
    localStorage.setItem(PREFIX + 'zz', '{"text":1}');
    localStorage.setItem(PREFIX + 'zy', 'not json');
    expect(texts(a)).toEqual(['one']);
    expect(texts(new WaitingLine('t', 'pp'))).toEqual([]);
    expect(texts(new WaitingLine('tt', 'p'))).toEqual([]);
  });
});

describe('who sends it', () => {
  it('a message another page is sending is left alone, until that page has been silent for long', async () => {
    const a = new WaitingLine('t', 'p');
    const one = turn(a, 'one');
    a.write([one]);
    const theirs = { ...kept(one.key)!, by: 'another', at: Date.now() };
    localStorage.setItem(PREFIX + one.key, JSON.stringify(theirs));
    let got = a.claim(one);
    await vi.runAllTimersAsync();
    expect(await got).toBe(false);
    expect(taken(theirs)).toBe(true);
    vi.setSystemTime(Date.now() + STALE_MS + 1);
    expect(taken(theirs)).toBe(false);
    got = a.claim(one);
    await vi.runAllTimersAsync();
    expect(await got).toBe(true);
  });

  it('of two that try at the same moment, only the one whose name stays sends it', async () => {
    const a = new WaitingLine('t', 'p');
    const one = turn(a, 'one');
    a.write([one]);
    const got = a.claim(one);
    localStorage.setItem(PREFIX + one.key, JSON.stringify({ ...kept(one.key), by: 'another', at: Date.now() })); // written a moment later
    await vi.advanceTimersByTimeAsync(200);
    expect(await got).toBe(false);
  });

  it('a page that closes takes its name off, and one that stays renews it', async () => {
    const a = new WaitingLine('t', 'p');
    const off = a.follow(() => {});
    const one = turn(a, 'one');
    a.write([one]);
    const got = a.claim(one);
    await vi.advanceTimersByTimeAsync(200);
    expect(await got).toBe(true);
    a.write([{ ...one, sent: 3 }]); // a change of the message keeps the name on it
    expect(taken(kept(one.key)!)).toBe(true);
    await vi.advanceTimersByTimeAsync(STALE_MS * 2);
    expect(taken(kept(one.key)!)).toBe(true);
    window.dispatchEvent(new Event('pagehide'));
    expect(kept(one.key)).toEqual({ text: 'one', point: null, mode: 'change', sent: 3 });
    off();
  });

  it('without storage the page sends by itself', async () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new Error('closed'); });
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('closed'); });
    const a = new WaitingLine('t', 'p');
    const one = turn(a, 'one');
    a.write([one]);
    expect(await a.claim(one)).toBe(true);
    expect(a.merge([one])).toMatchObject({ gone: [] });
  });
});
