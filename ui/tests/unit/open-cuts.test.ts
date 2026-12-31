import * as fc from 'fast-check';
import { describe, expect, it } from 'vitest';
import { bars, between, edgeAt, movesOf, openings, sourceTop, toEdit, toView, type Move } from '../../src/lib/openCuts';
import type { EdlPiece, Peaks } from '../../src/lib/types';

const piece = (src0: number, src1: number, out0: number): EdlPiece => ({ src0, src1, out0, out1: out0 + src1 - src0, f0: 0, f1: 0, rush: 'main' });
const pieces = [piece(1, 3, 0), piece(8, 10, 2), piece(20, 24, 4)]; // 8 s of video
const D = 8;
const at = (moves: Move[], i: number, edge: 'in' | 'out') => edgeAt(openings(moves, pieces), pieces, i, edge);

describe('the timeline opens where a dragged cut edge brings something back', () => {
  it('earlier moments stay, later ones move over by what comes back', () => {
    const list = openings([{ i: 2, edge: 'in', by: 3 }], pieces);
    expect(toView(list, 3.9, D)).toBeCloseTo(3.9); // the words of the piece before are where they were
    expect(toView(list, 4, D)).toBeCloseTo(7);
    expect(toView(list, 8, D)).toBeCloseTo(11);
    expect(toEdit(list, 5.5)).toBe(4); // inside the opening the video has no moment yet: its cut
    expect(edgeAt(list, pieces, 1, 'out')).toBeCloseTo(4); // the neighbour keeps its end
    expect(edgeAt(list, pieces, 2, 'in')).toBeCloseTo(4); // the piece now begins right after it
    expect(edgeAt(list, pieces, 2, 'out')).toBeCloseTo(11);
  });
  it('an end dragged out opens after its own piece', () => {
    expect(at([{ i: 1, edge: 'out', by: 1.5 }], 1, 'out')).toBeCloseTo(5.5);
    expect(at([{ i: 1, edge: 'out', by: 1.5 }], 2, 'in')).toBeCloseTo(5.5);
    expect(at([{ i: 1, edge: 'out', by: 1.5 }], 1, 'in')).toBeCloseTo(2);
  });
  it('a shorter piece opens nothing: its edge moves into the piece', () => {
    const list = openings([{ i: 2, edge: 'in', by: -1 }, { i: 0, edge: 'out', by: -0.5 }], pieces);
    expect(list.every((o) => o.len === 0)).toBe(true);
    expect(edgeAt(list, pieces, 2, 'in')).toBeCloseTo(5);
    expect(edgeAt(list, pieces, 0, 'out')).toBeCloseTo(1.5);
    expect(toView(list, 7, D)).toBe(7);
  });
  it('two at one cut stand side by side, the earlier piece first', () => {
    const both: Move[] = [{ i: 2, edge: 'in', by: 2 }, { i: 1, edge: 'out', by: 1 }];
    expect(openings(both, pieces).map((o) => [o.i, o.before])).toEqual([[1, 0], [2, 1]]);
    expect(at(both, 1, 'out')).toBeCloseTo(5);
    expect(at(both, 2, 'in')).toBeCloseTo(5);
  });
  it('view time and edit time agree, in order, for any drags', () => {
    const move = fc.record({ i: fc.integer({ min: 0, max: 2 }), edge: fc.constantFrom<'in' | 'out'>('in', 'out'), by: fc.double({ min: -1, max: 5, noNaN: true }) });
    fc.assert(fc.property(fc.uniqueArray(move, { selector: (m) => `${m.i}${m.edge}` }), fc.double({ min: 0, max: D, noNaN: true }), fc.double({ min: 0, max: D, noNaN: true }), (moves, a, b) => {
      const list = openings(moves, pieces);
      expect(toEdit(list, toView(list, a, D))).toBeCloseTo(a, 4);
      if (a <= b) expect(toView(list, a, D)).toBeLessThanOrEqual(toView(list, b, D) + 1e-9);
    }));
  });
  it('proposed edges become moves, and one set of moves settles into another', () => {
    const now = movesOf([{ i: 2, edge: 'in', from: 4, to: 1 }, { i: 0, edge: 'out', from: 2, to: 1.5 }]);
    expect(now).toEqual([{ i: 2, edge: 'in', by: 3 }, { i: 0, edge: 'out', by: -0.5 }]);
    expect(between(now, [now[1]], 0.5)).toEqual([{ i: 0, edge: 'out', by: -0.5 }, { i: 2, edge: 'in', by: 1.5 }]); // dropped: it closes
  });
});

describe('the waveform of what comes back', () => {
  const peaks = (list: [number, number][], duration: number): Peaks => ({ schema: 'rushes.peaks/1', source: 'x', duration, rate: 8000, peaks: list });
  it('draws only the bars of its own stretch of the recording', () => {
    const list = Array.from({ length: 10 }, (_, i): [number, number] => [-i / 10, i / 10]);
    const d = bars(list, 10, 4, 6, 4, 2, 1);
    expect(d.match(/M[\d.]+ [\d.]+/g)).toEqual(['M250.0 31.6', 'M750.0 27.0']); // 0.4 and 0.5
  });
  it('is as loud as its neighbours when the mix is louder than the recording', () => {
    const edit = peaks(Array.from({ length: 80 }, () => [-0.8, 0.8]), 8);
    const src = peaks(Array.from({ length: 300 }, () => [-0.2, 0.2]), 30);
    expect(sourceTop(edit, src, pieces, 0.8)).toBeCloseTo(0.2);
  });
});
