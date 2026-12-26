import { describe, expect, it } from 'vitest';
import * as ct from '../../src/lib/clipTime';
import examples from '../../../tests/data/clip-time.json';
import * as sb from '../../src/lib/storyboard';
import type { Change, Entries } from '../../src/lib/editLog';
import edited from '../../../tests/data/storyboard-edits.json';
import refit from '../../../tests/data/clip-refit.json';
import inserts from '../../../tests/data/clip-inserts.json';

interface Case { name: string; seconds: number; shown: number; clip: ct.ClipFit; marks: ct.Mark[]; t0: number; t1: number; from: number | null; years: [number, number] | null }

describe('the part of a clip that fits what is said', () => {
  it.each([24, 25, 30])('ends on the spoken year even near the start at %i fps', (fps) => {
    const clip: ct.ClipFit = { run: [[0, 1880], [1, 2023]] };
    for (let year = 1909; year <= 2023; year++) {
      const start = ct.fit(20, 4, clip, [[year, year]])!;
      const last = Math.round((start + 4) * fps) - 1;
      expect(1880 + Math.floor(last * 144 / (20 * fps))).toBe(year);
    }
  });
  it.each(examples as unknown as Case[])('gives what the build gives: $name', (c) => {
    const from = ct.fit(c.seconds, c.shown, c.clip, ct.heard(c.marks, c.t0, c.t1));
    if (c.from === null) return expect(from).toBeNull();
    expect(from).toBeCloseTo(c.from, 2);
    if (c.years) expect([from!, from! + Math.min(c.shown, c.seconds)].map((t) => ct.yearAt(c.clip.run!, t / c.seconds))).toEqual(c.years);
  });
});

describe('a part or a picture beside it that changed', () => {
  it.each(refit.cases as unknown as { name: string; seen: sb.Seen | null; next?: sb.Seen; was: Entries; now: Entries; changes: Change[]; shows: number[]; times?: ct.Mark[] }[])('fits again as the build does: $name', (c) => {
    const doc = structuredClone(edited.board) as unknown as sb.BoardDoc, words = structuredClone(edited.words) as unknown as sb.Words;
    words[refit.part].times = c.times ?? (refit.times as ct.Mark[]);
    if (c.seen) doc.beats[0].seen = { ...c.seen, otherwise: { kind: 'speaker' } };
    if (c.next) doc.beats[1].seen = { ...c.next, otherwise: { kind: 'speaker' } }; // the part after it
    expect(sb.follow(doc, words, refit.pictures as sb.PictureFile[], c.was, c.now)).toEqual(c.changes);
    const entries: Entries = { ...c.now, ...Object.fromEntries(c.changes.map((x) => [x.entry, 'to' in x ? x.to : undefined])) };
    const add = (from: sb.BoardDoc) => sb.fitted(sb.pictured(from, entries), words, entries), got = add(doc), { seen } = got.beats[0];
    expect([seen!, ...(seen!.more ?? [])].map((s) => s.from)).toEqual(c.shows);
    expect(add(got)).toEqual(got);
    // the page gets a storyboard to which the server already added what it knows
    expect(sb.follow(sb.pictured(doc, c.was), words, refit.pictures as sb.PictureFile[], c.was, c.now)).toEqual(c.changes);
  });
});

it('only a start somebody chose counts as chosen by hand', () => {
  const words = structuredClone(edited.words) as unknown as sb.Words, files = refit.pictures as sb.PictureFile[], id = refit.part;
  words[id].times = refit.times as ct.Mark[];
  const board = structuredClone(edited.board) as unknown as sb.BoardDoc;
  const map: sb.Seen = { kind: 'clip', file: 'map.mp4', from: 7.5, hold: 1.5, start: { word: 'harbour', t: 4 } };
  board.beats[0].seen = { ...map, otherwise: { kind: 'speaker' } };
  const own = (seen: sb.Seen) => {
    const now: Entries = { ...sb.lay(id, [seen]), [`beats/${id}/end`]: { t1: 5.1 }, [`beats/${id}/fit`]: { fit: { 'map.mp4': { seconds: 9, fit: files[0].fit } } } };
    const doc = sb.fitted(sb.pictured(board, now), words, now), p = sb.resolve(doc, words, now).parts.find((x) => x.id === id)!;
    return [sb.chosenByHand(doc.beats[0], p, words[id], files, now), doc.beats[0].seen!.from];
  };
  expect(own({ ...map, placed: 'words' })).toEqual([false, 7.85]);
  expect(own({ ...map, from: 3, placed: 'hand' })).toEqual([true, 3]);
  expect(own({ ...map, from: 7.85, placed: 'hand' })).toEqual([true, 7.85]);
  expect(sb.resolve(board, words, { 'beats/gone/fit': {}, 'beats/gone/end': { t1: 1 } }).lost).toEqual(['beats/gone/end']);
});

it('a clip that nothing chose follows the words it is moved to', () => {
  const words = structuredClone(edited.words) as unknown as sb.Words, files = refit.pictures as sb.PictureFile[], id = refit.part;
  words[id].times = [[4.4, 4.3, 5.5, 9999, 9999]];
  const at = (k: number) => ({ word: words[id].words[k][0], t: words[id].words[k][1] });
  const map: sb.Seen = { kind: 'clip', file: 'map.mp4', from: 0, hold: 0.8, start: at(0) };
  const go = (from: number) => {
    const doc = sb.pictured(edited.board as unknown as sb.BoardDoc, sb.lay(id, [{ ...map, from }])), p = sb.resolve(doc, words, {}).parts.find((x) => x.id === id)!;
    return sb.inTime(doc.beats[0], p, words[id], files, [{ ...map, from, start: at(5) }], 0, 0)[0].from;
  };
  expect(go(0)).toBeCloseTo(8.2, 1);
  expect(go(3)).toBe(3);
});

interface Pick { name: string; inserts: Record<string, { file: string; phrases: string[] }>; file: string; word: string; insert: string; is: string | null }
/** What the server sends about a file: every insert that shows it, by name. */
const row = (c: Pick) => {
  const hits = Object.entries(c.inserts).sort(([a], [b]) => (a < b ? -1 : 1)).filter(([, v]) => new RegExp(`^${v.file.replace('.', '\\.').replace('*', '.*')}$`, 'i').test(c.file));
  const fits = hits.map(([insert, v]) => ({ insert, phrases: v.phrases.map((p) => p.toLowerCase().split(' ')), fit: { at_s: Object.keys(c.inserts).indexOf(insert) } }));
  return { fit: fits[0]?.fit, ...(fits.length > 1 ? { fits } : {}) };
};
describe('which insert of the style holds for a picture', () => {
  it.each(inserts as unknown as Pick[])('gives what the build gives: $name', (c) => {
    expect(ct.fitOf(row(c), c.word, c.insert).at_s).toBe(c.is === null ? undefined : Object.keys(c.inserts).indexOf(c.is));
  });
});
