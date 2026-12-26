import { beforeEach, describe, expect, it } from 'vitest';
import { announce, keepAnnounced, readAnnounced, type Announced } from '../../src/lib/boardReady';

const done = (started: number) => ({ state: 'done' as const, started });

describe('"Ready for you"', () => {
  beforeEach(() => localStorage.clear());
  it('is said once per finished making', () => {
    const kept = announce([], 'take', 'p', done(1))!;
    expect(kept).toHaveLength(1);
    expect(announce(kept, 'take', 'p', done(1))).toBeNull();
    const next = announce(kept, 'take', 'p', done(2))!;
    expect(next).toHaveLength(1);
    expect(announce(next, 'take', 'p', done(2))).toBeNull();
  });
  it('tells takes and profiles apart, whatever they are called', () => {
    const kept = announce([], 'a', 'b/c', done(1))!;
    expect(announce(kept, 'a/b', 'c', done(1))).toHaveLength(2);
    expect(announce(kept, 'a', 'c', done(1))).toHaveLength(2);
  });
  it('is not said for one that runs, was stopped or failed, or when there is none', () => {
    for (const state of ['running', 'stopped', 'failed'] as const) expect(announce([], 'a', 'b', { state, started: 1 })).toBeNull();
    expect(announce([], 'a', 'b', null)).toBeNull();
  });
  it('keeps the list short and drops the oldest', () => {
    let kept: Announced = [];
    for (let i = 0; i < 130; i++) kept = announce(kept, `t${i}`, 'p', done(1))!;
    expect(kept).toHaveLength(100);
    expect(announce(kept, 't129', 'p', done(1))).toBeNull();
  });
  it('is remembered by the browser; something damaged there is no reason to fail', () => {
    keepAnnounced(announce([], 'a', 'b', done(1))!);
    expect(announce(readAnnounced(), 'a', 'b', done(1))).toBeNull();
    localStorage.setItem('rushes.storyboard.ready', '{"x":1}');
    expect(Array.isArray(readAnnounced())).toBe(true);
  });
});
