import { describe, expect, it } from 'vitest';
import { plainChoice, plainRejected, plainTimes } from '../../src/lib/decisionText';

describe('decision text in plain words', () => {
  it('turns a punch-in record into a sentence', () => {
    expect(plainChoice('punch-in at 12.40 s', { kind: 'punch-in', scale0: 1, scale1: 1.12 })).toBe('Push in to 112% at 0:12');
  });
  it('leaves unknown choices to the recorded text', () => {
    expect(plainChoice('x', { kind: 'other' })).toBeNull();
    expect(plainChoice('x', null)).toBeNull();
  });
  it('words times and turned-down options', () => {
    expect(plainTimes('covers the jump cut at 72.50 s')).toBe('covers the jump cut at 1:12');
    expect(plainTimes('shorter than 0.6 s')).toBe('shorter than 0.6 s');
    expect(plainRejected('scale 1')).toBe('No push-in');
    expect(plainRejected('First attempt')).toBe('First attempt');
  });
});
