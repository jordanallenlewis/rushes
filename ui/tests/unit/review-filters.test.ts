import { describe, expect, it } from 'vitest';
import events from '../../mock/fixtures/agent-events.json';
import { agentReduce, emptyAgent, type Decided } from '../../src/lib/agentModel';
import { filterDecisions, isUnsure, joinAgent, nextOpen, partsOfCuts, rowState, worthIds } from '../../src/lib/reviewFilters';
import { emptyFeedback, vote, type Decision } from '../../src/lib/reviewModel';
import { defaultSpan, flags, windowAt } from '../../src/lib/timelineFlags';
import type { EdlPiece } from '../../src/lib/types';

const dec = (id: string, kind: string, t0: number, t1 = t0, votable = true) => ({ id, rev: 'r', kind, t0, t1, label: id, text: id, stale: false, votable }) as unknown as Decision;
const said = (id: string, decision: string | null, confidence: number | null, video_t?: number) =>
  ({ id, decision, choice: id, why: 'because', rejected: [], confidence, t: 0, ...(video_t != null ? { video_t } : {}) }) as unknown as Decided;

const list = [
  dec('cut:a', 'cut', 0, 8),
  dec('caption:a', 'caption', 1, 3),
  dec('removed:a', 'removed', 8),
  dec('cut:b', 'cut', 8, 20),
  dec('move:a', 'move', 8.6, 12.4),
  dec('move:b', 'move', 21, 24),
  dec('trim:a', 'trim', 22, 22, false),
];

describe('joining the agent to the review decisions', () => {
  it('joins by the same id first', () => {
    const j = joinAgent(list, [said('d1', 'cut:b', 0.95)]);
    expect([...j.keys()]).toEqual(['cut:b']);
  });
  it('an id the pack does not have joins the nearest decision of the same family at that time', () => {
    const j = joinAgent(list, [said('d1', 'move:zzz', 0.86, 12.4), said('d2', 'move:yyy', 0.62, 21), said('d3', 'removed:7.1', 0.92, 7.5)]);
    expect(j.get('move:a')?.id).toBe('d1');
    expect(j.get('move:b')?.id).toBe('d2');
    expect(j.get('removed:a')?.id).toBe('d3');
  });
  it('does not join across families, far in time, or without a decision id', () => {
    const j = joinAgent(list, [said('d1', 'move:zzz', 0.5, 2), said('d2', null, 0.5, 9), said('d3', 'broll:x', 0.5, 9)]);
    expect(j.size).toBe(0);
  });
  it('uses each account once', () => {
    const j = joinAgent([dec('move:a', 'move', 8, 12), dec('move:b', 'move', 9, 13)], [said('d1', 'move:q', 0.5, 10), said('d2', 'move:r', 0.5, 10)]);
    expect(new Set([...j.values()].map((a) => a.id)).size).toBe(2);
  });
});

describe('filters', () => {
  const joined = joinAgent(list, [said('d1', 'move:a', 0.86), said('d2', 'move:b', 0.62)]);
  it('unsure is under 70%', () => {
    expect(isUnsure(joined.get('move:b'))).toBe(true);
    expect(isUnsure(joined.get('move:a'))).toBe(false);
    expect(isUnsure(undefined)).toBe(false);
    expect(filterDecisions(list, 'unsure', joined).map((d) => d.id)).toEqual(['move:b']);
  });
  it('worth a look maps the agent picks to their rows', () => {
    const worth = worthIds(joined);
    expect(worth.has('move:b')).toBe(true);
    expect(filterDecisions(list, 'worth', joined, worth).every((d) => worth.has(d.id))).toBe(true);
  });
  it('kinds', () => {
    expect(filterDecisions(list, 'cuts').map((d) => d.id)).toEqual(['cut:a', 'removed:a', 'cut:b', 'trim:a']);
    expect(filterDecisions(list, 'captions').map((d) => d.id)).toEqual(['caption:a']);
    expect(filterDecisions(list, 'graphics').map((d) => d.id)).toEqual(['move:a', 'move:b']);
    expect(filterDecisions(list, 'all')).toBe(list);
  });
});

describe('the next open row', () => {
  it('is the next one after the row that still has no answer and can have one', () => {
    let fb = vote(emptyFeedback(), list[0], 'approve');
    expect(rowState(fb, list[0])).toBe('kept');
    expect(nextOpen(list, fb, 'cut:a')?.id).toBe('caption:a');
    fb = vote(fb, list[1], 'reject');
    expect(rowState(fb, list[1])).toBe('rejected');
    expect(nextOpen(list, fb, 'cut:a')?.id).toBe('removed:a');
  });
  it('skips rows that cannot be voted on, and wraps to an earlier open row at the end', () => {
    const fb = vote(emptyFeedback(), list[5], 'approve');
    expect(nextOpen(list, fb, 'move:b')?.id).toBe('cut:a'); // trim:a is not votable
  });
  it('is nothing when everything has an answer', () => {
    let fb = emptyFeedback();
    for (const d of list) if (d.votable) fb = vote(fb, d, 'approve');
    expect(nextOpen(list, fb, 'cut:a')).toBeNull();
  });
});

