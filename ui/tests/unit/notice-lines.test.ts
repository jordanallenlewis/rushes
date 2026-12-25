import { describe, expect, it } from 'vitest';
import listed from '../../../tests/data/notices.json';
import { noticeEntries, noticeLine } from '../../src/lib/noticeLines';

type Row = { message: string; say: string | null; why?: string };
const rows = Object.entries(listed.writers as Record<string, Row[]>).flatMap(([from, list]) => list.map((row) => [from, row.message, row.say] as const));
const note = (message: string, more: { stage?: string; video_t?: number; t?: number } = {}) => ({ stage: 'graphics', kind: 'warning', message, fix: null, t: 1, ...more });

// tests/test_notice_words.py finds the notices in the source and fails for one that is not on the list
describe('the notices the stages can write', () => {
  it.each(rows)('%s: %s', (_from, message, say) => { expect(noticeLine(message)).toBe(say); });
  it('says them in plain words: no setting, file, program or number format of the log', () => {
    for (const [, , say] of rows) if (say) expect(say).not.toMatch(/worth checking|[a-z]_[a-z]|\w\.\w+ = |\.json|\bGPU|\bCPU|matte|encode|worker|fp16|undefined|null/);
  });
  it('keeps the wordings of older runs', () => {
    expect(noticeLine('no face track on piece 4: the camera moves leave it static')).toBe('I lost track of your face, so the camera stays still here.');
    expect(noticeLine('no headroom for punch-ins (scale cap 1.010)')).toMatch(/top of your head/);
    expect(noticeLine('no camera moves: 3 candidate(s) refused')).toBe('I kept the framing still.');
  });
  it('says nothing for a wording it does not know', () => {
    expect(noticeLine('something new: 12 of 14')).toBeNull();
    expect(noticeLine('A reason nobody listed. This step runs without it.')).toBeNull();
    expect(noticeEntries([note('something new')])).toEqual([]);
  });
});

describe('notices as messages', () => {
  it('groups the ones that read the same, with every step and time', () => {
    const accent = (id: string, colour: string) => `graphics: ${id}: brand accent ${colour} is too faint as text on x (1.90); template accent kept`;
    const [one, ...rest] = noticeEntries([
      note(accent('card-2', '#fff'), { video_t: 75, t: 5 }), note(accent('card-1', '#eee'), { video_t: 12, t: 6 }),
      note(accent('card-3', '#ddd'), { video_t: 12.4, t: 7 }), note(accent('card-4', '#ccc'), { stage: 'shorts', t: 8 }),
    ]);
    expect(rest).toEqual([]);
    expect(one).toMatchObject({ stages: ['graphics', 'shorts'], times: [12, 75], t: 5 });
    expect(one.notices).toHaveLength(4);
  });
  it('leaves out what the final check lists, and says it when the check does not', () => {
    const list = [note('Cinetic: motion graphics: not done (failed)'), note("expected feature 'music' was not used in this run"), note('One drawn scene was left out.')];
    expect(noticeEntries(list)).toHaveLength(3);
    expect(noticeEntries(list, ['first_choice', 'expect_features']).map((e) => e.line)).toEqual(['I left out a drawn scene, because I couldn’t draw it.']);
  });
});
