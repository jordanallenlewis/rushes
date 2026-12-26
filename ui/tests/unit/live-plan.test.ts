import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it, vi } from 'vitest';
import { broughtIn, changed, clock, fadeAt, fitSpan, lands, framingAt, liesOn, liveBoard, moveAt, notShown, pictureIn, playsAt, soundOf, type LiveAnswer, type LiveFraming, type LiveMove, type LivePlan, type LiveUrls, type Waiting } from '../../src/lib/livePlan';
import { frameAt, frameMs, measure, mountLetters, onFrame, type Letter, type Letters } from '../../src/lib/letters';
import { litSteps, putCues, wordSteps, type CaptionLay } from '../../src/lib/captionRules';
import { askWith } from '../../src/lib/liveCaptions';
import { withText } from '../../src/lib/words';
import { withStills } from '../../src/lib/clearVideo';
import { askedElse, inOrder, layered, LiveEdit, notApplied, stepOf } from '../../src/lib/live.svelte';
import { dragged, holds, placeNow, snapTo, startNow, timed, trackOf } from '../../src/lib/tracks';
import { changesFrom, fromDirection, withChanges, withPart, type Change } from '../../src/lib/changes';
import { toFeedback, emptyFeedback } from '../../src/lib/reviewModel';
import type { ReviewPack } from '../../src/lib/types';

// The planned edit as it plays before it is rendered (#1050).
const shared = JSON.parse(readFileSync(join(process.cwd(), '../tests/fixtures/live_moves.json'), 'utf8'));
const cases = shared.cases as { move: LiveMove; at: [number, [number, number, number]][] }[];

const style = { font: 'f', metrics: [1000, 900, 300] as [number, number, number], size: 60, bold: true, fill: '#ffffff', fill_a: 1, line: '#000000', line_a: 1, bord: 2, an: 2, spacing: 0 };
const said = (text: string, t0: number, t1: number) => ({ t0, t1, layer: 0, style: 'cap', spans: [{ text: '', tags: { pos: [960, 900] as [number, number] } }, { text }] });
const letters: Letters = { w: 1920, h: 1080, styles: { cap: style }, events: [said('one two', 0, 2), said('three', 4, 5.5)] };
// three pieces of 60 frames at 30 per second: 0-2 s, 10-12 s and 20-22 s of the recording
const piece = (at: number, src0: number) => ({ at, frames: 60, start: src0 * 30, src0, src1: src0 + 2, runs: [[0, src0 * 30, 60, false]] as [number, number, number, boolean][] });
const plan: LivePlan = {
  state: 'ready', rev: 'r1', width: 1920, height: 1080, fps: [30, 1], frames: 180, fit: 'pad', source_size: [1920, 1080],
  sources: { main: { key: 'k', files: ['000.mp4'], chunk: 30, fps: 30 } }, pieces: [piece(0, 0), piece(60, 10), piece(120, 20)], colour: {}, shades: [],
  moves: [{ f0: 60, f1: 120, s0: 1, s1: 1.2, c0: [0.5, 0.5], c1: [0.5, 0.5], ease: 'linear' }], dissolves: [[120, 3]],
  layers: [{ id: 'gfx-0', owner: 'graphics', out0: 4.5, out1: 5.5, box: [0, 0.7, 0.3, 0.1], z: 20, key: 'g', file: 'clip.webm', ready: true }],
  captions: letters, sound: { mix: 'mix.wav', voice: 'v', offset: 0, stamp: 's' }, fade_in: 0, fade_out: 0, intro: null, pip: null, beats: [],
  stamps: { cut: 'c1', graphics: 'g1', captions: 'p1', audio: 'a1' }, ready: { film: false }, stand_ins: [], making: 0,
};
const cut = (id: string, f0: number, src0: number) => ({ id, rev: '1', f0, f1: f0 + 60, src0, src1: src0 + 2, out0: f0 / 30, out1: f0 / 30 + 2, sentences: [{ sid: f0, src0: src0 + 0.1, src1: src0 + 1.8 }] });
const pack = {
  runtime: 6, cuts: [cut('cut:a', 0, 0), cut('cut:b', 60, 10), cut('cut:c', 120, 20)],
  removed: [{ id: 'removed:x', rev: '1', sid: 7, src0: 14, src1: 15, text: 'again', reasons: [] }],
  captions: [{ id: 'caption:1', rev: '1', t0: 0, t1: 2, text: 'one two', placement: { baseline: 0.8 } }, { id: 'caption:2', rev: '1', t0: 4, t1: 5.5, text: 'three' }],
  graphics: [{ id: 'graphic:l3', rev: '1', kind: 'lower-third', out0: 4.5, out1: 5.5 }], overlays: [], broll: [], cards: [], layout: [],
  moves: [{ id: 'move:1', rev: '1', out0: 2, out1: 4 }], sound: [{ id: 'music:bed', rev: '1' }, { id: 'sfx:1', rev: '1' }, { id: 'sfx:2', rev: '1' }],
} as unknown as ReviewPack;
const no = (...ids: string[]) => Object.fromEntries(ids.map((id) => [id, { action: 'reject' }]));
const change = (id: string, fb: object): Change => ({ id, label: id, fb }) as unknown as Change;
const urls: LiveUrls = { light: (k, p) => `${k}/${p}`, still: (k, at) => `${k}@${at}`, sound: (n) => n, font: (k) => k };

describe('the camera of the planned edit', () => {
  it('is the one the render uses, on every case both run', () => {
    for (const c of cases) for (const [f, want] of c.at) moveAt([c.move], f).forEach((v, i) => expect(v).toBeCloseTo(want[i], 5));
  });
  it('shows the whole picture outside every move, and a tall recording with sides', () => {
    expect(moveAt(plan.moves, 10)).toEqual([0, 0, 1]);
    expect(pictureIn({ fit: 'pad', width: 1920, height: 1080, source_size: [1080, 1920] })).toEqual([(1 - 0.31640625) / 2, 0, 0.31640625, 1]);
    expect(pictureIn({ fit: 'crop', width: 1920, height: 1080, source_size: [1080, 1920] })[2]).toBe(1);
  });
});

