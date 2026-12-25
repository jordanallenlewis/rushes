import { describe, expect, it } from 'vitest';
import * as ct from '../../src/lib/clipTime';
import examples from '../../../tests/data/clip-time.json';

interface Case { name: string; seconds: number; shown: number; clip: ct.ClipFit; marks: ct.Mark[]; t0: number; t1: number; from: number | null; years: [number, number] | null }

describe('the part of a clip that fits what is said', () => {
  it.each(examples as unknown as Case[])('gives what the build gives: $name', (c) => {
    const from = ct.fit(c.seconds, c.shown, c.clip, ct.heard(c.marks, c.t0, c.t1));
    if (c.from === null) return expect(from).toBeNull();
    expect(from).toBeCloseTo(c.from, 2);
    if (c.years) expect([from!, from! + Math.min(c.shown, c.seconds)].map((t) => ct.yearAt(c.clip.run!, t / c.seconds))).toEqual(c.years);
  });
});
