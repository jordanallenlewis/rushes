import { describe, expect, it } from 'vitest';
import { editToSource, sourceLayout, sourceToEdit } from '../../src/lib/sourceTime';
import type { EdlPiece, Gap } from '../../src/lib/types';

const piece = (src0: number, src1: number, out0: number, rush = 'main'): EdlPiece => ({ src0, src1, out0, out1: out0 + (src1 - src0), f0: 0, f1: 0, rush });
const gap = (src0: number, src1: number, says: string, stays?: Gap['stays']): Gap => ({ rush: 'main', src0, src1, out0: 0, says, of: [], ...(stays ? { stays } : {}) });

describe('sourceLayout (#459)', () => {
  // the take: 0-1 s silence, kept 1-3, a retake 3-5, kept 5-7, a pause 7-8, kept 8-9, an aside 9-10 to the end
  const pieces = [piece(1, 3, 0), piece(5, 7, 2), piece(8, 9, 4)];
  const L = sourceLayout(pieces, [
    gap(0, 1, 'Cut: nobody speaks here'), gap(3, 5, 'Cut: says it again later', { text: 'Let me say that', src0: 5, src1: 6, out0: 2 }),
    gap(7, 8, 'Cut: nobody speaks here'), gap(9, 10, 'Cut: talks about the recording, not to the viewer'),
  ], 10)!;

  it('lays the take out in source time: the kept pieces and every gap between them, with its reason', () => {
    expect(L.duration).toBe(10);
    expect(L.blocks.map((b) => [b.kind, b.src0, b.src1, b.says])).toEqual([
      ['gone', 0, 1, 'Cut: nobody speaks here'],
      ['kept', 1, 3, null],
      ['gone', 3, 5, 'Cut: says it again later'],
      ['kept', 5, 7, null],
      ['gone', 7, 8, 'Cut: nobody speaks here'],
      ['kept', 8, 9, null],
      ['gone', 9, 10, 'Cut: talks about the recording, not to the viewer'],
    ]);
    expect(L.blocks[2].label).toBe('Cut: says it again later, 2.0 s. What stays: “Let me say that”');
    expect(L.blocks[4].label).toBe('Cut: nobody speaks here, 1.0 s');
  });
  it('closes every gap at the join in edit time: a removed span has no length there', () => {
    const gone = L.blocks.filter((b) => b.kind === 'gone');
    expect(gone.map((b) => [b.out0, b.out1])).toEqual([[0, 0], [2, 2], [4, 4], [5, 5]]);
    expect(L.runtime).toBe(5);
  });
  it('takes the reason of the gap it lies in, also when the cut moved a little, and shows no word of its own without one', () => {
    const T = sourceLayout([piece(0, 2, 0), piece(2.4, 4, 2), piece(5, 6, 3.6)], [gap(2.05, 2.38, 'Cut: filler word')], 6)!;
    expect(T.blocks[1]).toMatchObject({ kind: 'gone', says: 'Cut: filler word', src0: 2, src1: 2.4 });
    expect(T.blocks[3]).toMatchObject({ says: null, label: 'Not in the video, 1.0 s' });
  });
  it('maps a time both ways; a time in a removed span lands on its join', () => {
    expect(sourceToEdit(L, 6)).toBeCloseTo(3);
    expect(sourceToEdit(L, 4)).toBe(2);
    expect(editToSource(L, 3)).toBeCloseTo(6);
    expect(editToSource(L, 0)).toBe(1);
  });
  it('gives no layout for a take of several recordings or no pieces (the toggle is not offered)', () => {
    expect(sourceLayout([piece(0, 1, 0, 'a'), piece(0, 1, 1, 'b')], [], 2)).toBeNull();
    expect(sourceLayout([], [], 2)).toBeNull();
  });
});
