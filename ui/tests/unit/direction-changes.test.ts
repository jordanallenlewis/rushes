import { describe, expect, it } from 'vitest';
import { changesFrom, fromDirection, PROPOSED, withChanges } from '../../src/lib/changes';
import { fromFeedback } from '../../src/lib/reviewModel';
import type { DirectionAnswer } from '../../src/lib/types';

// What `rushes feedback parse` answers for typed directions (#453), and how they become proposed changes.
const answer: DirectionAnswer = {
  understood: true,
  via: 'rules',
  message: '',
  changes: [
    { decision: { id: 'broll:abcdef0123', rev: '22222222', action: 'change', hold: 5.5 }, say: 'Keep the map insert on screen 2 s longer (5.5 s)', stage: 'broll', t: 2.6 },
    { decision: { id: 'graphic:lower-third:0123456789', rev: '11111111', action: 'reject' }, say: 'Remove the lower third at 0:00.5', stage: 'graphics', t: 0.5 },
    { profile: { 'camoverlay.corner': 'top-left' }, say: 'Move the camera to the top left corner', stage: 'moves', t: null },
  ],
};

describe('typed directions as proposed changes', () => {
  const changes = fromDirection(answer);

  it('keeps the plain words, the stage and the fields of each', () => {
    expect(changes.map((c) => c.label)).toEqual(answer.changes.map((c) => c.say));
    expect(changes[0]).toMatchObject({ id: 'broll:abcdef0123', rev: '22222222', fb: { hold: 5.5 }, stage: 'broll', t: 2.6 });
    expect(changes[1]).toMatchObject({ id: 'graphic:lower-third:0123456789', action: 'reject', stage: 'graphics' });
    expect(changes[2]).toMatchObject({ id: 'profile:camoverlay.corner', profile: { 'camoverlay.corner': 'top-left' }, stage: 'moves' });
  });

  it('writes them as decisions and profile values apply understands, and reads them back', () => {
    const f = withChanges({ schema: 'rushes.feedback/1', decisions: [], notes: [] }, changes);
    expect(f.decisions).toEqual([
      { id: 'broll:abcdef0123', rev: '22222222', action: 'change', hold: 5.5, note: 'Keep the map insert on screen 2 s longer (5.5 s)' },
      { id: 'graphic:lower-third:0123456789', rev: '11111111', action: 'reject', note: `${PROPOSED}Remove the lower third at 0:00.5` },
    ]);
    expect(f.profile).toEqual({ 'camoverlay.corner': 'top-left' });
    expect(f.notes).toEqual([]);
    const back = changesFrom(f);
    expect(back.find((c) => c.action === 'reject')?.label).toBe('Remove the lower third at 0:00.5');
    // a proposed reject is a pending change, not a vote the reviewer cast
    expect(fromFeedback(f).votes['graphic:lower-third:0123456789']).toBeUndefined();
  });
});

it('leaves only pending changes on reload and describes settings in words', () => {
  const saved = withChanges({}, fromDirection(answer));
  const profile = { 'captions.position': 0.2, 'captions.bold': false, 'other.some_key': true };
  const already = saved.decisions!.map((d) => d.id);
  const pending = changesFrom({ ...saved, profile, already });
  expect(pending.map((c) => c.label)).toEqual(['Caption place at the top', 'Bold letters no', 'Other some key on']);
  expect(withChanges({}, pending).profile).toEqual(profile);
  expect(changesFrom({ ...saved, profile, already: [...already, ...pending.map((c) => c.id)] })).toEqual([]);
});

it('uses the setting words for a proposal before its first save', () => {
  const change = { profile: { 'captions.position': 0.2 }, say: 'Set captions.position to 0.2', stage: 'captions', t: null };
  expect(fromDirection({ ...answer, via: 'model', changes: [change] })[0].label).toBe('Caption place at the top');
});
