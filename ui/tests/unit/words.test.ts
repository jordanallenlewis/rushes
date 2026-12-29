import { describe, expect, it } from 'vitest';
import { changesFrom, withChanges, type Change } from '../../src/lib/changes';
import { changed, clock, notShown, type LivePlan } from '../../src/lib/livePlan';
import { projectWords } from '../../src/lib/wordProjection';
import { about, captionWithout, inCaptions, onlyCaptions, saidOf, setWords, withText, wordsOf, type ShownWord } from '../../src/lib/words';
import { understoodLine } from '../../src/lib/conversation';
import type { PackWord, ReviewPack } from '../../src/lib/types';

// One word out of the edit, or back (#1061), and a caption's words (#1025).
const word = (text: string, src0: number, src1: number, more: Partial<PackWord> = {}): PackWord => ({ ref: `word:main:${src0 * 1000}-${src1 * 1000}`, text, src0, src1, ...more });
const pack = {
  runtime: 5, removed: [], moves: [], graphics: [], overlays: [], sound: [],
  cuts: [
    { id: 'cut:3589f21b9f', rev: '1', rush: 'main', f0: 0, f1: 90, src0: 10, src1: 13, out0: 0, out1: 3, sids: [1],
      words: [word('We', 10.2, 10.4), word('uh,', 10.8, 11, { tight: true }), word('went', 11.2, 11.5), word('home.', 12, 12.6), word('and', 13.02, 13.2, { out: 'left', sid: 1, rest: true })] },
    { id: 'cut:6b42507e1c', rev: '1', rush: 'main', f0: 90, f1: 150, src0: 20, src1: 22, out0: 3, out1: 5, sids: [2], words: [word('Then', 20.1, 20.4), word('slept.', 21, 21.5)] },
  ],
  captions: [{ id: 'caption:ad30f9b8c7', rev: '1', t0: 0.2, t1: 2.6, text: 'We uh, went home.' }, { id: 'caption:0bbcd4eecb', rev: '1', t0: 3.1, t1: 4.5, text: 'Then slept.' }],
} as unknown as ReviewPack;
const piece = (at: number, frames: number, src0: number) => ({ at, frames, start: src0 * 30, src0, src1: src0 + frames / 30, runs: [[0, src0 * 30, frames, false]] as [number, number, number, boolean][] });
const plan = {
  state: 'ready', width: 1920, height: 1080, fps: [30, 1], frames: 150, sources: {}, pieces: [piece(0, 90, 10), piece(90, 60, 20)], colour: {}, shades: [], moves: [], dissolves: [], layers: [], captions: null,
  sound: { mix: 'mix.wav', voice: 'v', offset: 0, stamp: 's' },
} as unknown as LivePlan;
const cut = (changes: Change[] = []) => wordsOf(pack, { id: pack.cuts[0].id, kind: 'cut', t0: 0, t1: 3 }, changes);
const texts = (list: ShownWord[]) => list.filter((x) => !x.out).map((x) => x.w.text).join(' ');

