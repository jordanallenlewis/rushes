import { describe, expect, it } from 'vitest';
import { factsOf, holdOf, leftOut, listed, seenOf, type Brought, type FoundItem, type FoundList } from '../../src/lib/footage';

const item = { seconds: 29, width: 1280, height: 720, bytes: 38_000_000 } as FoundItem;
const film: Brought = { id: 'a', file: 'f.mkv', kind: 'clip', seconds: 10, stretches: [], source: { title: 'Ice', credit: '' } };

describe('found footage', () => {
  it('says what is known of a result', () => {
    expect(factsOf(item)).toMatch(/^0:29, 1280 x 720, \d+ MB$/);
    expect(factsOf({ ...item, seconds: null, bytes: null })).toBe('1280 x 720');
    expect(listed(['A', 'B', 'C'])).toBe('A, B and C');
    expect(listed(['A'])).toBe('A');
  });
  it('says why others are not shown', () => {
    expect(leftOut({ left_out: { 'its terms forbid paid use': 2, 'its terms are not known': 1 } } as unknown as FoundList)).toBe('3 more are not shown: its terms forbid paid use; its terms are not known.');
    expect(leftOut({ left_out: {} } as FoundList)).toBe('');
  });
  it('shows a clip as long as it runs, and a photo for the whole part', () => {
    expect(holdOf(5, 2, 10)).toBe(5);
    expect(holdOf(5, 8, 10)).toBe(2);
    expect(seenOf(film, 8, 5)).toEqual({ kind: 'clip', file: 'f.mkv', from: 8, hold: 2, shows: 'Ice' });
    expect(seenOf({ ...film, kind: 'still', seconds: null }, 8, 5)).toMatchObject({ kind: 'still', from: 0, hold: 5 });
  });
});
