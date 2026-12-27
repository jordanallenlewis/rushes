import { describe, expect, it } from 'vitest';
import shades from '../../../tests/data/large-type-shade.json';
import { changeBlock, darkAt, framing, linesOf, toggleBreak, typeAt, typeEntries, wordAt, type PlacedBlock, type PlayType, type TypeBlock, type TypeStyle } from '../../src/lib/boardType';
import { playBoard, resolve, type BoardAnswer, type BoardDoc, type Media } from '../../src/lib/storyboard';

const style: TypeStyle = {
  width: 1920, height: 1080, fonts: 'editorial', tracking: -0.018, ink: '#f7f5f0', shade: '#11100f', appear_s: 0.24, leave_s: 0.17, blur_em: 0.12,
  pause_s: 1.2, open_s: 3, ease_in_s: 0.9, ease_out_s: 1.2, lead_s: 0.7, tail_s: 0.8, join_s: 4, making: false,
};
const word = (text: string, d: number, x: number, level = 'small') => ({ text, d, level, x, y: 0.5, width: 0.1, size: 0.08 });
const block = (more: Partial<PlacedBlock> = {}): PlacedBlock => ({
  t: 2, t1: 3, dur: 1.5, n: 3, text: 'one two three', big: 2, lines: [2, 1], base: 0.08, box: [0.1, 0.4, 0.3, 0.2], place: [0.25, 0.5],
  words: [word('one', 0, 0.1), word('two', 0.3, 0.2), word('three', 0.6, 0.1, 'big')],
  side: -1, view: [-0.1, 0, 1.2], face: [0.6, 0.2, 0.2, 0.4], dark: 0.85, at: 2, from: 0, to: 20, ...more,
});
const play = (...blocks: PlacedBlock[]): PlayType => ({ style, blocks, fonts: { small: 's', big: 'b' } });

