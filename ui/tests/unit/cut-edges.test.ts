import { describe, expect, it } from 'vitest';
import { dragEdge } from '../../src/lib/cutEdges';
import { changesFrom, isDecisionChange, withChanges } from '../../src/lib/changes';
import type { CutEntry, RemovedEntry, ReviewPack } from '../../src/lib/types';

// Two kept pieces with a cut sentence between them (take seconds), as the review pack lists them.
const cut = (id: string, src0: number, src1: number, out0: number, sentences: { sid: number; src0: number; src1: number }[]): CutEntry =>
  ({ id, rev: '00000000', n: 1, anchor: 'take', key: [], stale: false, rush: 'main', src0, src1, out0, out1: out0 + (src1 - src0), f0: 0, f1: 0, frames: 0, sids: sentences.map((s) => s.sid), text: '', sentences }) as CutEntry;
const removed: RemovedEntry = { id: 'removed:1111111', rev: '00000000', n: 1, anchor: 'take', key: [], stale: false, sid: 1, src0: 2.5, src1: 3.925, text: 'five six seven eight.', reasons: ['retake'] };
const first = cut('cut:aaaaaaa', 0.4, 2.025, 0, [{ sid: 0, src0: 0.5, src1: 1.925 }]);
const second = cut('cut:bbbbbbb', 4.4, 8.025, 1.625, [
  { sid: 2, src0: 4.5, src1: 5.925 },
  { sid: 3, src0: 6.5, src1: 7.925 },
]);
const pack = { cuts: [first, second], removed: [removed], trims: [], source_duration: 10 } as unknown as ReviewPack;

describe('a dragged cut edge', () => {
  it('brings back a removed sentence once the start passes its middle, in plain words', () => {
    const d = dragEdge(pack, second, 'in', 3.0)!;
    expect(d.edges).toEqual({ src0: 3 });
    expect(d.back.map((r) => r.sid)).toEqual([1]);
    expect(d.gone).toEqual([]);
    expect(d.clamped).toBeNull();
    expect(d.label).toBe('Piece 2 starts 1.40 s earlier: brings back “five six seven eight.”');
  });

  it('leaves out the sentences whose middle the end no longer reaches', () => {
    const d = dragEdge(pack, second, 'out', 6.0)!;
    expect(d.gone).toEqual([3]);
    expect(d.label).toBe('Piece 2 ends 2.03 s earlier: leaves out 1 sentence');
  });

  it('has no effect (null) when the drag passes the middle of no sentence', () => {
    expect(dragEdge(pack, second, 'in', 3.5)).toBeNull();
  });

  it('stops at the neighbouring piece and at the end of the source, and says so', () => {
    const d = dragEdge(pack, second, 'in', 0)!;
    expect(d.edges.src0).toBe(2.025);
    expect(d.clamped).toBe('stopped at the end of piece 1');
    expect(d.label).toContain('(stopped at the end of piece 1)');
    const e = dragEdge(pack, first, 'out', 99);
    expect(e?.edges.src1).toBe(4.4);
    expect(e?.clamped).toBe('stopped at the start of piece 2');
  });

  it('becomes a cut: decision change with edges in the feedback file, and reads back', () => {
    const d = dragEdge(pack, second, 'in', 3.0)!;
    const c = { id: second.id, rev: second.rev, fb: { edges: d.edges }, t: second.out0, stage: 'cut', label: d.label };
    expect(isDecisionChange(c)).toBe(true);
    const f = withChanges({ schema: 'rushes.feedback/1', decisions: [], notes: [] }, [c]);
    expect(f.decisions).toEqual([{ id: second.id, rev: second.rev, action: 'change', edges: { src0: 3 }, note: d.label }]);
    expect(f.notes).toEqual([]);
    expect(changesFrom(f)[0].fb).toEqual({ edges: { src0: 3 } });
  });
});
