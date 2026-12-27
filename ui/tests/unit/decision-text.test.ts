import { describe, expect, it } from 'vitest';
import { plainChoice, plainRejected, overlayName, plainOverlay } from '../../src/lib/decisionText';

describe('decision text in plain words', () => {
  it('turns a punch-in record into a sentence', () => {
    expect(plainChoice('punch-in at 12.40 s', { kind: 'punch-in', scale0: 1, scale1: 1.12 })).toBe('Zoom in to 112% at 0:12');
  });
  it('leaves unknown choices to the recorded text', () => {
    expect(plainChoice('x', { kind: 'other' })).toBeNull();
    expect(plainChoice('x', null)).toBeNull();
  });
  it('names turned-down options', () => {
    expect(plainRejected('scale 1')).toBe('No zoom');
    expect(plainRejected('First attempt')).toBe('First attempt');
  });
});

it('says what an overlay is', () => {
  expect(['camoverlay', 'chapterstrip', 'b_roll'].map(overlayName)).toEqual(['Camera picture', 'Chapter name', 'B roll overlay']);
  expect(plainOverlay('chapterstrip')).toBe('The name of the chapter, for a few seconds');
});
