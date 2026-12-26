import { beforeEach, describe, expect, it } from 'vitest';
import { announce, keepAnnounced, readAnnounced } from '../../src/lib/boardReady';
import { writePref } from '../../src/lib/prefs';

const done = (started: number) => ({ state: 'done' as const, started });

describe('"Ready for you"', () => {
  beforeEach(() => writePref('rushes.storyboard.ready', ''));
  it('is said once per finished making', () => {
    const kept = announce([], done(1.25))!;
    expect(announce(kept, done(1.25))).toBeNull();
    const next = announce(kept, done(2))!;
    expect(next).toEqual([1.25, 2]);
    expect(announce(next, done(2))).toBeNull();
  });
  it('is not said for one that runs, was stopped or failed, or when there is none', () => {
    for (const state of ['running', 'stopped', 'failed'] as const) expect(announce([], { state, started: 1 })).toBeNull();
    expect(announce([], null)).toBeNull();
  });
  it('keeps the list short enough for a cookie and drops the oldest', () => {
    let kept: number[] = [];
    for (let i = 0; i < 130; i++) kept = announce(kept, done(1798260344.29 + i))!;
    expect(kept).toHaveLength(40);
    expect(announce(kept, done(1798260344.29 + 129))).toBeNull();
    expect(encodeURIComponent(JSON.stringify(kept)).length).toBeLessThan(3000);
  });
  it('is remembered by the browser; something damaged there is no reason to fail', () => {
    keepAnnounced(announce([], done(1))!);
    expect(announce(readAnnounced(), done(1))).toBeNull();
    for (const bad of ['{"x":1}', 'no json', '["a",1]']) {
      writePref('rushes.storyboard.ready', bad);
      expect(readAnnounced().every((x) => typeof x === 'number')).toBe(true);
    }
  });
});
