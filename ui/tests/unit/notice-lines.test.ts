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
    for (const [, , say] of rows) if (say) expect(say.replace(/“[^”]*”/g, '')).not.toMatch(/worth checking|[a-z]_[a-z]|\w\.\w+ = |\.json|\bGPU|\bCPU|matte|encode|worker|fp16|undefined|null/);
  });
  it('keeps the wordings of older runs', () => {
    expect(noticeLine('no face track on piece 4: the camera moves leave it static')).toBe('I lost track of your face, so the camera stays still here.');
    expect(noticeLine('no headroom for punch-ins (scale cap 1.010)')).toMatch(/top of your head/);
    expect(noticeLine('no camera moves: 3 candidate(s) refused')).toBe('I kept the framing still.');
    expect(noticeLine('no headroom demo.mp4 has no sound track: it is edited as a silent video.')).toMatch(/has no sound/);
  });
  it('is not misled by the words of a person: a title, a name or an address inside a notice', () => {
    for (const [, message] of rows) {
      expect(noticeLine(`Storyboard: 1 of 2 parts as approved. Part 2: the card "${message}" is missing.`)).toBe('1 of 2 storyboard parts is as you approved. Look at part 2.');
      expect(noticeLine(`expected feature '${message}' is not a known feature (qa.expect_features; known: moves)`)).toMatch(/I don’t know this feature/);
    }
    expect(noticeLine("expected feature 'constructor' is not a known feature (x)")).toMatch(/don’t know/);
    expect(noticeLine("expected feature 'picture.constructor' was not used in this run (x)")).toMatch(/don’t know/);
    expect(noticeLine('Storyboard: 1 of 2 parts as approved. Part 2: it is "My Part 7: the end", not "Music: a start".')).toBe('1 of 2 storyboard parts is as you approved. Look at part 2.');
  });
  it('says so when the list of storyboard differences was cut short', () => {
    expect(noticeLine('Storyboard: 1 of 5 parts as approved. Part 2: no still. Part 3: no sti')).toBe('1 of 5 storyboard parts is as you approved. Look at parts 2, 3 and the rest.');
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
  const check = (id: string, sentence: string) => ({ id, sentence });
  const first = (jobs: string) => check('first_choice', `The first choice for ${jobs} did not deliver its result.`);
  const early = note('motion graphics: Cinetic is not ready; rushes tools install best', { stage: 'graphics' });
  const late = note('Cinetic: motion graphics: HyperFrames (failed)', { stage: 'qa' });
  it('leaves out what the final check says, early and late, and says it when the check does not', () => {
    const list = [early, late, note('One drawn scene was left out.')];
    expect(noticeEntries(list)).toHaveLength(2);
    expect(noticeEntries(list, [first('motion graphics (HyperFrames)')]).map((e) => e.line)).toEqual(['I left out a drawn scene, because I couldn’t draw it.']);
  });
  it('keeps what a listed check does not say: another job, or the name of the feature', () => {
    expect(noticeEntries([early, late], [first('voice clean-up (DeepFilterNet)')])).toHaveLength(1);
    expect(noticeEntries([early, late], [check('first_choice', '')])).toHaveLength(1);
    expect(noticeEntries([note("expected feature 'music' was not used in this run (x)")], [check('expect_features', 'Check the video for a missing effect.')])).toHaveLength(1);
  });
  it('shows the newest messages, and counts none that stays in the log', () => {
    const left = Array.from({ length: 30 }, (_, i) => note(`cards: https://site-${i}.example/a skipped (x)`, { t: i }));
    const lines = noticeEntries([...left, ...Array.from({ length: 30 }, () => note('something new'))]).map((e) => e.line);
    expect(lines).toHaveLength(20);
    expect(lines.at(-1)).toContain('site-29.example');
  });
});