describe('the words of a piece', () => {
  it('lists what plays and what is out, and a change switches one', () => {
    expect(texts(cut())).toBe('We uh, went home.');
    const out = setWords([], [cut()[1]], true);
    expect(out).toMatchObject([{ id: 'cut:3589f21b9f', stage: 'cut', fb: { words: { out: ['word:main:10800-11000'] } }, label: 'Take out “uh”' }]);
    expect(texts(cut(out))).toBe('We went home.');
    expect(setWords(out, [cut(out)[1]], false)).toEqual([]);
    expect(setWords([], [cut()[1], cut()[3]], true)[0].label).toBe('Take out “uh”, “home”');
    const back = setWords([], [cut()[4]], false);
    expect(back[0]).toMatchObject({ fb: { words: { back: ['word:main:13020-13200'] } }, label: 'Put back “and”' });
    expect(setWords([], [cut()[4]], true)).toEqual([]);
    expect(setWords([], [cut()[4]], true, true)[0].fb!.words).toEqual({ out: ['word:main:13020-13200'] });
  });
  it('stands beside a dragged edge, and survives a reload', () => {
    const edge: Change = { id: 'cut:3589f21b9f', rev: '1', label: 'Piece 1 ends sooner', fb: { edges: { src1: 12.7 } }, value: { out: 'Piece 1 ends sooner' } };
    const both = setWords([edge], [cut()[1], cut()[2]], true);
    expect(both).toMatchObject([{ fb: { edges: { src1: 12.7 }, words: { out: ['word:main:10800-11000', 'word:main:11200-11500'] } }, label: 'Piece 1 ends sooner; Take out “uh, went”' }]);
    const read = changesFrom(withChanges({ schema: 'rushes.feedback/1' } as never, both));
    expect(read[0].fb).toEqual(both[0].fb);
    expect(setWords(read, cut(read).slice(1, 3), false)).toMatchObject([{ fb: { edges: { src1: 12.7 } }, label: 'Piece 1 ends sooner' }]);
  });
  it('gives a caption the words it stands for, and says what a tight one means', () => {
    const list = wordsOf(pack, { id: 'caption:ad30f9b8c7', kind: 'caption', t0: 0.2, t1: 2.6 }, []);
    expect(texts(list)).toBe('We uh, went home.');
    const out = setWords([], [list[1]], true);
    expect(about(cut(out)[1])).toContain('you may hear the cut');
    expect(captionWithout(pack, pack.captions[0], out)).toBe('We went home.');
    const only = onlyCaptions(pack, out, cut(out)[1])!;
    expect(only).toMatchObject([{ id: 'caption:ad30f9b8c7', fb: { text: 'We went home.' }, stage: 'captions' }]);
    expect(only).toHaveLength(1);
  });
  it('says how much shorter the video gets, and what each part of a loaded change says', () => {
    const c = { say: 'Take out “uh”', t: 0.8, decision: { id: 'cut:3589f21b9f', action: 'change', words: { out: ['word:main:10800-11000'] } } };
    expect(understoodLine({ understood: true, changes: [c] } as never, pack)).toBe('At 0:00: take out “uh”. The video gets about 0.4 s shorter.');
    const loaded = (label: string, edges: object) => saidOf({ id: 'cut:3589f21b9f', label, fb: { edges } });
    expect(loaded('Starts later; Ends sooner; Take out “uh”', { src0: 1, src1: 2 })).toEqual({ in: 'Starts later', out: 'Ends sooner', words: 'Take out “uh”' });
    expect(loaded('Starts later', { src0: 1 })).toEqual({ in: 'Starts later' });
  });
  it('knows whether a caption shows the word at all', () => {
    const other = { ...pack, captions: [{ ...pack.captions[0], text: 'We went home.' }] } as ReviewPack;
    expect([inCaptions(pack, [], cut()[1]), inCaptions(other, [], cut()[1])]).toEqual([true, false]);
    expect(onlyCaptions(other, [], cut()[1])).toBeNull();
  });
  it('leaves a word to the caption that shows it, also when that one comes up late', () => {
    const captions = [{ id: 'caption:ad30f9b8c7', rev: '1', t0: 0.2, t1: 1.3, text: 'We uh,' }, { id: 'caption:0bbcd4eecb', rev: '1', t0: 1.4, t1: 2.6, text: 'went home.' }];
    const of = (now: typeof captions) => now.map((c) => texts(wordsOf({ ...pack, captions: now } as ReviewPack, { ...c, kind: 'caption' }, [])));
    expect(of(captions)).toEqual(['We uh,', 'went home.']);
    captions[0].t1 = captions[1].t0 = 1.5; // 'went' is over by now
    expect(of(captions)).toEqual(['We uh,', 'went home.']);
  });
  it('takes words that share one time out of a caption together', () => {
    const cuts = [{ ...pack.cuts[0], words: [word('We uh,', 10.3, 10.3), ...pack.cuts[0].words!.slice(2)] }];
    expect(captionWithout({ ...pack, cuts } as ReviewPack, pack.captions[0], [], ['word:main:10300-10300'])).toBe('went home.');
  });
  it('takes new words for a caption, and none when they are the same', () => {
    expect(withText([], pack.captions[1], ' Then  slept. ')).toEqual([]);
    expect(withText([], pack.captions[1], 'Then I slept.')).toMatchObject([{ id: 'caption:0bbcd4eecb', fb: { text: 'Then I slept.' } }]);
  });
});

