import { describe, expect, it } from 'vitest';
import * as fc from 'fast-check';
import { mergeFeedback } from '../../src/lib/feedbackMerge';
import type { Feedback } from '../../src/lib/types';

const file = (d: Record<string, 'approve' | 'reject'> = {}, notes: [number, string][] = [], profile?: Record<string, unknown>): Feedback => ({
  schema: 'rushes.feedback/1', decisions: Object.entries(d).map(([id, action]) => ({ id, action })), notes: notes.map(([t, text]) => ({ t, text })), ...(profile ? { profile } : {}),
});
const votes = (f: Feedback) => Object.fromEntries((f.decisions ?? []).map((d) => [d.id, d.action]));

describe('two versions of the choices, joined', () => {
  it('keeps what each side added, changed and took away', () => {
    const base = file({ a: 'reject', b: 'reject', c: 'approve' }, [[1, 'one'], [2, 'two']], { size: 1, place: 1 });
    const mine = file({ a: 'approve', c: 'approve', x: 'reject' }, [[1, 'one'], [2, 'two'], [3, 'mine']], { size: 2, place: 1 });
    const theirs = file({ a: 'reject', b: 'reject', y: 'approve' }, [[2, 'two'], [0, 'theirs']], { size: 1, place: 3 });
    const got = mergeFeedback(base, mine, theirs);
    expect(got.clash).toBe(false);
    expect(votes(got.file)).toEqual({ a: 'approve', x: 'reject', y: 'approve' });
    expect(got.file.notes!.map((n) => n.text)).toEqual(['theirs', 'two', 'mine']);
    expect(got.file.profile).toEqual({ size: 2, place: 3 });
  });

  it('is a clash only when both changed the same choice in different ways', () => {
    const base = file({ a: 'approve' });
    expect(mergeFeedback(base, file({ a: 'reject' }), file({ a: 'reject' })).clash).toBe(false);
    const got = mergeFeedback(base, file({ a: 'reject' }), file({}));
    expect(got.clash).toBe(true);
    expect(votes(got.file)).toEqual({ a: 'reject' });
  });

  it('answers to different questions are no clash, two answers to one are', () => {
    const said = (text?: string): Feedback => ({ ...file(), ...(text ? { text } : {}) });
    const got = mergeFeedback(said('hello'), said('hello\n[studio] [answer a] yes'), said('[studio] [answer b] no\nhello'));
    expect(got).toMatchObject({ clash: false, file: { text: '[studio] [answer b] no\nhello\n[studio] [answer a] yes' } });
    expect(mergeFeedback(said(), said('[studio] [answer a] yes'), said('[studio] [answer a] no')).clash).toBe(true);
    expect(mergeFeedback(said('hello'), said(), said('hello')).file.text).toBeUndefined();
  });

  it('without a change on one side it is the other side, whatever they hold', () => {
    const some = fc.dictionary(fc.constantFrom('a', 'b', 'c', 'd'), fc.constantFrom('approve' as const, 'reject' as const));
    fc.assert(fc.property(some, some, (x, y) => {
      const [base, other] = [file(x), file(y)];
      expect(votes(mergeFeedback(base, other, base).file)).toEqual(votes(other));
      expect(votes(mergeFeedback(base, base, other).file)).toEqual(votes(other));
      expect(mergeFeedback(base, base, other).clash || mergeFeedback(base, other, base).clash).toBe(false);
    }));
  });
});
