import { describe, expect, it } from 'vitest';
import { nextTurn, plain, question, shouldAsk, timeline, type Pending } from '../../src/lib/conversation';

describe('Agent conversation', () => {
  it('orders groups against the thread by the last event in each group', () => {
    const decisions = [1, 3].map(t => ({ id: String(t), decision: null, choice: 'Music', why: '', rejected: [], confidence: null, stage: 'audio', t }));
    const rows = timeline(decisions, [{ id: 'm1', text: 'why?', from: 'you', at: new Date(2000).toISOString() }]);
    expect(rows.map(r => r.key)).toEqual(['m1', 'step-sound']);
    expect(plain('Changed. The re-run starts at audio.')).toBe('Changed.');
  });
  it('holds the first turn until idle and preserves its reference', () => {
    const queue: Pending[] = [{ text: 'Why?', point: { at: 17 }, mode: 'ask' }, { text: 'Undo', mode: 'undo', point: null, undo: 'm2' }];
    expect(nextTurn(queue, true, false)).toBeUndefined();
    expect(nextTurn(queue, false, true)).toBeUndefined();
    expect(nextTurn(queue, false, false)?.point?.at).toBe(17);
    queue.shift();
    expect(nextTurn(queue, false, false)?.undo).toBe('m2');
  });
  it('keeps questions separate from directions and lets each level choose', () => {
    expect(question('Why this music')).toBe(true);
    expect(question('Remove this')).toBe(false);
    expect(shouldAsk('hands-off', true)).toBe(false);
    expect(shouldAsk('guided', false)).toBe(false);
    expect(shouldAsk('guided', true)).toBe(true);
    expect(shouldAsk('hands-on', false)).toBe(true);
  });
});