describe('the planned edit without a word', () => {
  it('closes over it at once, and the playhead stays on the words around it', () => {
    const out = setWords([], [cut()[1]], true);
    const now = changed(plan, pack, out, {});
    expect(now.pieces.map((p) => [p.at, p.frames, p.was])).toEqual([[0, 21, 0], [21, 57, 0], [78, 60, 1]]);
    expect(now.pieces[1].src0).toBeCloseTo(11.1);
    const time = clock(plan, now);
    expect(time.toPlay(2)).toBeCloseTo(2 - 0.4);
    expect(time.toPlan(time.toPlay(2))).toBeCloseTo(2);
    expect(time.toPlay(3.5)).toBeCloseTo(3.1);
    expect(time.toPlay(5)).toBeCloseTo(4.6);
    expect(time.toPlan(4.6)).toBeCloseTo(5);
  });
  it('lets a word back in, with the recorded sound', () => {
    const now = changed(plan, pack, setWords([], [cut()[4]], false), {});
    expect(now.pieces.map((p) => p.was)).toEqual([0, 1]);
    expect(now.pieces[0].src1).toBeCloseTo(13.3);
    expect(notShown(pack, plan, setWords([], [cut()[4]], false), {})).toContain('captions after the update');
  });
});

describe('the timeline of a word change', () => {
  const words = { schema: 'words', words: [[0.2, 0.4, 'We'], [0.8, 1, 'uh,'], [1.2, 1.5, 'went'], [3.1, 3.4, 'Then']] as [number, number, string][] };
  const wave = { schema: 'peaks', source: 'mix', duration: 5, rate: 48000,
    peaks: Array.from({ length: 50 }, (_, i): [number, number] => [-i / 50, i / 50]) };
  it.each([true, false])('closes the bars on the join and retimes every following word (Live %s)', (live) => {
    const changes = setWords([], [cut()[1]], true);
    const now = changed(plan, pack, changes, {});
    const p = projectWords(live ? plan : null, live ? now : null, changes, pack, wave, words, pack.cuts)!;
    expect(p.duration).toBeCloseTo(4.6);
    expect(p.join).toBeCloseTo(0.7);
    expect(p.removed).toBeCloseTo(0.4);
    expect(p.peaks?.peaks).toEqual([...wave.peaks.slice(0, 7), ...wave.peaks.slice(11)]);
    expect(p.words?.words.map((w) => w[2])).toEqual(['We', 'went', 'Then']);
    expect(p.words?.words[2][0]).toBeCloseTo(2.7);
    expect(p.pieces.map((q) => q.f0)).toEqual([0, 21, 78]);
    expect(p.toPlan(p.join)).toBeCloseTo(1.1);
    expect(p.toPlay(5)).toBeCloseTo(4.6);
    expect(wave.peaks).toHaveLength(50);
  });
  it('moves the bars even when a restoration exactly replaces the removed time', () => {
    const adjusted = structuredClone(pack);
    adjusted.cuts[0].words![4].src1 = 13.3;
    const changes = setWords(setWords([], [cut()[1]], true), [cut()[4]], false);
    const p = projectWords(plan, changed(plan, adjusted, changes, {}), changes, adjusted, wave, words, [])!;
    expect(p.duration).toBe(5);
    expect(p.peaks?.peaks[7]).toEqual(wave.peaks[11]);
    expect(p.words?.words.map(w => w[2])).toEqual(['We', 'went', 'and', 'Then']);
  });
  it('focuses the latest join and sizes its own gap only', () => {
    const changes = setWords(setWords([], [cut()[1]], true), [cut()[3]], true);
    const p = projectWords(null, null, changes, pack, null, null, [])!;
    expect(p.join).toBeCloseTo(1.5);
    expect(p.removed).toBeCloseTo(0.8);
    expect(p.duration).toBeCloseTo(3.8);
  });
  it('puts a restored word at its new time and leaves a gap in the old master waveform', () => {
    const changes = setWords([], [cut()[4]], false);
    const p = projectWords(plan, changed(plan, pack, changes, {}), changes, pack, wave, words, [])!;
    expect(p.duration).toBeCloseTo(5.3);
    expect(p.join).toBeCloseTo(3.02);
    expect(p.removed).toBe(0);
    expect(p.peaks?.peaks.slice(30, 33)).toEqual([[0, 0], [0, 0], [0, 0]]);
    expect(p.words?.words.map((w) => w[2])).toEqual(['We', 'uh,', 'went', 'and', 'Then']);
  });
  it('keeps a caption correction, an undo and a missing word off the waveform', () => {
    for (const changes of [[], withText([], pack.captions[0], 'Hello'), [{ id: pack.cuts[0].id, label: '', fb: { words: { out: ['missing'] } } }]]) {
      expect(projectWords(null, null, changes, pack, wave, words, [])).toBeNull();
    }
  });
});