describe('large words in the sketch', () => {
  it('shades like the render', () => {
    for (const c of shades) {
      const b = { ...block(), ...c } as unknown as TypeBlock;
      for (const [x, y, beside, past] of c.at) {
        const got = darkAt(b, c.size[1] > c.size[0], x, y);
        expect(got[0], `${c.name} ${x} ${y}`).toBeCloseTo(beside, 2);
        expect(got[1], `${c.name} ${x} ${y} edge`).toBeCloseTo(past, 2);
      }
    }
  });

  it('glides over before the first word, back after the last, and is gone otherwise', () => {
    const p = play(block());
    expect(typeAt(p, 1)).toBeNull();
    expect(typeAt(p, 1.65)!.framed).toBeCloseTo(0.5, 1);
    expect(typeAt(p, 2.5)).toMatchObject({ framed: 1, shade: 1 });
    expect(typeAt(p, 3.9)!.framed).toBeCloseTo(0.5, 1);
    expect(typeAt(p, 5)).toBeNull();
  });

  it('is framed from the cut on when the words follow close behind it', () => {
    const p = play(block({ from: 1.6 }));
    expect(typeAt(p, 1.7)!.framed).toBe(1);
    expect(typeAt(p, 1.5)).toBeNull();
  });

  it('keeps the framing in a pause while the light comes back a little', () => {
    const p = play(block(), block({ at: 6, t: 6, t1: 7 }));
    const mid = typeAt(p, 4.8)!;
    expect(mid.framed).toBe(1);
    expect(mid.shade).toBeGreaterThan(0);
    expect(mid.shade).toBeLessThan(0.7);
    expect(typeAt(play(block(), block({ at: 4 })), 3.7)!.shade).toBe(1);
  });

  it('frames the speaker about the middle of the picture', () => {
    expect(framing([0, 0, 1], 0)).toBe('');
    // a point p is shown at (p - x) * s; about the middle that is s * (p - .5) + .5 + shift
    const [, x, , s] = /translate\(([-\d.]+)%, ([-\d.]+)%\) scale\(([\d.]+)\)/.exec(framing([0.2, 0.1, 1.25], 1))!.map(Number);
    expect(s * (0.6 - 0.5) + 0.5 + x / 100).toBeCloseTo((0.6 - 0.2) * 1.25, 3);
  });

  it('sharpens a word as it is said and fades it with its block', () => {
    expect(wordAt(-0.1, 1, 0.17, style).opacity).toBe(0);
    const early = wordAt(0.05, 1, 0.17, style);
    expect(early.opacity).toBeGreaterThan(0.3);
    expect(early.blur).toBeGreaterThan(0);
    expect(wordAt(0.5, 1, 0.17, style)).toEqual({ opacity: 1, blur: 0 });
    expect(wordAt(0.5, 0.085, 0.17, style).opacity).toBeCloseTo(0.5, 2);
  });

  it('plays them where their words are said, in the frame of the finished video', () => {
    const at = { file: 'a.mp4', t0: 1, t1: 9 };
    const beat = { id: 'b1', keep: true, at, rank: 1, why: '', heard: { text: 'x', trims: [] } };
    const doc = { title: '', point: '', seconds: 8, beats: [beat], left_out: [], questions: [], problems: [] } as BoardDoc;
    const { at: _a, from: _f, to: _t, ...plain } = block();
    const words: BoardAnswer['words'] = { b1: { words: [['one', 2, 2.2], ['nine', 8.7, 9]], before: null, after: null, type: [plain] } };
    const files = { 'a.mp4': { key: 'k', kind: 'video', duration: 10, width: 1080, height: 1920, voice: true, light: [true] } };
    const media: Media = { light: () => 'l', voice: () => 'v', still: () => 's', font: (pair, level) => `${pair}-${level}` };
    const got = playBoard(doc, resolve(doc, words, {}), { files, captions: {}, words, type: style }, media);
    expect([got.width, got.height]).toEqual([1920, 1080]);
    expect(got.type!.blocks[0].at).toBeCloseTo(1.08, 3);
    // moved in time by a person: the block and its framing come later
    const later = { b1: { ...words.b1, type: [{ ...plain, late: 0.3 }] } };
    expect(playBoard(doc, resolve(doc, later, {}), { files, captions: {}, words: later, type: style }, media).type!.blocks[0].at).toBeCloseTo(1.38, 3);
    expect(got.shots.every((s) => s.speaker)).toBe(true); // framed anew, with or without a voice file
    expect(got.type!.fonts).toEqual({ small: 'editorial-small', big: 'editorial-big' });
    expect(playBoard(doc, resolve(doc, words, {}), { files, captions: {}, words }, media)).not.toHaveProperty('type');
    const scenes = [{ part: 'b1', at: 0, dur: 100, score: {} as never }];
    const drawn = playBoard(doc, resolve(doc, words, {}), { files, captions: {}, words, type: style, scenes }, media);
    expect(drawn.scenes).toHaveLength(1); // the drawing has the picture to itself
    expect(drawn).not.toHaveProperty('type');
  });
});

describe('changing them', () => {
  const g = block();
  it('writes one entry per block, on top of what was changed before', () => {
    const first = changeBlock({}, 'b1', g, { size: 1.1 });
    expect(first).toEqual({ 'beats/b1/type@2000': { type: { words: 3, size: 1.1 } } });
    const more = changeBlock(first, 'b1', { ...g, t: 2.04 }, { place: [0.3, 0.4] });
    expect(more).toEqual({ 'beats/b1/type@2000': { type: { words: 3, size: 1.1, place: [0.3, 0.4] } } });
    expect(typeEntries(more, 'b1')[0][1]).toBe(2);
    expect(typeEntries(more, 'b2')).toEqual([]);
  });
  it('forgets the lines when the words change, and the entry when nothing is left', () => {
    const lined = changeBlock({}, 'b1', g, { lines: [1, 2], big: 1 });
    expect(changeBlock(lined, 'b1', g, { text: 'hello' })).toEqual({ 'beats/b1/type@2000': { type: { words: 3, text: 'hello' } } });
    expect(changeBlock(lined, 'b1', g, { lines: undefined, big: undefined, words: undefined })).toEqual({ 'beats/b1/type@2000': undefined });
  });
  it('sets and takes away line breaks', () => {
    expect(linesOf(g)).toEqual([['one', 'two'], ['three']]);
    expect(toggleBreak([2, 1], 1)).toEqual([1, 1, 1]);
    expect(toggleBreak([2, 1], 2)).toEqual([3]);
  });
});
