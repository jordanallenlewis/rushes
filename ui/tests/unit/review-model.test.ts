import { describe, expect, it } from 'vitest';
import * as fc from 'fast-check';
import pack from '../../mock/fixtures/root/sample-take/_rushes/talking-head/work/draft/review.json';
import { addNote, currentIndex, decisions, emptyFeedback, fromFeedback, nextToSign, outdated, removeNote, signoffView, tally, toFeedback, vote, openRejects } from '../../src/lib/reviewModel';
import type { ReviewPack, SignoffGroup } from '../../src/lib/types';

const P = pack as unknown as ReviewPack;

describe('decision list', () => {
  const list = decisions(P);

  it('shows only the words on a plugin card, keeping a subtitle when present', () => {
    const text = (template: string, params: Record<string, unknown>) => {
      const graphics: ReviewPack['graphics'] = [{
        id: 'card', template, kind: template.split('/')[0], params, rev: 'v1', n: 1, anchor: 'out', key: 'a', stale: false,
        out0: 0, out1: 1, f0: 0, f1: 30, src: null,
      }];
      return decisions({ ...P, graphics }).find(d => d.id === 'card')!.text;
    };
    expect(text('phrase-card/clean', { title: 'Long silences', onsets: '0.0,0.34', accent: '', entrance: 'words' })).toBe('Long silences');
    expect(text('title-card/clean', { title: 'Find your rhythm', subtitle: '' })).toBe('Find your rhythm');
    expect(text('title-card/clean', { title: 'Find your rhythm', subtitle: 'Part two' })).toBe('Find your rhythm · Part two');
    expect(text('phrase-card/night', { title: 'Look up', onsets: '0,0.6', entrance: 'words' })).toBe('Look up');
    expect(text('title-card/waves', { title: 'The tide', subtitle: 'Part two' })).toBe('The tide · Part two');
    expect(text('orbit/clean', {})).toBe('3D orbit');
    expect(text('three-layers/clean', { order: '312', spacing: 0.45 })).toBe('Front to back · 3, 1, 2');
  });

  it('holds every entry of the pack once, sorted by output time', () => {
    const n = P.cuts.length + P.removed.length + P.chapters.length + P.captions.length + P.graphics.length + P.overlays.length;
    expect(list).toHaveLength(n);
    expect(new Set(list.map((d) => d.id)).size).toBe(n);
    for (let i = 1; i < list.length; i++) expect(list[i].t0).toBeGreaterThanOrEqual(list[i - 1].t0);
  });

  it('lists pieces and removed parts without words, with their place in the recording and their reason', () => {
    const [a, b] = P.cuts;
    const bare = { ...a, sids: [], text: undefined, sentences: undefined, reason: 'Chosen for its movement: 84 of 100' };
    const gone = { ...P.removed[0], id: 'removed:00000000ff', sid: undefined, text: '', reasons: ['edits.json'], src0: 1, src1: 2 };
    const got = decisions({ ...P, cuts: [bare, { ...b, sids: [], text: undefined }], removed: [gone] } as unknown as ReviewPack);
    const by = (id: string) => got.find((d) => d.id === id)!;
    expect(by(a.id)).toMatchObject({ text: 'Chosen for its movement: 84 of 100', votable: true, shot: { t0: a.src0, t1: a.src1 }, t0: a.out0 });
    expect(by(b.id).text).toBe('A piece without words');
    expect(by(gone.id)).toMatchObject({ text: 'A part without words · you cut it', votable: true, shot: { t0: 1, t1: 2 } });
    expect(list.every((d) => !d.shot)).toBe(true); // a piece with words needs no picture
  });

  it('places a removed sentence where it was cut out', () => {
    const r = P.removed[0];
    const d = list.find((x) => x.id === r.id)!;
    const after = [...P.cuts].sort((a, b) => a.out0 - b.out0).find((c) => c.src0 >= r.src1 - 1e-6);
    expect(d.t0).toBe(after ? after.out0 : P.runtime);
    expect(d.t1).toBe(d.t0);
  });

  it('a reject for a decision that is gone is not offered again', () => {
    const [d] = list;
    const fb = { ...fromFeedback(null), votes: { [d.id]: { action: 'reject' as const, rev: d.rev }, gone: { action: 'reject' as const, rev: 'x' } } };
    expect(openRejects(fb, list)).toBe(1);
    expect(openRejects(fb, list.slice(1))).toBe(0);
  });

  it('of two removed lines at one cut, the one that was clicked is the current one', () => {
    const r = list.find((d) => d.kind === 'removed')!;
    const two = [r, { ...r, id: 'other' }];
    const at = r.t0 + 0.001;
    expect(two[currentIndex(two, at, undefined, r.id)].id).toBe(r.id);
    expect(two[currentIndex(two, at, undefined, 'other')].id).toBe('other');
    expect(currentIndex(two, at + 10, undefined, r.id)).toBe(-1);
  });

  it('the playhead picks the innermost decision that contains it', () => {
    const cap = list.find((d) => d.kind === 'caption')!;
    const mid = (cap.t0 + cap.t1) / 2;
    expect(list[currentIndex(list, mid)].kind).toBe('caption');
    expect(list[currentIndex(list, mid, new Set(['cut']))].kind).toBe('cut');
    expect(currentIndex(list, P.runtime + 10)).toBe(-1);
  });

  it('property: for any time inside the runtime, the current decision contains it', () => {
    fc.assert(
      fc.property(fc.double({ min: 0, max: P.runtime - 0.001, noNaN: true }), (t) => {
        const i = currentIndex(list, t);
        if (i < 0) return true;
        const d = list[i];
        return d.t0 <= t + 1e-6 && t < Math.max(d.t1, d.t0 + 0.25);
      }),
    );
  });
});

