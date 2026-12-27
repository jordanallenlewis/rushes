import { sourcesOf } from '../../src/lib/storyboard';
import { shortText } from '../../src/lib/outputs';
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

it('finds the source of every picture a part shows, once', () => {
  const file = (source?: object) => ({ key: 'k', kind: 'video', duration: 9, voice: false, light: [], ...(source ? { found: true, source } : {}) });
  const jane = { maker: 'Jane', terms: 'CC BY 4.0', url: 'https://example.org/by', page: 'https://example.org/a', credit: true };
  const files = { 'a.mkv': file(jane), 'b.mkv': file({ ...jane, page: 'https://example.org/b' }), 'mine.mp4': file() } as never;
  const beat = (seen: unknown) => ({ seen }) as never;
  expect(sourcesOf(beat(undefined), files)).toEqual([]);
  expect(sourcesOf(beat({ kind: 'clip', file: 'mine.mp4' }), files)).toEqual([]);
  expect(sourcesOf(beat({ kind: 'clip', file: 'a.mkv', more: [{ kind: 'clip', file: 'b.mkv' }, { kind: 'clip', file: 'a.mkv' }] }), files).map((s) => s.page)).toEqual(['https://example.org/a', 'https://example.org/b']);
});
it('names the text that goes with a Short', () => expect(shortText('out/short_2.mp4')).toBe('out/short_2.txt'));
