import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';
import { dragEdge, alignedCuts, proposedEdges } from '../../src/lib/cutEdges';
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
    const d = dragEdge(pack, second, 'in', 3.0);
    expect(d.edges).toEqual({ src0: 3 });
    expect(d.back.map((r) => r.sid)).toEqual([1]);
    expect(d.gone).toEqual([]);
    expect(d.clamped).toBeNull();
    expect(d.label).toBe('Piece 2 starts 1.40 s earlier: brings back “five six seven eight.” (said again later; listen for a repeat)');
  });

  it('leaves out the sentences whose middle the end no longer reaches', () => {
    const d = dragEdge(pack, second, 'out', 6.0);
    expect(d.gone).toEqual([3]);
    expect(d.label).toBe('Piece 2 ends 2.03 s earlier: leaves out 1 sentence');
  });

  it('is refused when the drag passes the middle of no sentence and enters no wait', () => {
    expect(dragEdge(pack, second, 'in', 4.3).refuse).toBe('nothing');
    expect(dragEdge(pack, second, 'out', 7.9).refuse).toBe('nothing');
  });

  it('brings a wait back up to the removed sentence it reaches, in plain words', () => {
    const d = dragEdge(pack, second, 'in', 3.5);
    expect(d.longer).toEqual([[3.925, 4.4]]);
    expect(d.label).toBe('Piece 2 starts 0.90 s earlier: brings in 0.5 s');
  });

  it('measures an in-drag after an out-drag against the dragged end, never past it', () => {
    const out = dragEdge(pack, second, 'out', 6.0);
    const d = dragEdge(pack, second, 'in', 7.5, out.edges);
    expect(d.edges.src0!).toBeLessThan(d.edges.src1!);
    expect(d.edges).toEqual({ src0: 5.96, src1: 6 });
  });

  it('stops at the neighbouring piece and at the end of the source, and says so', () => {
    const d = dragEdge(pack, second, 'in', 0);
    expect(d.edges.src0).toBe(2.025);
    expect(d.clamped).toBe('stopped at the end of piece 1');
    expect(d.label).toContain('(stopped at the end of piece 1)');
    const e = dragEdge(pack, first, 'out', 99);
    expect(e?.edges.src1).toBe(4.4);
    expect(e?.clamped).toBe('stopped at the start of piece 2');
  });

  it('becomes a cut: decision change with edges in the feedback file, and reads back', () => {
    const d = dragEdge(pack, second, 'in', 3.0);
    const c = { id: second.id, rev: second.rev, fb: { edges: d.edges }, t: second.out0, stage: 'cut', label: d.label };
    expect(isDecisionChange(c)).toBe(true);
    const f = withChanges({ schema: 'rushes.feedback/1', decisions: [], notes: [] }, [c]);
    expect(f.decisions).toEqual([{ id: second.id, rev: second.rev, action: 'change', edges: { src0: 3 }, note: d.label }]);
    expect(f.notes).toEqual([]);
    expect(changesFrom(f)[0].fb).toEqual({ edges: { src0: 3 } });
  });
});

// The same cases as tests/test_cut_edges_cases.py (feedback.edge_effect): one rule, one set of cases (#602).
interface Case {
  name: string;
  pack: string;
  piece: number;
  edge: 'in' | 'out';
  t: number;
  expect: { refuse: null | 'nothing' | 'every'; back: number[]; gone: number[]; trims: string[]; drop_trims: string[]; longer?: [number, number][]; shorter?: [number, number][]; clamped: boolean };
}
const shared = JSON.parse(readFileSync(join(process.cwd(), '../tests/fixtures/cut_edges.json'), 'utf8')) as { packs: Record<string, ReviewPack>; cases: Case[] };

describe('the shared cut-edge cases', () => {
  it.each(shared.cases.map((c) => [c.name, c] as const))('%s', (_name, c) => {
    const p = shared.packs[c.pack];
    const d = dragEdge(p, p.cuts[c.piece], c.edge, c.t);
    expect(d.refuse).toBe(c.expect.refuse);
    expect(d.clamped !== null).toBe(c.expect.clamped);
    if (!c.expect.refuse) {
      expect({ back: d.back.map((r) => r.sid), gone: d.gone, trims: d.trims, drop_trims: d.dropTrims }).toEqual({
        back: c.expect.back,
        gone: c.expect.gone,
        trims: c.expect.trims,
        drop_trims: c.expect.drop_trims,
      });
      expect([d.longer, d.shorter]).toEqual([c.expect.longer ?? [], c.expect.shorter ?? []]);
    }
  });
});

it('blocks cut drags until the pack matches the refreshed timeline', () => {
  const pieces = [first, second];
  expect(alignedCuts(pack, pieces)).toEqual(pieces);
  expect(alignedCuts(null, pieces)).toBeNull();
  expect(alignedCuts(pack, [second])).toBeNull();
  expect(alignedCuts(pack, [first, { ...second, src0: 5 }])).toBeNull();
  expect(alignedCuts(pack, [first, { ...second, sids: [3] }])).toBeNull();
  const inherited = { ...pack, edl_sids: { [second.id]: [1, 2, 3] } };
  expect(alignedCuts(inherited, [first, { ...second, sids: [1, 2, 3] }])).toEqual(pieces);
  expect(alignedCuts(inherited, pieces)).toBeNull();
});

it('shows a dragged edge where it was dragged for as long as it is proposed', () => {
  const change = { id: second.id, fb: { edges: { src0: 3.0, src1: 9.0 } } };
  expect(proposedEdges([first, second], [change])).toEqual([
    { i: 1, edge: 'in', from: 1.625, to: expect.closeTo(0.225, 6) },
    { i: 1, edge: 'out', from: 5.25, to: expect.closeTo(6.225, 6) },
  ]);
  expect(proposedEdges([first, second], [])).toEqual([]); // applied, dropped or undone
  expect(proposedEdges(null, [change])).toEqual([]);
});
