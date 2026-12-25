import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it, vi } from 'vitest';
import { broughtIn, changed, clock, fadeAt, fitSpan, lands, framingAt, liveBoard, moveAt, notShown, pictureIn, playsAt, type LiveAnswer, type LiveFraming, type LiveMove, type LivePlan, type LiveUrls, type Waiting } from '../../src/lib/livePlan';
import { frameAt, frameMs, measure, mountLetters, onFrame, putCues, putEvents, type Letter, type Letters } from '../../src/lib/letters';
import { withStills } from '../../src/lib/clearVideo';
import { layered, LiveEdit, notApplied, stepOf } from '../../src/lib/live.svelte';
import { dragged, holds, placeNow, snapTo, timed, trackOf } from '../../src/lib/tracks';
import { changesFrom, withChanges, withPart, type Change } from '../../src/lib/changes';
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

// the same edit, whose captions and camera move can be moved in time
const timedPack = { ...pack, out_fps: 30, captions: pack.captions.map((c) => ({ ...c, word_t0: c.t0 })), moves: pack.moves!.map((m) => ({ ...m, kind: 'push-in', least: 0.5 })) } as ReviewPack;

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
  it('looks as the camera step then makes it, on edits the step planned', () => {
    const near = (rows: LiveMove[]) => rows.map((x) => [x.f0, x.f1, x.s0, x.s1, ...x.c0, ...x.c1].map((v) => +v.toFixed(4)).concat(['linear', 'hold', 'ease-in-out', 'ease-in', 'ease-out'].indexOf(x.ease)));
    for (const c of cases('moved_in_review')) {
      const edit = { ...plan, frames: c.frames, moves: c.before, dissolves: [], layers: [], captions: null, pieces: c.pieces.map(([a, b]: [number, number]) => ({ ...piece(a, a / 30), frames: b - a })) } as LivePlan;
      const review = { ...pack, runtime: c.frames / 30, out_fps: 30, cuts: [], removed: [], captions: [], graphics: [], sound: [], moves: c.review.map((m: object) => ({ rev: '1', ...m })) } as unknown as ReviewPack;
      expect(near(changed(edit, review, [change(c.id, c.fields)], {}).moves), JSON.stringify([c.id, c.fields])).toEqual(near(c.after));
    }
  });
  it('is drawn there at once', () => {
    const on = (p: LivePlan, f: number) => p.captions!.events.filter((e) => onFrame(e, frameMs(f, 30))).map((e) => e.spans.map((x) => x.text).join('')).join('|');
    const now = changed(plan, timedPack, [change('caption:2', { time: 2.5, hold: 1 })], {});
    expect([74, 75, 104, 105, 120].map((f) => on(now, f))).toEqual(['', 'three', 'three', '', '']);
    // earlier than the one before it ends: that one gives way
    const early = changed(plan, timedPack, [change('caption:2', { time: 1 })], {});
    expect([27, 28, 30, 74, 75].map((f) => on(early, f))).toEqual(['one two', '', 'three', 'three', '']);
    const cam = changed(plan, timedPack, [change('move:1', { time: 4, hold: 1 })], {});
    expect(cam.moves).toMatchObject([{ f0: 120, f1: 150, s1: 1.2 }, { f0: 150, f1: 180, s0: 1.2, s1: 1.2, ease: 'hold' }]);
    expect(moveAt(cam.moves, 60)).toEqual([0, 0, 1]);
    // on a cut that changed too, it is where that moment plays now
    const both = changed(plan, timedPack, [change('move:1', { time: 4 })], no('cut:a'));
    expect(both.moves[0]).toMatchObject({ f0: 60, f1: 120 });
  });
  it('makes the slow camera path give way, and stops at another move', () => {
    const slow = (f0: number, f1: number): LiveMove => ({ ...plan.moves[0], f0, f1 });
    const p = { ...plan, moves: [slow(0, 30), slow(60, 90), slow(90, 120), slow(150, 180)] };
    const m = (id: string, out0: number, out1: number, more = {}) => ({ id, rev: '1', kind: 'push-in', out0, out1, ...more });
    const pk = { ...timedPack, moves: [m('move:a', 0, 1, { least: 0.5 }), m('move:b', 2, 3, { flow: true }), m('move:c', 3, 4, { flow: true }), m('move:d', 5, 6, { least: 0.5 })] } as unknown as ReviewPack;
    const now = changed(p, pk, [change('move:a', { time: 3.5, hold: 5 })], {});
    expect(now.moves.map((x) => [x.of, x.f0, x.f1])).toEqual([['move:a', 105, 150], ['move:d', 150, 180]]);
    expect(lands(pk, p, 'move:a', { t0: 4.5, t1: 5.5 }, true, [])).toEqual({ t0: 4, t1: 5 }); // all of it, before the next one
    expect(lands(timedPack, plan, 'caption:1', { t0: 0, t1: 5 }, false, []).t1).toBeCloseTo((165 - 15 - 2) / 30, 5);
  });
  it('keeps the lit word with the voice', () => {
    const word = (t0: number, t1: number, lit: number, head = {}): Letter => ({ t0, t1, layer: 1, style: 'cap', spans: [{ text: '', tags: { pos: [1, 2], ...head } }, ...['a', 'b', 'c'].map((text, i) => ({ text, tags: { fill: i === lit ? '#ffd34d' : null } }))] });
    const own = [word(1, 1.5, 0, { fad: [80, 0] }), word(1.5, 2, 1), word(2, 3, 2)];
    const lit = (e: Letter[]) => e.map((x) => [frameAt(x.t0, 30), frameAt(x.t1, 30), x.spans.slice(1).findIndex((s) => s.tags?.fill), !!x.spans[0].tags!.fad]);
    expect(lit(putEvents(own, [30, 90], [15, 75], 30))).toEqual([[15, 30, -1, true], [30, 45, 0, false], [45, 60, 1, false], [60, 75, 2, false]]);
    expect(lit(putEvents(own, [30, 90], [50, 110], 30))).toEqual([[50, 60, 1, true], [60, 110, 2, false]]);
    expect(lit(putEvents(own, [30, 90], [100, 130], 30))).toEqual([[100, 130, 2, true]]);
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
  it('adds to what was changed before, unless it is a no', () => {
    const [a, b, no2] = [change('caption:1', { text: 'x' }), change('caption:1', { time: 1 }), { id: 'caption:1', label: '', action: 'reject' as const }];
    expect(layered([a], [b])).toMatchObject([{ fb: { text: 'x', time: 1 } }]);
    expect(layered([a], [no2])).toEqual([no2]);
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
