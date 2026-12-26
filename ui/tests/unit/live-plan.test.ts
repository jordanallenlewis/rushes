import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it, vi } from 'vitest';
import { changed, clock, fadeAt, framingAt, liveBoard, moveAt, notShown, pictureIn, soundOf, type LiveAnswer, type LiveFraming, type LiveMove, type LivePlan, type LiveUrls, type Waiting } from '../../src/lib/livePlan';
import { frameMs, measure, mountLetters, onFrame, type Letters } from '../../src/lib/letters';
import { LiveEdit, notApplied, stepOf } from '../../src/lib/live.svelte';
import { dragged, holds, placeNow, snapTo, trackOf } from '../../src/lib/tracks';
import { emptyFeedback, vote } from '../../src/lib/reviewModel';
import type { Change } from '../../src/lib/changes';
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

  it('takes a sentence out that perhaps nobody says, at once and alone', () => {
    const word = (ref: string, src0: number, src1: number) => ({ ref, text: ref, src0, src1 });
    const two = { ...cut('cut:b', 60, 10), sentences: [{ sid: 5, src0: 10.1, src1: 10.8 }, { sid: 6, src0: 11.0, src1: 11.8 }], words: [word('w1', 10.1, 10.8), word('w2', 11.0, 11.4), word('w3', 11.4, 11.8)] };
    const doubt = (id: string, sid: number, src0: number, src1: number) => ({ id, rev: '1', sid, src0, src1, out0: 0, out1: 0, text: '', reason: '' });
    const asked = { ...pack, cuts: [pack.cuts[0], two, pack.cuts[2]], unsure: [doubt('unsure:a', 5, 10.1, 10.8), doubt('unsure:b', 6, 11.0, 11.8)] } as unknown as ReviewPack;
    const now = changed(plan, asked, [], no('unsure:b'));
    expect(now.pieces.some((p) => p.src0 <= 10.1 && p.src1 >= 10.8)).toBe(true); // the one beside it stays
    expect(now.pieces.some((p) => p.src0 < 11.7 && p.src1 > 11.1)).toBe(false);
    expect(changed(plan, asked, [], no('unsure:a', 'unsure:b')).pieces.map((p) => p.src0)).toEqual([0, 20]); // all of a piece
    expect(changed(plan, asked, [], {}).pieces).toBe(plan.pieces);
  });
  it('warns when rejecting the last sentence needs a new cut by sound', () => {
    const only = { ...plan, pieces: [piece(0, 10)], frames: 60, sound: { ...plan.sound, mix: null } };
    const c = { ...cut('cut:a', 0, 10), sids: [0], words: [{ ref: 'w1', text: 'Look', src0: 10.1, src1: 10.8 }] };
    const u = { id: 'unsure:a', rev: '1', sid: 0, src0: 10.1, src1: 11.8 };
    const asked = { ...pack, cuts: [c], unsure: [u] } as unknown as ReviewPack;
    const rejected = vote(emptyFeedback(), u, 'reject');
    expect(changed(only, asked, [], rejected.votes).pieces).toBe(only.pieces);
    expect(notShown(asked, only, [], rejected.votes)).toMatch(/preview.*update/i);
    expect(notShown(asked, only, [], vote(rejected, u, 'reject').votes)).toBeNull();
    const action = { ...only, pieces: [piece(0, 10), piece(60, 12)], frames: 120 };
    const loud = { ...cut('cut:b', 60, 12), sentences: [], sids: [] };
    const both = { ...asked, cuts: [asked.cuts[0], loud] } as ReviewPack;
    expect(changed(action, both, [], rejected.votes).pieces.map((p) => p.src0)).toEqual([12]);
    expect(notShown(both, action, [], rejected.votes)).toMatch(/preview.*update/i);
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
    expect(placeNow({ ...d, id: 'move:1' }, [change('move:1', { time: 1 })])).toEqual({ t0: 4.5, t1: 5.5 });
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
