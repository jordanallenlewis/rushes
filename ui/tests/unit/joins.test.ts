import { describe, expect, it } from 'vitest';
import { applies, changesFrom, withChanges, type Change } from '../../src/lib/changes';
import { joinText, longest, looks } from '../../src/lib/joins';
import { joinAgent } from '../../src/lib/reviewFilters';
import { decisions } from '../../src/lib/reviewModel';
import type { Decided } from '../../src/lib/agentModel';
import type { ReviewPack, TransitionEntry } from '../../src/lib/types';

const base = { rev: '01234567', n: 1, anchor: 'take', key: ['x'], stale: false, src: 1 };
const t = (over: Partial<TransitionEntry>): TransitionEntry => ({ ...base, id: 'transition:0123456789', join: 'cut', style: 'dissolve', duration_s: 0.4, out: 3, reason: '', ref: 'cover:0123456789', ...over }) as TransitionEntry;
const pack = (transitions: TransitionEntry[]): ReviewPack => ({
  id_scheme: 'x', out_fps: 30, runtime: 9, source_duration: 9, counts: {}, cuts: [], removed: [], chapters: [], captions: [], graphics: [], overlays: [], warnings: [], links: { draft: null, review: null }, transitions,
  moves: [{ ...base, id: 'cover:0123456789', kind: 'dissolve', out0: 2.8, out1: 3.2, scale0: 1, scale1: 1, reason: 'soft' }],
}) as unknown as ReviewPack;

describe('transitions', () => {
  it('are said in words', () => {
    expect(joinText(t({}))).toBe('Dissolve, 0.4 s, between two pieces');
    expect(joinText(t({ join: 'broll_in', insert: 'city-map', style: 'whip', duration_s: 0.2 }))).toBe('Whip, 0.2 s, into city map');
    expect(joinText(t({ join: 'bumper', style: 'none', duration_s: 0 }))).toBe('Straight cut, at the intro and outro');
  });

  it('offer only what the render draws there', () => {
    expect(looks(t({}))).toEqual(['none', 'dissolve']);
    expect(looks(t({ join: 'broll_out', style: 'material' }))).toEqual(['material', 'none', 'dissolve', 'dip', 'whip', 'zoom', 'slide']);
    expect([longest('cut'), longest('layout_in')]).toEqual([1, 2]);
  });

  it('are listed once: the blend, not also the cover it is; a straight cut stays on its piece', () => {
    const list = decisions(pack([t({}), t({ id: 'transition:9999999999', style: 'none', ref: '' })]));
    expect(list.map((d) => [d.kind, d.votable])).toEqual([['transition', true]]);
    const why = { id: 1, decision: 'cover:0123456789', choice: 'x' } as unknown as Decided;
    expect(joinAgent(list, [why]).get('transition:0123456789')).toBe(why);
  });

  it.each(['broll_in', 'broll_out', 'layout_in', 'layout_out', 'bumper'] as const)('keeps a straight %s editable after redraw', (join) => {
    const straight = t({ join, style: 'none', duration_s: 0, ref: '' });
    const row = decisions(pack([straight])).find((d) => d.id === straight.id);
    expect(row).toMatchObject({ kind: 'transition', votable: true, rev: straight.rev, t0: straight.out });
    expect(row?.text).toBe(joinText(straight));
  });

  it('go into the feedback file as one decision and come back from it', () => {
    const c: Change = { id: 'transition:0123456789', rev: '01234567', fb: { style: 'dissolve', duration_s: 0.3 }, label: 'transition: x' };
    expect(applies(c)).toBe(true);
    const f = withChanges({ schema: 'rushes.feedback/1', decisions: [], notes: [] }, [c]);
    expect(f.decisions).toEqual([{ id: c.id, rev: c.rev, action: 'change', style: 'dissolve', duration_s: 0.3, note: c.label }]);
    expect(changesFrom(f)[0].fb).toEqual(c.fb);
  });
});
