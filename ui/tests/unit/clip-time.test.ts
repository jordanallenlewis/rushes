import { describe, expect, it } from 'vitest';
import * as ct from '../../src/lib/clipTime';
import examples from '../../../tests/data/clip-time.json';
import inserts from '../../../tests/data/clip-inserts.json';

interface Case { name: string; seconds: number; shown: number; clip: ct.ClipFit; marks: ct.Mark[]; t0: number; t1: number; from: number | null; years: [number, number] | null }

describe('the part of a clip that fits what is said', () => {
  it.each(examples as unknown as Case[])('gives what the build gives: $name', (c) => {
    const from = ct.fit(c.seconds, c.shown, c.clip, ct.heard(c.marks, c.t0, c.t1));
    if (c.from === null) return expect(from).toBeNull();
    expect(from).toBeCloseTo(c.from, 2);
    if (c.years) expect([from!, from! + Math.min(c.shown, c.seconds)].map((t) => ct.yearAt(c.clip.run!, t / c.seconds))).toEqual(c.years);
  });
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