describe('feedback', () => {
  const list = decisions(P);
  const [a, b] = list;

  it('votes toggle, notes sort, and the file shape is rushes.feedback/1', () => {
    let s = emptyFeedback();
    s = vote(s, a, 'approve');
    s = vote(s, b, 'reject');
    s = vote(s, b, 'reject'); // toggled off
    s = addNote(s, 12.3456, '  tighten this  ');
    s = addNote(s, 2, 'lower third too long');
    s = addNote(s, 5, '   ');
    expect(s.dirty).toBe(true);
    const fb = toFeedback(s);
    expect(fb.schema).toBe('rushes.feedback/1');
    expect(fb.decisions).toEqual([{ id: a.id, rev: a.rev, action: 'approve' }]);
    expect(fb.notes).toEqual([
      { t: 2, text: 'lower third too long' },
      { t: 12.346, text: 'tighten this' },
    ]);
    expect(toFeedback(removeNote(s, 0)).notes).toHaveLength(1);
    expect(tally(s, list)).toEqual({ approved: 1, rejected: 0, open: list.length - 1 });
  });

  it('round-trips and flags a vote on an older rev', () => {
    const s = fromFeedback({ decisions: [{ id: a.id, rev: 'deadbeef', action: 'reject' }], notes: [] });
    expect(s.votes[a.id].action).toBe('reject');
    expect(outdated(s, a)).toBe(true);
    expect(outdated(vote(emptyFeedback(), a, 'approve'), a)).toBe(false);
  });
});

describe('sign-off', () => {
  const g = (group: 'cut' | 'look' | 'package', state: SignoffGroup['state'], can_sign: boolean): SignoffGroup => ({
    group, state, can_sign, stages: [], missing: [], changed: [], drafts_changed: [], at: null, note: '', sample: '',
  });
  it('maps R5 states and finds the next group', () => {
    expect(signoffView(g('cut', 'unsigned', true))).toBe('missing');
    expect(signoffView(g('cut', 'stale', true))).toBe('stale');
    expect(nextToSign([g('cut', 'signed', true), g('look', 'stale', true), g('package', 'unsigned', false)])?.group).toBe('look');
    expect(nextToSign([g('cut', 'signed', true), g('look', 'unsigned', false)])).toBeNull();
  });
});

describe('trims and camera moves (W1, MV1)', () => {
  const p = {
    ...(pack as unknown as ReviewPack),
    trims: [
      { id: 'trim:0123456789', rev: 'aaaaaaaa', n: 1, stale: false, reason: 'filler', text: 'um', action: 'cut', why: null, src0: 1.0, src1: 1.3 },
      { id: 'trim:9876543210', rev: 'bbbbbbbb', n: 2, stale: false, reason: 'repeat', text: 'the the', action: 'keep', why: 'tight', src0: 99, src1: 99.4 },
      { id: 'trim:bad', rev: 'cccccccc', n: 3, stale: false, src0: 'x' },
    ],
    moves: [{ id: 'move:5c1e0a9b2d', rev: 'dddddddd', n: 1, stale: false, kind: 'punch-in', out0: 12.4, out1: 13.4, scale0: 1, scale1: 1.12, reason: 'covers the jump cut' }],
  } as unknown as ReviewPack;
  const list = decisions(p);
  it('places a trim at its output time, read-only, and a move as a votable decision', () => {
    const tr = list.filter((d) => d.kind === 'trim');
    expect(tr.map((d) => d.id)).toEqual(['trim:0123456789', 'trim:9876543210']);
    expect(tr[0].t0).toBeCloseTo(0.7, 5); // the first piece starts at src 0.3, out 0
    expect(tr[0].text).toBe('Cut “um”');
    expect(tr[1].text).toBe('Kept repeated “the the”: too close to the next word to cut cleanly');
    expect(tr.every((d) => !d.votable)).toBe(true);
    const mv = list.find((d) => d.kind === 'move')!;
    expect(mv).toMatchObject({ t0: 12.4, t1: 13.4, label: 'Camera zoom', votable: true });
    expect(mv.text).toBe('Zoom 100% to 112%');
    expect(mv.reason).toBe('covers the jump cut');
  });
  it('a move vote is valid feedback; trims never count as open', () => {
    const fb = vote(emptyFeedback(), list.find((d) => d.kind === 'move')!, 'reject');
    expect(toFeedback(fb).decisions).toEqual([{ id: 'move:5c1e0a9b2d', rev: 'dddddddd', action: 'reject' }]);
    expect(tally(emptyFeedback(), list).open).toBe(list.filter((d) => d.kind !== 'trim').length);
  });
});