describe('timeline flags and the detail window', () => {
  const piece = (src0: number, src1: number, out0: number, rush = 'main') => ({ src0, src1, out0, out1: out0 + (src1 - src0), f0: 0, f1: 0, rush }) as EdlPiece;
  it('flags a pause that runs long', () => {
    const f = flags([], [[0, 0.4, 'a'], [0.5, 0.9, 'b'], [2.4, 2.8, 'c']]);
    expect(f.pauses).toEqual([{ t0: 0.9, t1: 2.4 }]);
  });
  it('flags a join that drops little from the same recording, not a long drop or another recording', () => {
    const f = flags([piece(0, 5, 0), piece(5.6, 9, 5), piece(20, 24, 8.4), piece(24.5, 26, 12.4, 'b-cam')], null);
    expect(f.jumps).toEqual([5]);
  });
  it('the detail shows all of a short video, else about half of it, 10 to 60 s', () => {
    expect(defaultSpan(8)).toBe(8);
    expect(defaultSpan(30)).toBe(15);
    expect(defaultSpan(14)).toBe(10);
    expect(defaultSpan(600)).toBe(60);
  });
  it('the window keeps the playhead at the same fraction as in the whole video', () => {
    for (const t of [0, 7, 15, 29, 30]) {
      const w = windowAt(t, 30, 15);
      expect((t - w.t0) / 15).toBeCloseTo(t / 30, 6);
      expect(w.t0).toBeGreaterThanOrEqual(0);
      expect(w.t1).toBeLessThanOrEqual(30 + 1e-9);
    }
    expect(windowAt(12, 30, 30)).toEqual({ t0: 0, t1: 30 });
  });
});

it('ranks only choices that actually have review rows and keeps the newest confidence', () => {
  const account = said('recent', 'move:b', 0.62, 21);
  const joined = joinAgent(list, [account, said('older', 'move:b', 0.98), ...[1, 2, 3].map(n => said('extra' + n, 'music:' + n, 0.1))]);
  expect(joined.get('move:b')).toBe(account);
  expect([...worthIds(joined)]).toEqual(['move:b']);
  expect(filterDecisions(list, 'unsure', joined)).toEqual([list[5]]);
  expect(worthIds(joinAgent(list, [said('unmatched', 'move:x', 0.62, 45)])).size).toBe(0);
});

it('counts the recorded zoom decisions only when Review includes those moves', () => {
  const { decisions } = events.render.reduce((agent, e, seq) =>
    agentReduce(agent, { ...e, ...{ seq, t: seq, stage: 'render' } }), emptyAgent());
  const moves = [dec('move:5d1e7c3a90', 'move', 8.6, 12.4), dec('move:7a2f10c3d4', 'move', 21, 24)];
  for (const rows of [moves, [list[0]]]) {
    const joined = joinAgent(rows, decisions);
    expect(filterDecisions(rows, 'worth', joined, worthIds(joined))).toEqual(rows === moves ? moves : []);
    expect(filterDecisions(rows, 'unsure', joined)).toEqual(rows === moves ? [moves[1]] : []);
  }
});

it('links only unambiguous source intervals to the corresponding part after a move', () => {
  const cuts = ['main', 'b.mov', 'main', 'unknown'].map((rush, i) => ({
    id: 'cut:' + i, rush, src0: 2, src1: 4, cold_open: i === 2,
  })) as Parameters<typeof partsOfCuts>[0];
  const parts = ['B', 'A', 'C'].map(id => ({ id })) as Parameters<typeof partsOfCuts>[1];
  const beats = new Map(parts.map(p => [p.id, { at: { file: p.id === 'A' ? 'a.mov' : 'b.mov', t0: 1, t1: 4 } }])) as Parameters<typeof partsOfCuts>[2];
  expect([...partsOfCuts(cuts, parts, beats, 'a.mov')]).toEqual([['cut:0', parts[1]]]);
});

it('uses the approved words to identify split parts and never guesses across a join', () => {
  const cuts = [[1], [1], [2, 3], [1, 2]].map((sids, i) =>
    ({ id: 'cut:' + i, src0: 2, src1: 3, rush: 'main', sids })) as Parameters<typeof partsOfCuts>[0];
  const parts = ['A', 'B'].map(id => ({ id })) as Parameters<typeof partsOfCuts>[1];
  const beats = new Map([['A', { at: { file: 'a.mov', t0: 0, t1: 4 } }]]) as Parameters<typeof partsOfCuts>[2];
  const approved = [{ id: 'A', sids: [2, 3] }, { id: 'B', sids: [1] }];
  expect([...partsOfCuts(cuts, parts, beats, 'a.mov', approved)].map(([k, p]) => [k, p.id]))
    .toEqual([['cut:0', 'B'], ['cut:1', 'B'], ['cut:2', 'A']]);
});
