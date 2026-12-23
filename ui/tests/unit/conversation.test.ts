import { describe, expect, it } from 'vitest';
import { decisionRows, intent, merge, nextTurn, past, plain, question, routineLine, shouldAsk, spoken, timeline, type Pending } from '../../src/lib/conversation';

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
  it('decides by itself what a message is, and is unsure only of a request phrased as a question', () => {
    expect(intent('Why this music')).toBe('ask');
    expect(intent('Remove this')).toBe('change');
    expect(intent('No music')).toBe('change');
    expect(intent('Could you cut the intro?')).toBe('unsure');
    expect(intent('Should we drop the second part')).toBe('unsure');
    expect(intent('Can you explain the opening?')).toBe('ask');
  });
  it('says a decision in the agent’s words: what it did, then why, without a percentage', () => {
    expect(spoken({ choice: 'Keep the second attempt', why: 'the first one breaks off', rejected: [] }))
      .toEqual({ did: 'I kept the second attempt.', why: 'The first one breaks off.' });
    expect(spoken({ choice: 'Push in to 108% at 0:21', why: 'tightens a long pause at 0:21', rejected: [] }))
      .toEqual({ did: 'I pushed in a little at 0:21.', why: 'It tightens a long pause at 0:21.' });
    expect(spoken({ choice: 'Music: Calm piano', why: '', rejected: [{ label: 'Fast guitar', why: 'too busy under fast speech' }] }))
      .toEqual({ did: 'Music: I chose calm piano.', why: 'Fast guitar: too busy under fast speech.' });
    expect(spoken({ choice: 'none of them', why: '', rejected: [] }).did).toBe('I passed over every option.');
    expect(['trim', 'shorten', 'use', 'keep', 'swap'].map(past)).toEqual(['trimmed', 'shortened', 'used', 'kept', 'swapped']);
  });
  it('folds routine choices of a kind into one line and keeps every unsure one as its own message', () => {
    const d = (t: number, confidence: number | null) => ({ id: String(t), decision: `move:${t}`, choice: 'Push in', why: '', rejected: [], confidence, stage: 'moves', t });
    const rows = decisionRows([d(1, 0.9), d(2, 0.95), d(3, null), d(4, 0.5)]);
    expect(rows.map(r => r.kind)).toEqual(['routine', 'decision']);
    expect(rows[0].kind === 'routine' && routineLine(rows[0].group, rows[0].items.length)).toBe('Made 3 camera moves');
    expect(decisionRows([d(1, 0.9), d(2, 0.9)]).map(r => r.kind)).toEqual(['decision', 'decision']);
    const log = merge(rows, [{ id: 'm1', text: 'why?', from: 'you', at: new Date(3500).toISOString() }]);
    expect(log.map(r => r.key)).toEqual(['routine-camera', 'm1', 'decision-4']);
  });
});
