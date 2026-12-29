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
  it('only displays the time and fixed wording for unclear speech', () => {
    const message = 'Speech was unclear at 1:02:03. Check the words left out of the transcript.';
    expect(noticeEntries([note(message)])).toMatchObject([{ line: message, notices: [{ message }] }]);
    for (const text of ['C:\\clips\\take.mov', '/Volumes/Media/take.mov', 'some words']) {
      expect(noticeEntries([note(`Speech was unclear at ${text}. Check the words left out of the transcript.`)])).toEqual([]);
    }
  });
  it('keeps the wordings of older runs', () => {
    const old = 'This style crops about 68% of the picture from the top and bottom (360x640 to 1138x640). Try --profile short-vertical.';
    expect(noticeLine(old)).toContain('make the video upright');
    expect(noticeLine(old.replace('style', 'taste').replace('--profile', '--taste'))).toBe(noticeLine(old));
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
  it('counts in good English', () => {
    expect(noticeLine('Storyboard: 0 of 1 parts as approved. Part 1: no still.')).toBe('0 of 1 storyboard part is as you approved. Look at part 1.');
    expect(noticeLine('Storyboard: 1 of 4 parts as approved. Part 2: no sti')).toBe('1 of 4 storyboard parts is as you approved. Look at part 2 and the rest.');
  });
  it('does not take a part number from a picture name', () => {
    expect(noticeLine('1 picture of your style is not in the approved storyboard: a (part 9), b.png (part 2)')).toBe('1 picture of your taste is not in the storyboard you approved. Look at part 2.');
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
    expect(one).toMatchObject({ stages: ['graphics', 'shorts'], times: [12, 75], t: 8 });
    expect(one.notices).toHaveLength(4);
  });
  const check = (id: string, sentence: string) => ({ id, sentence });
  const first = (jobs: string) => check('first_choice', `The first choice for ${jobs} did not deliver its result.`);
  const early = note('graphics: the Cinetic renderer is not ready (x); using the built-in renderer', { stage: 'graphics' });
  const late = note('Cinetic: motion graphics: HyperFrames (failed)', { stage: 'qa' });
  it('puts a note that comes again under what the person said since', () => {
    expect(noticeEntries([note('One drawn scene was left out.', { t: 1 }), note('graphics: no LUMEN backdrop (x)', { t: 5 }), note('One drawn scene was left out.', { t: 100 })]).map((e) => e.t)).toEqual([5, 100]);
  });
  it('does not warn about a tool before a step knows whether it has work', () => {
    for (const job of ['motion graphics', 'sound effects', 'voice clean-up', 'skin retouch', 'generated B-roll']) expect(noticeLine(`${job}: Tool is not ready; rushes tools install best`)).toBeNull();
  });
  it('says that something is missing when the best tool did the rest, whatever the final check says', () => {
    const missing = note('Cinetic: motion graphics: Cinetic (1.0) (card-2 did not reach the master); check the card and re-run graphics and render', { stage: 'qa', video_t: 12 });
    const [entry] = noticeEntries([missing], [first('motion graphics (Cinetic)')]);
    expect(entry).toMatchObject({ line: 'Some graphics are missing from the video.', times: [12] });
    expect(noticeLine('Cinetic: motion graphics: Cinetic (left out: chapter: QA removed a blank cue)')).toBe(entry.line);
    expect(noticeLine('Cinetic: motion graphics: Cinetic and HyperFrames (1.0) (card-1: no Cinetic result)')).toBe('I couldn’t use the best tool for the graphics. Check how they look.');
    expect(noticeLine('earshot: sound effects: local:earshot (0.1) (no sound returned)')).toMatch(/may sound simpler or be missing/);
  });
  it('says a credit line that is too wide once', () => {
    const credit = note('graphics: credit not shown: the credit line is 2100 px wide');
    expect(noticeEntries([credit])).toHaveLength(1);
    expect(noticeEntries([credit], [check('credit_shown', 'Credited footage is on screen without its credit line.')])).toEqual([]);
  });
  it('keeps the missing result when the check only names the tool that failed', () => {
    const missing = note('CTC: word alignment: not done (no aligned words were recorded)', { stage: 'qa' });
    const [entry] = noticeEntries([missing], [first('word alignment (CTC)')]);
    expect(entry?.line).toBe('I couldn’t time each word exactly. Check cuts close to a word.');
  });
  it('leaves out what the final check says, early and late, and says it when the check does not', () => {
    const list = [early, late, note('One drawn scene was left out.')];
    expect(noticeEntries(list)).toHaveLength(2);
    expect(noticeEntries([late, note('One drawn scene was left out.')], [first('motion graphics (HyperFrames)')]).map((e) => e.line)).toEqual(['I left out a drawn scene, because I couldn’t draw it.']);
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