describe('the speaker beside the large words', () => {
  const large = shared.framing as { rows: LiveFraming[]; at: [number, [number, number, number]][] }[];
  it('is framed as the render does it, on every case both run', () => {
    for (const c of large) for (const [f, want] of c.at) framingAt(c.rows, f).forEach((v, i) => expect(v).toBeCloseTo(want[i], 5));
    expect(framingAt(large[0].rows, 39)).toEqual([0, 0, 1]);
    expect(framingAt(undefined, 50)).toEqual([0, 0, 1]);
  });
  it('is put on after the camera, and moves with a changed cut', () => {
    const row = { f0: 60, f1: 180, scene0: 60, scene1: 180, lead: 0, tail: 0, x: -0.1, y: 0, s: 1 };
    const framed = { ...plan, framing: [row] };
    const moved = liveBoard(framed, urls).shots[1].draw!.transform!;
    expect(moved(3)).toMatch(/^translate\(10%, 0%\) scale\(1\) translate\(.*\) scale\(1\./);
    expect(moved(5)).toBe('translate(10%, 0%) scale(1)');
    expect(liveBoard(plan, urls).shots[2].draw!.transform!(5)).toBe('');
    expect(changed(framed, pack, [], no('cut:a')).framing).toEqual([{ ...row, f0: 0, f1: 120, scene0: 0, scene1: 120 }]);
  });
});

describe('a change on the planned edit', () => {
  it('is the same plan when nothing changed, so nothing is drawn again', () => expect(changed(plan, pack, [], {})).toEqual({ ...plan }));

  it('takes a piece out, with its camera, and closes over it', () => {
    const now = changed(plan, pack, [], no('cut:b'));
    expect(now.pieces.map((p) => [p.at, p.src0])).toEqual([[0, 0], [60, 20]]);
    expect(now.frames).toBe(120);
    expect(now.moves).toEqual([]);
    expect(now.dissolves).toEqual([]); // its two pieces do not meet any more
    expect(now.layers[0].out0).toBeCloseTo(2.5, 2);
    now.captions!.events.forEach((e, i) => expect(e.t0).toBeCloseTo([0, 2][i], 1));
    expect(now.captions!.events).toHaveLength(2);
    const c = clock(plan, now);
    expect(c.toPlay(5)).toBeCloseTo(3, 5);
    expect(c.toPlan(3)).toBeCloseTo(5, 5);
    expect(c.toPlay(3)).toBeCloseTo(2, 5); // inside what is gone: the cut that closed over it
  });

  it('brings a removed sentence back where it was said', () => {
    const now = changed(plan, pack, [], no('removed:x'));
    expect(now.pieces.map((p) => [p.at, p.frames, p.start])).toEqual([[0, 60, 0], [60, 60, 300], [120, 30, 420], [150, 60, 600]]);
    expect(clock(plan, now).toPlay(4.5)).toBeCloseTo(5.5, 5);
    expect(clock(plan, now).toPlan(4.5)).toBeCloseTo(4, 5);
  });

  it('moves the edge of a piece and everything after it', () => {
    const now = changed(plan, pack, [change('cut:b', { edges: { src1: 12.5 } })], {});
    expect(now.pieces[1]).toMatchObject({ at: 60, frames: 75, start: 300, src1: 12.5 });
    expect(now.pieces[2].at).toBe(135);
    expect(now.layers[0].out0).toBeCloseTo(5, 5);
  });

  it('moves, places and takes off a card', () => {
    const at = changed(plan, pack, [change('graphic:l3', { time: 1, hold: 2 })], {});
    expect(at.layers[0]).toMatchObject({ out0: 1, out1: 3 });
    const right = changed(plan, pack, [change('graphic:l3', { place: 'bottom-right' })], {}).layers[0].box;
    expect(right[0]).toBeGreaterThan(0.6);
    expect(changed(plan, pack, [], no('graphic:l3')).layers).toEqual([]);
  });

  it('writes a caption again, takes one off and moves the line they stand on', () => {
    const now = changed(plan, pack, [change('caption:1', { text: 'nine ten' })], no('caption:2'));
    expect(now.captions!.events).toHaveLength(1);
    expect(now.captions!.events[0].spans.map((s) => s.text).join('').trim()).toBe('nine ten');
    const low = changed(plan, pack, [{ id: 'profile:captions', label: '', profile: { 'captions.position': 0.9 } } as unknown as Change], {});
    expect(low.captions!.events[0].spans[0].tags!.pos![1]).toBeCloseTo(1008, 5);
  });

  it('turns the camera, the effects and the music off', () => {
    expect(changed(plan, pack, [], no('move:1')).moves).toEqual([]);
    expect(changed({ ...plan, sound: { ...plan.sound, mix: 'mix_sfx.wav' } }, pack, [], no('sfx:1', 'sfx:2')).sound.mix).toBe('mix.wav');
    expect(changed(plan, pack, [], no('music:bed')).sound.mix).toBe('voice_bus.wav');
  });

  it('says what only the update makes', () => {
    expect(notShown(pack, plan, [], no('cut:b'))).toMatch(/music/);
    expect(notShown(pack, plan, [], no('sfx:1'))).toMatch(/hear/);
    expect(notShown(pack, plan, [change('graphic:l3', { params: { title: 'x' } })], {})).toMatch(/card/);
    expect(notShown(pack, plan, [], no('caption:1'))).toBeNull();
    expect(notShown(pack, plan, [], no('removed:x'))).toMatch(/exact cut points/);
    expect(notShown(pack, plan, [change('cut:a', { words: { out: ['w1'] } })], {})).toMatch(/exact cut points/);
    expect(notShown(pack, plan, [], no('cut:b'))).not.toMatch(/exact cut points/);
  });
});

describe('what a change brought back', () => {
  // piece b runs on for a second: 12-13 s of the recording has no time in the plan, which knows only its join at 4 s
  const now = changed(plan, pack, [change('cut:b', { edges: { src1: 13 } })], {});
  it('is played from its first frame when somebody stands on the join it opened', () => {
    expect(broughtIn(plan, now)).toEqual([{ at: 120, from: 120, n: 30 }]);
    const c = clock(plan, now);
    expect(c.toPlay(4)).toBeCloseTo(4, 5);
    expect(c.toPlay(4.001)).toBeCloseTo(5.001, 5); // the piece after it, picked in the list
    expect(clock(plan, plan).toPlay(4)).toBe(4);
  });
  it('has a place of its own, so the time runs on inside it', () => {
    const c = clock(plan, now);
    expect([4.2, 4.9].map((t) => [c.toPlan(t), c.into(t)!.toFixed(2)])).toEqual([[4, '0.20'], [4, '0.90']]);
    expect(c.into(3.9)).toBeNull();
    expect(c.into(5)).toBeNull();
    expect(c.toPlay(4, 0.5)).toBeCloseTo(4.5, 5);
  });
  it('is one stretch when both sides of a join and a sentence between them come back', () => {
    const all = changed(plan, pack, [change('cut:b', { edges: { src1: 13 } }), change('cut:c', { edges: { src0: 19 } })], no('removed:x'));
    expect(broughtIn(plan, all)).toEqual([{ at: 120, from: 120, n: 90 }]);
    expect(playsAt(all, 14.5)).toBeCloseTo(5.5, 5);
    expect(playsAt(all, 16)).toBeNull();
  });
});

// the same edit as the steps write it down now, whose captions and camera move can be moved in time
const lay: CaptionLay = {
  runtime: 6, restarts: [], pictures: [],
  cues: [{ src: 0, to: 1, w: [0, 1], words: [[0, 0.9, 'one'], [1, 1.9, 'two']] }, { src: 20, to: 20, w: [2, 2], words: [[4, 5.3, 'three']] }],
  left: [{ sid: 7, src0: 14, src1: 15, cues: [{ src: 14, to: 14.5, w: [3, 4], words: [[14, 14.4, 'said'], [14.5, 15, 'again']] }] }],
  rules: { min_s: 0.83, max_s: 7, max_cps: 28, gap_frames: 2, fps: 30, hold_s: 0.18, chain_s: 0.5, max_late_s: 0.25, flash: 15 },
  look: { max_chars: 32, lines: 1, case: 'as_spoken', word: false, still: false, lit: '#ffd34d', mark: null, text: '#ffffff' },
};
const line = (words: string[], lit: number, f0: number, f1: number): Letter => ({
  t0: (f0 - 0.2) / 30, t1: (f1 - 0.2) / 30, layer: 1, style: 'cap',
  spans: [{ text: '', tags: { pos: [960, 900] } }, ...words.flatMap((text, i) => [...(i ? [{ text: ' ' }] : []), { text, tags: { fill: i === lit ? '#ffd34d' : '#ffffff' } }])],
});
const laidLetters: Letters = { ...letters, events: [line(['one', 'two'], 0, 0, 30), line(['one', 'two'], 1, 30, 62), line(['three'], 0, 120, 164)], lay };
const push = { id: 'move:1', kind: 'push-in', t: 10, f0: 60, f1: 120, scale0: 1, scale1: 1.2, centre: [[0.5, 0.5], [0.5, 0.5]] as [number, number][], ease: 'linear', least: 15, room: [1, 2] as [number, number] };
const timedPlan: LivePlan = { ...plan, captions: laidLetters, camera: { moves: [push], blocked: [], asks: [] } };
const timedPack = {
  ...pack, out_fps: 30, cuts: pack.cuts.map((c) => ({ ...c, out0: c.f0 / 30, out1: c.f1 / 30 })),
  captions: pack.captions.map((c, k) => ({ ...c, src: [0, 20][k], word_t0: c.t0 })),
  moves: pack.moves!.map((m) => ({ ...m, kind: 'push-in', key: ['push-in', 'main', 10000], least: 0.5 })),
} as unknown as ReviewPack;
const on = (p: LivePlan, f: number) => p.captions!.events.filter((e) => onFrame(e, frameMs(f, 30))).map((e) => e.spans.map((x) => x.text).join('')).join('|');
const litOn = (p: LivePlan, f: number) => p.captions!.events.filter((e) => onFrame(e, frameMs(f, 30))).flatMap((e) => e.spans.filter((x) => x.tags?.fill === '#ffd34d').map((x) => x.text)).join('|');

describe('a part that was brought back', () => {
  const finished = { ...timedPlan, pieces: timedPlan.pieces.map((p, k) => ({ ...p, finished: `piece${k}` })), stand_ins: [{ id: 'matte', say: 'The clean cut-out of the person comes with the finished picture.', ready: true }] };
  it('has its own words as captions, in the look of the ones beside it', () => {
    const now = changed(timedPlan, timedPack, [], no('removed:x'));
    expect([119, 120, 134, 147, 148].map((f) => on(now, f))).toEqual(['', 'said again', 'said again', 'said again', '']);
    expect([125, 140].map((f) => litOn(now, f))).toEqual(['said', 'again']);
    expect(now.captions!.events.find((e) => onFrame(e, frameMs(125, 30)))!.spans[0].tags!.pos).toEqual([960, 900]);
    expect(on(now, 152)).toBe('three'); // the one after it follows its own words
  });
  it('keeps the view of the piece it joins, in the colours of its own scene', () => {
    const [shade, own] = [{ curves: [[0, 1], [0, 1], [0, 1]] }, { curves: [[0, 0.5], [0, 0.5], [0, 0.5]] }];
    // the part that comes back is 14 to 15 s of the recording: the colours of that scene, not of the piece beside it
    const now = changed({ ...timedPlan, shades: [[60, 120, shade]], scenes: { colours: [shade, own], spans: [[300, 360, 0], [420, 435, 1]] } }, timedPack, [], no('removed:x'));
    for (const f of [120, 135, 149]) moveAt(now.moves, f).forEach((v, i) => expect(v).toBeCloseTo(moveAt(timedPlan.moves, 119)[i], 9));
    expect(moveAt(now.moves, 150)).toEqual([0, 0, 1]);
    expect(now.shades).toEqual([[60, 120, shade], [120, 135, own]]);
    // pulled out at its end, a piece goes on into the colours that come there
    const longer = changed({ ...timedPlan, scenes: { colours: [own], spans: [[360, 390, 0]] } }, timedPack, [change('cut:b', { edges: { src1: 14 } })], {});
    expect(longer.shades).toEqual([[120, 150, own]]);
    // pulled out at its start, a piece keeps the view it starts on
    const early = changed(timedPlan, timedPack, [change('cut:b', { edges: { src0: 9 } })], {});
    expect(moveAt(early.moves, 60)).toEqual(moveAt(timedPlan.moves, 60));
  });
  it('pauses a crossing camera move at the join and resumes on the next planned frame', () => {
    for (const ease of ['linear', 'ease-in', 'ease-out', 'ease-in-out']) {
      for (const n of [1, 12, 30, 43, 90]) {
        const move: LiveMove = { ...plan.moves[0], f0: 90, f1: 150, s1: 1.12, c1: [0.54, 0.46], ease };
        const removed = [{ ...pack.removed[0], src1: 14 + n / 30 }];
        const now = changed({ ...plan, moves: [move] }, { ...pack, removed }, [], no('removed:x'));
        for (let f = 90; f < 150 + n; f++) {
          const original = f < 120 ? f : Math.max(119, f - n);
          expect(moveAt(now.moves, f)).toEqual(moveAt([move], original));
        }
      }
    }
  });
  it('holds the framing of a move timed before the sentence came back, then resumes it', () => {
    for (const ease of ['linear', 'ease-in', 'ease-out', 'ease-in-out']) {
      const move = { ...push, f0: 91, f1: 151, scale1: 1.12, ease };
      const p = { ...timedPlan, camera: { moves: [move], blocked: [], asks: [] } };
      for (const n of [1, 12, 30, 43, 90]) {
        const removed = [{ ...pack.removed[0], src1: 14 + n / 30 }];
        const review = { ...timedPack, removed, moves: [{ ...timedPack.moves![0], out0: 91 / 30, out1: 151 / 30 }] };
        for (const fields of [{ time: 3 }, { hold: 2.2 }, { time: 3, hold: 1.9 }]) {
          const hand = [{ ...change(move.id, fields), asked: 10 }];
          const before = changed(p, review, hand, {});
          const now = changed(p, review, inOrder([], hand, no('removed:x'), { 'removed:x': 20 }), {});
          for (let f = 90; f < now.frames; f++) {
            const original = f < 120 ? f : Math.max(119, f - n);
            expect(moveAt(now.moves, f)).toEqual(moveAt(before.moves, original));
          }
        }
      }
    }
  });
  it('pauses a pending zoom when either edge brings a sentence back', () => {
    for (const ease of ['linear', 'ease-in', 'ease-out', 'ease-in-out']) {
      const move = { ...push, f0: 91, f1: 151, scale1: 1.12, ease };
      const p = { ...timedPlan, camera: { moves: [move], blocked: [], asks: [] } };
      const review = { ...timedPack, moves: [{ ...timedPack.moves![0], out0: 91 / 30, out1: 151 / 30 }] };
      const hand = { ...change(move.id, { time: 3 }), asked: 10 };
      const before = changed(p, review, [hand], {});
      for (const n of [1, 12, 30, 43, 90]) {
        for (const edge of [change('cut:b', { edges: { src1: 12 + n / 30 } }), change('cut:c', { edges: { src0: 20 - n / 30 } })]) {
          const now = changed(p, review, inOrder([], [hand, { ...edge, asked: 20 }], {}, {}), {});
          const [back] = broughtIn(p, now);
          const join = edge.id === 'cut:b' ? 119 : 120;
          for (let f = 120; f < 120 + back.n; f++) expect(moveAt(now.moves, f)).toEqual(moveAt(before.moves, join));
          expect(moveAt(now.moves, 120 + back.n)).toEqual(moveAt(before.moves, 120));
        }
      }
    }
  });
  it('does not date the start of a move from a later chat change to its framing', () => {
    const move = { ...change(push.id, { time: 3 }), asked: 10 };
    const chat = { ...change(push.id, { params: { scale: 1.12 } }), asked: 30 };
    const choices = inOrder([chat], [move], no('removed:x'), { 'removed:x': 20 });
    const now = changed(timedPlan, timedPack, choices, {});
    expect(moveAt(now.moves, 149)).toEqual(moveAt(now.moves, 119));
  });
  it('keeps a new duration across an earlier restore when another sentence comes back later', () => {
    const move = { ...push, f0: 30, f1: 90, scale1: 1.12, ease: 'ease-in-out' };
    const p = { ...timedPlan, camera: { moves: [move], blocked: [], asks: [] } };
    for (const hold of [undefined, 2, 2.2, 2.5, 3, 5]) for (const n of [12, 24, 30, 43, 60]) {
      const hand = [{ ...change(move.id, hold ? { hold } : { time: 0.9 }), asked: 20 }];
      const first = { ...pack.removed[0], id: 'removed:y', src0: 4, src1: 4 + n / 30 };
      const review = { ...timedPack, removed: [first, ...pack.removed], moves: [{ ...timedPack.moves![0], out0: 1, out1: 3 }] };
      const restore = (...ids: string[]) => changed(p, review, inOrder([], hand, no(...ids), { 'removed:y': 10, 'removed:x': 30 }), {});
      const before = restore(first.id);
      const now = restore(first.id, 'removed:x');
      const end = hold ? 30 + 30 * hold : 87;
      expect(before.moves[0].f1).toBe(end);
      const crosses = 120 + n < end;
      expect(now.moves[0].f1).toBe(end + (crosses ? 30 : 0));
      for (let f = 30; f < now.moves[0].f1; f++) {
        const was = f < 120 + n ? f : Math.max(119 + n, f - 30);
        expect(moveAt(now.moves, f)).toEqual(moveAt(before.moves, was));
      }
    }
  });
  it('keeps the timing of a move placed by hand across the restored part', () => {
    const now = changed(timedPlan, timedPack, [change('move:1', { time: 3, hold: 2.5 })], no('removed:x'));
    expect(moveAt(now.moves, 120)[2]).toBeGreaterThan(moveAt(now.moves, 149)[2]);
  });
  it('does not extend a zoom nudged clear of the join before the sentence came back', () => {
    const move = { ...push, f0: 61, f1: 121, scale1: 1.12 };
    const p = { ...timedPlan, camera: { moves: [move], blocked: [], asks: [] } };
    const review = { ...timedPack, moves: [{ ...timedPack.moves![0], out0: 61 / 30, out1: 121 / 30 }] };
    const hand = [{ ...change(move.id, { time: 2 }), asked: 10 }];
    const now = changed(p, review, inOrder([], hand, no('removed:x'), { 'removed:x': 20 }), {});
    expect(moveAt(now.moves, 119)).toEqual(moveAt(changed(p, review, hand, {}).moves, 119));
    expect(moveAt(now.moves, 150)).toEqual([0, 0, 1]);
  });
  it('keeps the space a second pending move made for the crossing zoom', () => {
    const moves = [{ ...push, id: 'move:2', t: 0, f0: 0, f1: 60 }, push];
    const p = { ...timedPlan, camera: { moves, blocked: [], asks: [] } };
    const review = { ...timedPack, moves: moves.map((m) => ({ ...timedPack.moves![0], id: m.id, key: [m.kind, 'main', m.t * 1000], out0: m.f0 / 30, out1: m.f1 / 30 })) };
    const hand = [{ ...change('move:1', { time: 0 }), asked: 10 }, { ...change('move:2', { time: 3 }), asked: 20 }];
    const before = changed(p, review, hand, {});
    const now = changed(p, review, inOrder([], hand, no('removed:x'), { 'removed:x': 30 }), {});
    expect(moveAt(before.moves, 119)[2]).toBeLessThan(1);
    expect(moveAt(now.moves, 140)).toEqual(moveAt(before.moves, 119));
  });
  it('still pauses a crossing zoom when a saved restore has no timestamp or only the framing changed later', () => {
    const move = { ...push, f0: 91, f1: 151, scale1: 1.12, ease: 'ease-in-out' };
    const p = { ...timedPlan, camera: { moves: [move], blocked: [], asks: [] } };
    const review = { ...timedPack, moves: [{ ...timedPack.moves![0], out0: 91 / 30, out1: 151 / 30 }] };
    const hand = { ...change(move.id, { time: 3, params: { scale: 1.15 } }), asked: 30, earlier: { time: 10 } };
    const votes = no('removed:x');
    const after = (at: number) => changed(p, review, inOrder([], [hand], votes, { 'removed:x': at }), {});
    for (const now of [changed(p, review, [hand], votes), after(20)]) {
      expect(moveAt(now.moves, 149)).toEqual(moveAt(now.moves, 119));
    }
    expect(moveAt(after(5).moves, 149)[2]).toBeLessThan(moveAt(after(5).moves, 119)[2]);
  });
  it('says which part of the look comes with the update', () => {
    const now = changed(finished, timedPack, [], no('removed:x'));
    expect(notShown(timedPack, finished, [], no('removed:x'), now)).toMatch(/clean cut-out of the person comes with the update\./);
    for (const [id, what] of [['skin', 'The skin retouch'], ['bokeh', 'The background blur']]) {
      const other = { ...finished, stand_ins: [{ id, say: `${what} comes with the finished picture.`, ready: true }] };
      expect(notShown(timedPack, other, [], no('removed:x'), now)).toContain(`${what} comes with the update.`);
    }
    expect(notShown(timedPack, finished, [], {}, changed(finished, timedPack, [], {}))).toBeNull();
  });
});

describe('a video that opens on a line of its body', () => {
  const opening = piece(0, 20);
  const opened = { ...timedPlan, pieces: [opening, { ...piece(60, 0) }, { ...piece(120, 10) }, { ...piece(180, 20) }], frames: 240 } as LivePlan;
  const cuts = [{ ...cut('cut:o', 0, 20), cold_open: true, sids: [9] }, { ...cut('cut:a', 60, 0), sids: [1] }, { ...cut('cut:b', 120, 10), sids: [2] }, { ...cut('cut:c', 180, 20), sids: [9] }];
  const review = { ...timedPack, cuts } as unknown as ReviewPack;
  const sources = (votes: object) => changed(opened, review, [], votes as never).pieces.map((p) => p.src0);
  it('gets a sentence back in its body, never before the opening', () => expect(sources(no('removed:x'))).toEqual([20, 0, 10, 14, 20]));
  it('opens on nothing that is out, and says that another line can come', () => {
    expect(sources(no('cut:c'))).toEqual([0, 10]);
    expect(changed(opened, review, [], no('cut:c')).later).toContain('The line the video opens on is chosen again with the update.');
    expect(sources(no('cut:o'))).toEqual([20, 0, 10, 20]); // the copy is steered by its own decision
  });
});

describe('a cut under the camera', () => {
  it('says that the camera is planned again', () => {
    expect(changed(timedPlan, timedPack, [], no('cut:a')).later).toContain('The camera is planned again for the new cut with the update.');
    expect(changed(timedPlan, timedPack, [change('caption:1', { text: 'x' })], {}).later).toBeUndefined();
  });
  const camera = (moves: object[], more = {}) => ({ ...timedPlan, moves: [], camera: { moves, blocked: [], asks: [], ...more } }) as unknown as LivePlan;
  it('says so when a slow camera path or a move that evens out a cut is changed', () => {
    const flow = { ...timedPack, moves: [{ ...timedPack.moves![0], flow: true }] } as unknown as ReviewPack;
    expect(changed(timedPlan, flow, [], no(flow.moves![0].id)).later).toContain('The slow camera path is planned again with the update.');
    expect(changed(timedPlan, timedPack, [], no(flow.moves![0].id)).later).not.toContain('The slow camera path is planned again with the update.');
    const id = timedPack.moves![0].id;
    const made = ['This camera move evens out a cut: the update decides where it goes.'];
    expect(changed(camera([]), timedPack, [], no(id)).later).toEqual(made);
    expect(changed(camera([]), timedPack, [change(id, { hold: 1 })], {}).later).toEqual(made);
    expect(changed(timedPlan, timedPack, [change(id, { hold: 1 })], {}).later).toBeUndefined();
  });
  it('says so when a close-up loses the clear step beside it', () => {
    const close = { ...push, id: 'move:2', kind: 'cut-in', t: 20, f0: 120, f1: 160, scale0: 1.3, scale1: 1.3, ease: 'hold', close: true };
    const id = timedPack.moves![0].id;
    const beside = camera([{ ...push, scale0: 1.2, scale1: 1.2, ease: 'hold', f0: 80, f1: 110 }, close], { close_step: 0.2 });
    expect(changed(beside, timedPack, [change(id, { hold: 1 })], {}).later ?? []).not.toContain('The close-up beside this move can still change with the update.');
    expect(changed(beside, timedPack, [change(id, { time: 3 })], {}).later).toContain('The close-up beside this move can still change with the update.');
  });
  it('says so too when the close-up itself is evened out for want of that step', () => {
    const close = { ...push, id: 'move:2', kind: 'punch-in', t: 20, f0: 120, f1: 180, scale0: 1.3, scale1: 1.3, ease: 'hold', close: true };
    const beside = camera([{ ...push, f1: 100 }, close], { close_step: 0.12, min_step: 0.12, slow: 0.013, cuts: [[120, false, 4, 6]] });
    const now = changed(beside, timedPack, [change(timedPack.moves![0].id, { params: { scale: 1.35 }, time: 3 })], {});
    expect(moveAt(now.moves, 150)).toEqual([0, 0, 1]);
    expect(now.later).toContain('The close-up beside this move can still change with the update.');
  });
  it('says so when a cut beside a move gets a step that is softened, and only then', () => {
    const soft = 'The cut beside this camera move can still be softened with the update.';
    const id = timedPack.moves![0].id;
    const scale = (to: number) => changed(timedPlan, timedPack, [change(id, { params: { scale: to } })], {}).later ?? [];
    expect(scale(1.3)).not.toContain(soft); // a clear step at 120, before and after
    expect(scale(1.03)).toContain(soft);
  });
  it('says that the place of a changed caption is chosen again, where the step looks for a free one', () => {
    const auto = { ...timedPlan, captions: { ...laidLetters, lay: { ...lay, look: { ...lay.look, place: 'auto' } } } } as LivePlan;
    const place = ['Where the changed captions stand in the picture is chosen again with the update.'];
    expect(changed(auto, timedPack, [change('caption:1', { text: 'one more' })], {}).later).toEqual(place);
    expect(changed(timedPlan, timedPack, [change('caption:1', { text: 'one more' })], {}).later).toBeUndefined();
  });
  it('fits a text in any letters it has the widths of, and says so where it has not', () => {
    const wide = { room: 100, each: Object.fromEntries([...'abc яжы’'].map((c) => [c, 20])), other: 50 };
    const fitted = { ...timedPlan, captions: { ...laidLetters, lay: { ...lay, look: { ...lay.look, wide } } } } as LivePlan;
    const say = (text: string) => { const now = changed(fitted, timedPack, [change('caption:1', { text })], {}); return [now.captions!.events[0].spans[0].tags!.fscx, now.later]; };
    expect(say('яжы’ яжы’')).toEqual([55, undefined]);
    expect(say('中中中')).toEqual([66, undefined]);
    expect(say('नमस्ते')[1]).toEqual(['How large the new text is set is chosen with the update.']);
  });
  it('says that a part that comes back can have large words, in an edit that has some', () => {
    for (const some of [{ large: [{ w0: 2, w1: 2, f0: 120, f1: 150 }] }, { large_on: true }]) { // some already, or switched on
      const large = { ...timedPlan, captions: { ...laidLetters, lay: { ...lay, ...some } } } as LivePlan;
      expect(changed(large, timedPack, [], no('removed:x')).later).toContain('If the part that came back has large words, they are drawn with the update.');
    }
    expect(changed(timedPlan, timedPack, [], no('removed:x')).later ?? []).not.toContain('If the part that came back has large words, they are drawn with the update.');
  });
  it('says so when only the update can break a new text into two rows', () => {
    const rows = { ...timedPlan, captions: { ...laidLetters, lay: { ...lay, look: { ...lay.look, lines: 2, max_chars: 12 } } } } as LivePlan;
    expect(changed(rows, timedPack, [change('caption:1', { text: 'one two three four' })], {}).later).toEqual(['Where the new text breaks into two rows is set with the update.']);
    expect(changed(rows, timedPack, [change('caption:1', { text: 'one' })], {}).later).toBeUndefined();
  });
  it('says so when a sentence comes back only in part, or beside a very short one', () => {
    const many = 'The captions around this change are set again with the update.';
    const some = [{ sid: 7, src0: 14, src1: 15, cues: [{ src: 14, to: 14.9, w: [3, 5] as [number, number], words: [[14, 14.4, 'said'], [14.5, 14.8, 'it'], [15.1, 15.4, 'again']] as [number, number, string][] }] }];
    const back = (left: typeof some) => changed({ ...timedPlan, captions: { ...laidLetters, lay: { ...lay, left } } } as LivePlan, timedPack, [], no('removed:x')).later ?? [];
    expect(back(some)).toContain(many); // its last word is not in the part that comes back
    expect(back(lay.left as typeof some)).not.toContain(many);
    const short = [{ ...some[0], cues: [{ ...some[0].cues[0], words: [[14.9, 14.98, 'no']] as [number, number, string][] }] }];
    expect(back(short)).toContain(many); // the next one starts a few frames later
  });
  it('says that captions come later where the edit does not have their data', () => {
    expect(changed({ ...plan, moves: [] }, pack, [], no('removed:x')).later).toEqual(['The captions of the part that came back are added with the update.']);
  });
});

describe('a caption or a camera move at another time', () => {
  const cases = (name: string) => JSON.parse(readFileSync(join(process.cwd(), `../tests/fixtures/${name}.json`), 'utf8')).cases;
  it('goes where the update puts it, on every case both run', () => {
    for (const c of cases('put_cues')) {
      const fs = c.cues.map((x: [number, number]) => [...x]);
      expect(putCues(fs, c.asked, c.end, c.gap, c.flash), c.why).toEqual(c.changed);
      expect(fs, c.why).toEqual(c.to);
    }
    for (const c of cases('put_moves')) expect(fitSpan(c.at, c.long, c.taken, c.frames, c.least), JSON.stringify(c)).toEqual(c.to);
  });
  it('is drawn there at once', () => {
    const now = changed(timedPlan, timedPack, [change('caption:2', { time: 2.5, hold: 1 })], {});
    expect([74, 75, 104, 105, 120].map((f) => on(now, f))).toEqual(['', 'three', 'three', '', '']);
    // earlier than the one before it ends: that one gives way
    const early = changed(timedPlan, timedPack, [change('caption:2', { time: 1 })], {});
    expect([27, 28, 30, 73, 74].map((f) => on(early, f))).toEqual(['one two', '', 'three', 'three', '']);
    const cam = changed(timedPlan, timedPack, [change('move:1', { time: 4, hold: 1.5 })], {});
    expect(cam.moves).toMatchObject([{ f0: 120, f1: 165, s1: 1.2 }, { f0: 165, f1: 180, s0: 1.2, s1: 1.2, ease: 'hold' }]);
    expect(moveAt(cam.moves, 60)).toEqual([0, 0, 1]);
    // on a cut that changed too, it is where that moment plays now
    const both = changed(timedPlan, timedPack, [change('move:1', { time: 4 })], no('cut:a'));
    expect(both.moves[0]).toMatchObject({ f0: 60, f1: 120 });
  });
  it('is on the picture with its words also where none of them is said', () => {
    const now = changed(timedPlan, timedPack, [change('caption:2', { time: 2.5, hold: 0.5 })], {});
    expect([on(now, 80), litOn(now, 80)]).toEqual(['three', '']);
  });
  it('is not mixed up with the captions of a piece that goes out at the same time', () => {
    const now = changed(timedPlan, timedPack, [change('caption:2', { time: 3 })], no('cut:a'));
    expect([1, 29, 30, 73, 74, 119].map((f) => on(now, f))).toEqual(['', '', 'three', 'three', '', '']);
  });
  it('makes the slow camera path give way, and stops at another move', () => {
    const slow = (n: string, f0: number, f1: number, more: object) => ({ ...push, id: `move:${n}`, t: f0 / 30, f0, f1, least: undefined, ...more });
    const camera = { moves: [slow('a', 0, 30, { least: 15 }), slow('b', 60, 90, { flow: true }), slow('c', 90, 120, { flow: true }), slow('d', 150, 180, { least: 15 })], blocked: [], asks: [] };
    const p = { ...timedPlan, camera, moves: camera.moves.map((m) => ({ ...plan.moves[0], f0: m.f0, f1: m.f1 })) } as LivePlan;
    const m = (id: string, out0: number, out1: number, more = {}) => ({ id, rev: '1', kind: 'push-in', key: ['push-in', 'main', out0 * 1000], out0, out1, ...more });
    const pk = { ...timedPack, moves: [m('move:a', 0, 1, { least: 0.5 }), m('move:b', 2, 3, { flow: true }), m('move:c', 3, 4, { flow: true }), m('move:d', 5, 6, { least: 0.5 })] } as unknown as ReviewPack;
    const now = changed(p, pk, [change('move:a', { time: 3.5, hold: 5 })], {});
    expect(now.moves.map((x) => [x.of, x.f0, x.f1])).toEqual([['move:a', 105, 150], ['move:d', 150, 180]]);
    expect(lands(pk, p, 'move:a', { t0: 4.5, t1: 5.5 }, true, [])).toEqual({ t0: 4, t1: 5 }); // all of it, before the next one
    expect(lands(timedPack, timedPlan, 'caption:1', { t0: 0, t1: 5 }, false, []).t1).toBeCloseTo((164 - 15 - 2) / 30, 5);
    // a move that is moved away itself leaves its place free
    expect(lands(pk, p, 'move:a', { t0: 5, t1: 6 }, true, [change('move:d', { time: 3 })])).toEqual({ t0: 5, t1: 6 });
  });
  it('never lands on a screen recording, and keeps to the scale there is room for', () => {
    const p = { ...timedPlan, camera: { ...timedPlan.camera!, blocked: [[120, 180]] as [number, number][] } };
    expect(changed(p, timedPack, [change('move:1', { time: 4.5 })], {}).moves[0]).toMatchObject({ f0: 79, f1: 120 }); // as short as it stays smooth
    const wide = changed(p, timedPack, [change('move:1', { params: { scale: 2.9 } })], {});
    expect(wide.moves[0].s1).toBe(2);
  });
  it('keeps the lit word with the voice', () => {
    const said: [number, number][] = [[30, 44], [45, 59], [60, 89]];
    expect(litSteps(said, 15, 75, true).steps).toEqual([[-1, 15, 30], [0, 30, 45], [1, 45, 60], [2, 60, 75]]);
    expect(litSteps(said, 50, 110, true).steps).toEqual([[1, 50, 60], [2, 60, 110]]);
    expect(litSteps(said, 100, 130, true).steps).toEqual([[2, 100, 130]]);
    expect(litSteps(said, 5, 25, true).steps).toEqual([[-1, 5, 25]]); // gone before its first word, and still drawn
    expect(wordSteps(said, 5, 25)).toEqual([[0, 5, 23], [1, 23, 24], [2, 24, 25]]);
  });
  it('is one change with its words or its framing, saved and read again', () => {
    const d = { id: 'caption:ad30f9b8c7', rev: '12345678', t: 1, stage: 'captions' };
    let all = withPart([], d, 'rest', { text: 'Hello.' }, 'Caption “Hello.”');
    all = withPart(all, d, 'time', { time: 2 }, 'Caption starts at 0:02.00');
    expect(all).toMatchObject([{ fb: { text: 'Hello.', time: 2 }, label: 'Caption “Hello.” · Caption starts at 0:02.00' }]);
    const back = changesFrom(withChanges(toFeedback(emptyFeedback()), all));
    expect(back[0].fb).toEqual({ text: 'Hello.', time: 2 });
    expect(withPart(back, d, 'rest', null, '')).toMatchObject([{ fb: { time: 2 }, label: 'Caption starts at 0:02.00' }]);
    expect(withPart(withPart(back, d, 'time', null, ''), d, 'rest', null, '')).toEqual([]);
  });
});

describe('what the player gets', () => {
  it('has every piece on its frame, both sides of a dissolve, and the layers in their order', () => {
    const board = liveBoard(plan, urls);
    expect(board.shots.map((s) => [s.at, s.dur])).toEqual([[0, 2], [2, 2], [4, 2]]);
    expect(board.shots[1].picture).toMatchObject({ kind: 'video', source: 'main', from: 10 });
    expect(board.inserts!.map((i) => Math.round(i.at * 30))).toEqual([117, 120, 135]);
    expect(board.inserts![0].draw!.opacity!(117 / 30)).toBeCloseTo(1 / 7, 5);
    expect(board.shots[1].draw!.transform!(119 / 30)).toMatch(/scale\(1\.2/);
  });
  it('fades a layer inside its own time', () => {
    const l = { out0: 1, out1: 3, fade: { in: 0.5, out: 0.5 } };
    expect([1, 1.25, 2, 2.75, 3].map((t) => fadeAt(l, t))).toEqual([0, 0.5, 1, 0.5, 0]);
  });
});

describe('the captions on the picture', () => {
  it('are on the frames the film has them, in the font size libass takes', () => {
    expect(frameMs(1, 30000 / 1001)).toBe(33);
    expect([onFrame({ t0: 1, t1: 2 }, 999), onFrame({ t0: 1, t1: 2 }, 1000), onFrame({ t0: 1, t1: 2 }, 2000)]).toEqual([false, true, false]);
    expect(measure(60, [1000, 900, 300])).toEqual({ px: 50, down: 15 });
  });
  it('draw the words where the cue says, and nothing after it', () => {
    const stage = document.createElement('div');
    const on = mountLetters(stage, letters, 30, (f) => f);
    on.draw(1);
    expect(stage.textContent).toBe('one two');
    expect(stage.querySelector('g')!.getAttribute('transform')).toContain('translate(960 900)');
    on.draw(3);
    expect(stage.textContent).toBe('');
    on.destroy();
    expect(stage.children).toHaveLength(0);
  });
});

describe('the tracks', () => {
  it('have a row for every kind', () => {
    expect((['cut', 'removed', 'move', 'caption', 'graphic', 'sound', 'broll'] as const).map((kind) => trackOf({ kind: kind as never }))).toEqual(['Cuts', 'Cuts', 'Camera', 'Type', 'Scenes', 'Sound', 'Pictures']);
  });
  it('hold on to words, cuts and beats', () => {
    const points = holds(pack, { words: [[0.52, 0.9, 'hey']] } as never, [1.5]);
    expect(points).toEqual([0, 0.52, 0.9, 1.5, 2, 4, 6]);
    expect(snapTo(1.45, points, 0.1)).toBe(1.5);
    expect(snapTo(1.2, points, 0.1)).toBe(1.2);
    const from = { t0: 0.2, t1: 1.2 };
    expect(dragged(from, 'move', 0.35, points, 0.1, 6)).toEqual({ t0: 0.52, t1: 1.52 });
    expect(dragged(from, 'end', -5, points, 0.1, 6)).toEqual({ t0: 0.2, t1: 0.7 });
    expect(dragged(from, 'move', 99, points, 0, 6)).toEqual({ t0: 5, t1: 6 });
  });
  it('show a layer where the change puts it', () => {
    const d = { id: 'graphic:l3', t0: 4.5, t1: 5.5 };
    expect(placeNow(d, [change('graphic:l3', { time: 1 })])).toEqual({ t0: 1, t1: 2 });
    expect(placeNow({ ...d, id: 'move:1' }, [change('move:1', { time: 1, hold: 2 })])).toEqual({ t0: 1, t1: 3 });
    expect(placeNow({ ...d, id: 'music:bed' }, [change('music:bed', { time: 1 })])).toEqual({ t0: 4.5, t1: 5.5 });
    expect([timed('move:1', timedPack), timed('move:1', pack), timed('caption:1', timedPack), timed('caption:1', pack), timed('graphic:l3', pack)]).toEqual([true, false, true, false, true]);
  });
});

describe('a change asked for in the chat', () => {
  const read = [{ decision: { id: 'graphic:4a7c19e2b0', action: 'reject' }, say: 'Remove the card', t: 1 }] as unknown as Waiting['changes'];
  const said = (state: Waiting['state']): Waiting => ({ id: 'w1', kind: 'chat', say: 'remove this', state, why: null, result: null, changes: read });
  it('is on the picture from the moment it is read until its step has run', async () => {
    let next: LiveAnswer = { ...plan, waiting: [] };
    const live = new LiveEdit(async () => next, () => {});
    await live.refresh();
    live.heard(said('waiting'));
    expect(live.held).toMatchObject([{ id: 'graphic:4a7c19e2b0', action: 'reject' }]);
    next = { ...plan, waiting: [said('waiting')] };
    await live.refresh();
    expect(live.held).toHaveLength(1);
    live.keepSaid(read, 'm2'); // the run has it, the step that draws it has not run
    next = { ...plan, rev: 'r2', waiting: [said('applied')] };
    await live.refresh();
    expect(live.held).toHaveLength(1);
    next = { ...plan, rev: 'r3', stamps: { ...plan.stamps, graphics: 'g2' }, waiting: [said('applied')] };
    await live.refresh();
    expect(live.held).toEqual([]);
  });
  it('goes from the picture when it is undone, or when the run could not take it', async () => {
    let next: LiveAnswer = { ...plan, waiting: [said('waiting')] };
    const live = new LiveEdit(async () => next, () => {});
    await live.refresh();
    expect(live.held).toHaveLength(1);
    next = { ...plan, waiting: [{ ...said('refused'), why: 'It is gone.' }] };
    await live.refresh();
    expect(live.held).toEqual([]);
    live.keepSaid(read, 'm2');
    live.drop('m4');
    expect(live.held).toHaveLength(1);
    live.drop('m2');
    expect(live.held).toEqual([]);
  });
  it('turns the music or the effects off at once, and says of every other wish that it comes with the update', () => {
    const wish = (profile: Record<string, unknown>) => fromDirection({ changes: [{ profile, say: 'x', stage: 'audio', t: 0 }] } as never);
    const hear = (c: Change[], mix = 'mix.wav') => changed({ ...plan, sound: { ...plan.sound, mix } }, pack, c, {}).sound.mix;
    const [quiet, plain] = [wish({ 'sound.music': 'none' }), wish({ 'sound.sfx': 'off' })];
    expect([hear(quiet), hear(plain, 'mix_sfx.wav')]).toEqual(['voice_bus.wav', 'mix.wav']);
    expect([notShown(pack, plan, quiet, {}), notShown(pack, plan, plain, {})]).toEqual([null, null]);
    // a room tone that stays: the mix without the music is not there yet
    const room = { ...pack, sound: [...pack.sound!, { id: 'ambience:room', rev: '1' }] } as ReviewPack;
    expect(changed(plan, room, quiet, {}).sound.mix).toBe('mix.wav');
    expect(notShown(room, plan, quiet, {})).toMatch(/hear this change after the update/);
    for (const profile of [{ 'captions.size': 0.05 }, { 'cut.max_pause': 0.4 }, { 'sound.music': 'pack' }, { 'sound.music_under_db': 21 }]) expect(notShown(pack, plan, wish(profile), {})).toMatch(/after the update/);
    // the effects stay in the edit, and the voice alone plays here
    expect(notShown(pack, { ...plan, sound: { ...plan.sound, mix: 'mix_sfx.wav' } }, quiet, {})).toMatch(/hear this change after the update/);
    const line = wish({ 'captions.position': 0.2 });
    expect([notShown(pack, plan, line, {}), notShown(pack, { ...plan, captions: null }, line, {})]).toEqual([null, 'This change shows after the update.']);
    expect(notShown({ ...pack, sound: [] }, plan, quiet, {})).toMatch(/after the update/);
  });
  it('says so for what nothing on the picture stands for, whoever asked', async () => {
    const other = fromDirection({ changes: [{ say: 'Script line 2: use take 1', stage: 'cut', t: null }] } as never);
    expect(other).toMatchObject([{ id: 'chat:Script line 2: use take 1', stage: 'cut' }]);
    for (const c of [...other, change('chapter:1', { title: 'New' }), { id: 'cold_open:1', label: '', action: 'reject' as const }, change('layout:1', {}), change('overlay:camoverlay:1', { params: { shape: 'circle' } })]) expect(notShown(pack, plan, [c], {})).toMatch(/after the update/);
    expect(notShown(pack, plan, [{ id: 'note:1:0', label: 'look here' }, change('overlay:camoverlay:1', { params: { corner: 'top-left' } })], {})).toBeNull();
    let next: LiveAnswer = { ...plan, waiting: [] };
    const live = new LiveEdit(async () => next, () => {});
    await live.refresh();
    live.keep(other);
    next = { ...plan, rev: 'r2', stamps: { ...plan.stamps, audio: 'a2' }, waiting: [] };
    await live.refresh();
    expect(live.held).toHaveLength(1);
    next = { ...plan, rev: 'r3', stamps: { ...plan.stamps, cut: 'c2' }, waiting: [] }; // the step it starts at has run
    await live.refresh();
    expect(live.held).toEqual([]);
  });
  it('adds to what was changed before, unless it is a no', () => {
    const [a, b, no2] = [change('caption:1', { text: 'x' }), change('caption:1', { time: 1 }), { id: 'caption:1', label: '', action: 'reject' as const }];
    expect(layered([a], [b])).toMatchObject([{ fb: { text: 'x', time: 1 } }]);
    expect(layered([a], [no2])).toEqual([no2]);
  });
  it('adds up words, edges and framings key by key, as the edit does', () => {
    const cutTo = (fb: object) => change('cut:a', fb);
    const two = layered([cutTo({ words: { out: ['w1'], back: ['w9'] }, edges: { src0: 1 } })], [cutTo({ words: { out: ['w2', 'w9'], back: ['w1'] }, edges: { src1: 3 } })]);
    expect(two[0].fb).toEqual({ words: { out: ['w2', 'w9'], back: ['w1'] }, edges: { src0: 1, src1: 3 } });
    expect(layered([cutTo({ words: { out: ['w1'] } })], [cutTo({ words: { out: ['w2'] } })])[0].fb).toEqual({ words: { out: ['w1', 'w2'] } });
    expect(layered([change('move:1', { params: { scale: 2 } })], [change('move:1', { params: { centre: [0, 0] } })])[0].fb).toEqual({ params: { scale: 2, centre: [0, 0] } });
  });
  it('shows what was asked last, by hand or in the chat', () => {
    const text = { ...change('caption:1', { text: 'by hand' }), asked: 10 };
    const gone = { id: 'caption:1', label: '', action: 'reject' as const, asked: 20 };
    expect(inOrder([gone], [text], {}, {})).toMatchObject([{ action: 'reject' }]);
    expect(inOrder([{ ...gone, asked: 5 }], [text], {}, {})).toMatchObject([{ fb: { text: 'by hand' } }]);
    // the "no" of the list counts from when it was given, too
    const said = { ...change('caption:1', { text: 'from the chat' }), asked: 20 };
    expect(inOrder([said], [], { 'caption:1': { action: 'reject' } }, { 'caption:1': 10 })[0].fb).toEqual({ text: 'from the chat' });
    expect(inOrder([said], [], { 'caption:1': { action: 'reject' } }, { 'caption:1': 30 })[0].action).toBe('reject');
    expect(on(changed(timedPlan, timedPack, inOrder([gone], [text], {}, {}), {}), 5)).toBe('');
  });
  it('keeps the first of two messages about one thing when the second is undone', async () => {
    const live = new LiveEdit(async () => ({ ...plan, waiting: [] }), () => {});
    await live.refresh();
    live.keep([change('cut:a', { words: { out: ['w1'] } })], 'm1');
    live.keep([change('cut:a', { words: { out: ['w2'] } })], 'm2');
    expect(live.held[0].fb).toEqual({ words: { out: ['w1', 'w2'] } });
    live.drop('m2');
    expect(live.held[0].fb).toEqual({ words: { out: ['w1'] } });
  });
});

describe('see-through layers in a browser that cannot play them', () => {
  it('stand still, and the others go on', () => {
    const card = { ...plan.layers[0], clear: 'picture.png' };
    const clip = { ...plan.layers[0], id: 'broll-0', file: '000.mp4' };
    const still = withStills({ ...plan, layers: [card, clip, { ...card, id: 'late', clear: '' }] });
    const drawn = liveBoard(still, urls).inserts!.filter((i) => i.draw?.fit === 'fill');
    expect(drawn.map((i) => i.picture)).toEqual([{ kind: 'video', source: 'broll-0', from: 0 }, { kind: 'still', url: 'g/picture.png' }]);
    expect(withStills(plan)).toBe(plan);
  });
});

describe('a change a run has not picked up yet', () => {
  const waits = (state: Waiting['state'], why: string | null = null): Waiting => ({ id: 'w1', kind: 'review', say: '', state, why, result: null });
  it('stays on the picture until the step that draws it has run again', async () => {
    let next: LiveAnswer = { ...plan, waiting: [] };
    const settled = vi.fn();
    const live = new LiveEdit(async () => next, settled);
    await live.refresh();
    live.keep([change('graphic:l3', { time: 1 }), change('caption:1', { text: 'x' })]);
    next = { ...plan, rev: 'r2', stamps: { ...plan.stamps, cut: 'c2' }, waiting: [waits('waiting')] };
    await live.refresh();
    expect(live.held.map((c) => c.id)).toEqual(['graphic:l3', 'caption:1']);
    expect(live.waits).toBe(true);
    next = { ...plan, rev: 'r3', stamps: { ...plan.stamps, graphics: 'g2' }, waiting: [waits('refused', 'That card is gone.')] };
    await live.refresh();
    expect(live.held.map((c) => c.id)).toEqual(['caption:1']);
    expect(settled).toHaveBeenCalledOnce();
    await live.refresh();
    expect(settled).toHaveBeenCalledOnce(); // said once
    live.forget();
    expect(live.held).toEqual([]);
  });
  it('knows the step of every kind, and says why something was not done', () => {
    expect(['cut:a', 'caption:1', 'graphic:l3', 'move:1', 'music:bed'].map(stepOf)).toEqual(['cut', 'captions', 'graphics', 'moves', 'audio']);
    expect(notApplied({ conflicts: [{ message: 'It changed.' }], for_agent: { unmapped: [{ reason: 'No such card.' }] } } as never)).toBe('It changed.; No such card.');
    expect(notApplied({ conflicts: [], for_agent: null } as never)).toBeNull();
  });
});

describe('a start chosen before a run changed the cut', () => {
  const words = { ...pack, captions: [{ ...pack.captions[1], word_t0: 4 }], moves: [{ ...pack.moves![0], key: ['push-in', 'main', 10000], least: 0.5 }] } as unknown as ReviewPack;
  const later = { ...words, cuts: [cut('cut:b', 0, 10), cut('cut:c', 60, 20)], captions: [{ ...pack.captions[1], t0: 2, t1: 3.5, word_t0: 2 }] } as unknown as ReviewPack;
  it('says what it lies on, and is drawn there again', () => {
    expect(liesOn(words, 'caption:2', 4.5)).toEqual({ on: { word: 4 } });
    expect(liesOn(words, 'move:1', 2.5)).toEqual({ on: { take: 10.5 } });
    expect([liesOn(words, 'graphic:l3', 2.5), liesOn(words, 'move:1', 99), liesOn(pack, 'caption:2', 4.5)]).toEqual([{}, {}, {}]);
    expect(startNow(later, 'caption:2', { time: 4.5, on: { word: 4 } })).toBe(2.5);
    expect(startNow(later, 'move:1', { time: 2.5, on: { take: 10.5 } })).toBe(0.5);
    expect([startNow(later, 'move:1', { time: 2.5, on: { take: 1 } }), startNow(null, 'move:1', { time: 2.5, on: { take: 1 } }), startNow(later, 'graphic:l3', { time: 2 })]).toEqual([2.5, 2.5, 2]);
    expect(placeNow({ id: 'caption:2', t0: 2, t1: 3.5 }, [change('caption:2', { time: 4.5, on: { word: 4 } })], later)).toEqual({ t0: 2.5, t1: 4 });
    expect(askWith(undefined, later.captions[0], change('caption:2', { time: 4.5, on: { word: 4 } }), false)).toEqual({ shift: 0.5 });
  });
  it('is drawn where it was put, also with a cold open or a second recording that has the same seconds', () => {
    const part = (rush: string, src0: number, src1: number, out0: number, more = {}) => ({ rush, src0, src1, out0, out1: out0 + src1 - src0, ...more });
    const opens = { ...pack, cuts: [part('main', 20, 22, 0, { cold_open: true }), part('main', 0, 30, 2)] } as unknown as ReviewPack;
    const two = { ...pack, cuts: [part('main', 0, 10, 0), part('cam', 3, 9, 10)] } as unknown as ReviewPack;
    expect(startNow(opens, 'broll:x', { time: 23, ...liesOn(opens, 'broll:x', 23) })).toBe(23);
    expect(startNow(two, 'broll:x', { time: 12, ...liesOn(two, 'broll:x', 12) })).toBe(12);
  });
  it('zooms at the words it was put on, whatever second they play at now', () => {
    const id = timedPack.moves![0].id;
    const at = (fb: object) => changed(timedPlan, timedPack, [change(id, fb)], {}).moves;
    const here = at({ time: 0.5, ...liesOn(timedPack, id, 0.5) });
    expect(here).not.toEqual(timedPlan.moves);
    expect(at({ time: 4.5, on: { take: 0.5 } })).toEqual(here); // chosen when those words still played at 4.5 s
  });
  it('goes to the feedback file and comes back from it', () => {
    const c = { ...change('caption:0123456789', { time: 4.5, on: { word: 4 } }), rev: 'aaaaaaaa' };
    const file = withChanges({ schema: 'rushes.feedback/1', decisions: [], notes: [] }, [c]);
    expect(file.decisions).toMatchObject([{ action: 'change', time: 4.5, on: { word: 4 } }]);
    expect(changesFrom(file)[0].fb).toEqual(c.fb);
    expect(withPart([c], { id: c.id, t: 1, stage: 'captions' }, 'rest', { text: 'x' }, 'x')[0].fb).toEqual({ time: 4.5, on: { word: 4 }, text: 'x' });
    expect(withPart([c], { id: c.id, t: 1, stage: 'captions' }, 'time', { hold: 2 }, 'x')[0].fb).toEqual({ hold: 2 });
    expect(layered([c], [change(c.id, { time: 9 })])[0].fb).toEqual({ time: 9 });
  });
});

describe('the camera picture, dragged and asked for in the chat', () => {
  const box = { x: 0.7, y: 0.7, w: 0.25, h: 0.25 };
  const cam = { id: 'overlay:camera:0123456789', rev: '1', owner: 'camoverlay', kind: 'camera', out0: 0, out1: 6, box };
  const withCam = { ...pack, overlays: [cam] } as unknown as ReviewPack;
  const planned = { ...plan, layers: [{ ...plan.layers[0], id: 'cam', owner: 'camoverlay', out0: 0, out1: 6, box: [0.7, 0.7, 0.25, 0.25] as [number, number, number, number] }] };
  const drag = change(cam.id, { params: { corner: 'top-left', size: 0.3 } });
  const chat: Change = { id: 'profile:camoverlay.corner', label: '', profile: { 'camoverlay.corner': 'bottom-left' } };
  const at = (all: Change[]) => changed(planned, withCam, all, {}).layers[0].box.map((v) => v > 0.4);
  it('has the corner that was asked for last', () => {
    expect(layered([drag], [chat])).toEqual([{ ...drag, fb: { params: { size: 0.3 } } }, chat]);
    expect(layered([chat], [drag])).toEqual([drag]);
    expect(layered([change(cam.id, { params: { corner: 'top-left' } })], [chat])).toEqual([chat]);
    expect(at(layered([drag], [chat]))).toEqual([false, true, false, false]);
    expect(at(layered([chat], [drag]))).toEqual([false, false, false, false]);
    expect(changed(planned, withCam, layered([drag], [chat]), {}).layers[0].box[2]).toBe(0.3);
    expect(notShown(withCam, planned, [chat], {})).toBeNull();
    expect(notShown(pack, plan, [chat], {})).toMatch(/after the update/);
  });
  it('can go back to where the video has it after something else was asked', () => {
    expect(askedElse([chat], cam.id, ['corner', 'camoverlay.corner'])).toBe(true);
    expect(askedElse([drag], cam.id, ['size'])).toBe(true);
    expect(askedElse([drag], 'overlay:camera:other', ['size'])).toBe(false);
    expect(askedElse([], cam.id, ['corner'])).toBe(false);
    const c = { id: 'caption:1', rev: '1', t0: 0, t1: 2, text: 'one two' } as Parameters<typeof withText>[1];
    expect(withText([], c, 'one two')).toEqual([]);
    expect(withText([], c, 'one two', [change('caption:1', { text: 'Said' })])[0].fb).toEqual({ text: 'one two' });
  });
});
describe('sound beside the picture', () => {
  it('plays the recorded voice where it is heard, before the mix is there', () => {
    const own = { ...plan, sound: { ...plan.sound, mix: null } };
    expect(soundOf(own, urls).map((s) => [s.at, s.dur, s.from])).toEqual([[0, 2, 0], [2, 2, 10], [4, 2, 20]]);
    const [a, b, c] = own.pieces;
    const split = { ...own, pieces: [{ ...a, sound1: 6 }, { ...b, sound0: 6, sound1: -3 }, { ...c, sound0: -3 }] };
    const got = soundOf(split, urls).map((s) => [s.at, s.dur, s.from].map((x) => +x.toFixed(3)));
    expect(got).toEqual([[0, 2.2, 0], [2.2, 1.7, 10.2], [3.9, 2.1, 19.9]]);
  });
});
