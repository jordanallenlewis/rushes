import { describe, expect, it } from 'vitest';
import { plainChoice, plainRejected, plainTimes, overlayName, plainOverlay, plainReasons, plainTrim } from '../../src/lib/decisionText';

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

describe('reasons a creator understands', () => {
  it('names every reason a word trim can be kept for, never the code word', () => {
    // src/rushes/trims.py NO_ROOM, plus the two it writes for a person's or a profile's choice
    for (const why of ['tight', 'unaligned', 'min_trim', 'min_piece', 'veto', 'profile']) {
      const said = plainTrim({ reason: 'filler', text: 'um,', action: 'keep', why });
      expect(said).toMatch(/^Kept “um”: \w+ .{8,}$/);
      expect(said).not.toMatch(/tight|unaligned|min_|veto|filler/);
    }
    expect(plainTrim({ reason: 'filler', text: 'um,', action: 'keep', why: 'tight' })).toBe('Kept “um”: too close to the next word to cut cleanly');
    expect(plainTrim({ reason: 'false_start', text: 'if you', action: 'cut', why: null })).toBe('Cut false start “if you”');
  });
  it('says why a sentence went and what an overlay is', () => {
    expect(plainReasons(['other_take', 'editor', 'aside_to_editor'])).toBe('another take was chosen, said to the editor, not the viewer');
    expect(['camoverlay', 'chapterstrip', 'b_roll'].map(overlayName)).toEqual(['Camera picture', 'Chapter name', 'B roll overlay']);
    expect(plainOverlay('chapterstrip')).toBe('The name of the chapter, for a few seconds');
  });
});
