import { describe, expect, it } from 'vitest';
import { editToSource, sourceLayout, sourceToEdit } from '../../src/lib/sourceTime';
import type { EdlPiece, RemovedEntry, TrimEntry } from '../../src/lib/types';

const piece = (src0: number, src1: number, out0: number, rush = 'main'): EdlPiece => ({ src0, src1, out0, out1: out0 + (src1 - src0), f0: 0, f1: 0, rush });
const removed = (src0: number, src1: number, reasons: string[], text = 'x'): RemovedEntry =>
  ({ id: `removed:${src0}`, rev: 'r', n: 1, anchor: 'take', key: [], sid: 1, src0, src1, text, reasons, stale: false }) as unknown as RemovedEntry;
const trim = (cut0: number, cut1: number, reason = 'filler', action = 'cut'): TrimEntry =>
  ({ id: `trim:${cut0}`, rev: 'r', n: 1, anchor: 'take', key: [], reason, text: 'um', action, src0: cut0, src1: cut1, cut0, cut1, stale: false }) as unknown as TrimEntry;

describe('sourceLayout (#459)', () => {
  // the take: 0-1 s silence, kept 1-3, a retake 3-5, kept 5-7, a pause 7-8, kept 8-9, an aside 9-10 to the end
  const pieces = [piece(1, 3, 0), piece(5, 7, 2), piece(8, 9, 4)];
  const L = sourceLayout(pieces, [removed(3.2, 4.8, ['retake'], 'Let me say that again'), removed(9.1, 9.9, ['editor'])], [], 10)!;

  it('lays the take out in source time: the kept pieces and every gap between them, with its reason', () => {
    expect(L.duration).toBe(10);
    expect(L.blocks.map((b) => [b.kind, b.src0, b.src1, b.reason])).toEqual([
      ['gone', 0, 1, 'pause'],
      ['kept', 1, 3, null],
      ['gone', 3, 5, 'retake'],
      ['kept', 5, 7, null],
      ['gone', 7, 8, 'pause'],
      ['kept', 8, 9, null],
      ['gone', 9, 10, 'editor'],
    ]);
    expect(L.blocks[2].label).toBe('Cut: you said it again later, 2.0 s: “Let me say that again”');
    expect(L.blocks[4].label).toBe('Cut: shortens a pause, 1.0 s');
  });
  it('closes every gap at the join in edit time: a removed span has no length there', () => {
    const gone = L.blocks.filter((b) => b.kind === 'gone');
    expect(gone.map((b) => [b.out0, b.out1])).toEqual([[0, 0], [2, 2], [4, 4], [5, 5]]);
    expect(L.runtime).toBe(5);
  });
  it('names a word-level trim in a gap (filler), and keeps the strongest reason first', () => {
    const T = sourceLayout([piece(0, 2, 0), piece(2.4, 4, 2)], [], [trim(2.05, 2.35), trim(3, 3.2, 'filler', 'kept')], 4)!;
    expect(T.blocks[1]).toMatchObject({ kind: 'gone', reason: 'filler', src0: 2, src1: 2.4 });
    const both = sourceLayout([piece(0, 1, 0), piece(3, 4, 1)], [removed(1.5, 2, ['filler']), removed(2, 2.8, ['retake'])], [], 4)!;
    expect(both.blocks[1].reason).toBe('retake');
  });
  it('maps a time both ways; a time in a removed span lands on its join', () => {
    expect(sourceToEdit(L, 6)).toBeCloseTo(3);
    expect(sourceToEdit(L, 4)).toBe(2);
    expect(editToSource(L, 3)).toBeCloseTo(6);
    expect(editToSource(L, 0)).toBe(1);
  });
  it('gives no layout for a take of several recordings or no pieces (the toggle is not offered)', () => {
    expect(sourceLayout([piece(0, 1, 0, 'a'), piece(0, 1, 1, 'b')], [], [], 2)).toBeNull();
    expect(sourceLayout([], [], [], 2)).toBeNull();
  });
});

it('shows the words that stayed at a restart, and never uses a new or old internal code as the label', () => {
  const pieces = [piece(0, 1, 0), piece(2, 3, 1)];
  const kept = { text: 'we can', src0: 2.1, out0: 1.1 };
  const tr = { ...trim(1.1, 1.9, 'false_start'), text: 'we can', kept };
  expect(sourceLayout(pieces, [], [tr], 3)!.blocks[1]).toMatchObject({ why: 'Cut: starts the sentence again', kept });
  expect(sourceLayout(pieces, [removed(1, 2, ['new_code'])], [], 3)!.blocks[1].why).toBe('Cut: no reason was recorded');
});
