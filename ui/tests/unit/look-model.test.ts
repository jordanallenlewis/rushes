import { describe, expect, it } from 'vitest';
import { answersOf, inOrder, sureWord } from '../../src/lib/lookModel';
import type { LookRow } from '../../src/lib/types';

const row = (id: string, more: Partial<LookRow> = {}): LookRow => ({ id, part: '', title: id, says: '', sure: 0.95, ask: false, at: [], seen: '', guess: 'a', pick: 'a', choices: [], ...more });

describe('the look of a video', () => {
  it('asks first, then shows what it read', () => {
    const got = inOrder([row('x'), row('y', { ask: true }), row('z')]);
    expect(got.asks.map((r) => r.id)).toEqual(['y']);
    expect(got.rest.map((r) => r.id)).toEqual(['x', 'z']);
  });
  it('sends only what differs from what was read; a question answered with the guess is an answer', () => {
    expect(answersOf({ x: 'b' }, row('x'), 'a')).toEqual({});
    expect(answersOf({}, row('y', { ask: true, pick: null }), 'a')).toEqual({ y: 'a' });
  });
  it('says how sure it is in words', () => {
    expect([sureWord(row('x')), sureWord(row('x', { sure: 0.8 })), sureWord(row('x', { sure: 0.4, ask: true }))]).toEqual(['Very sure', 'Quite sure', 'Not sure']);
  });
});
