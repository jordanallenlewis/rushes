import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it, vi } from 'vitest';
import { changed, clock, fadeAt, framingAt, liveBoard, moveAt, notShown, pictureIn, soundOf, type LiveAnswer, type LiveFraming, type LiveMove, type LivePlan, type LiveUrls, type Waiting } from '../../src/lib/livePlan';
import { frameMs, measure, mountLetters, onFrame, type Letters } from '../../src/lib/letters';
import { LiveEdit, notApplied, stepOf } from '../../src/lib/live.svelte';
import { rejection } from '../../src/lib/cutRejection';
import { projectWords } from '../../src/lib/wordProjection';
import { dragged, holds, placeNow, snapTo, trackOf } from '../../src/lib/tracks';
import { applies, type Change } from '../../src/lib/changes';
import { decisions, openRejects, vote } from '../../src/lib/reviewModel';
import { Session } from '../../src/lib/session.svelte';
import type { ReviewPack } from '../../src/lib/types';
import { withText } from '../../src/lib/words';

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

it.each([{ 'captions.mode': 'off' }, { 'captions.burn': false }])('hides live subtitles immediately for %o', (profile) => {
  const changes = [{ id: 'profile:captions.burn', label: '', profile }];
  expect(changed(plan, pack, changes, {}).captions).toBeNull();
  expect(notShown(pack, plan, changes, {})).toBeNull();
  expect(plan.captions).toBe(letters);
});

it('says when turning subtitles on will show in the live picture', () => {
  const changes = [{ id: 'profile:captions.burn', label: '', profile: { 'captions.burn': true } }];
  expect(notShown(pack, { ...plan, captions: null }, changes, {})).toBe('You see this change after the update.');
});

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

describe('the camera in the corner', () => {
  const pip = { corner: 'bottom-right', size: 0.25, margin: 0.03, offset: 0, aspect: 16 / 9 };
  const cams = (p: LivePlan) => liveBoard(p, urls).inserts!.filter((i) => i.picture.kind === 'video' && i.picture.source === 'cam');
  it('keeps the held camera frame when either edge moves', () => {
    const flash: LivePlan = { ...plan, pip: { ...pip, offset: 0.1 }, pieces: [{ ...piece(0, 0), cam_runs: [[0, 3, 10, false], [10, 12, 3, true], [13, 16, 47, false]] }] };
    const plain = { ...pack, cuts: [{ ...pack.cuts[0], sentences: [] }] };
    for (let head = 0; head < 20; head++) {
      const edges = { src0: head / 30, src1: 1.8 };
      const now = changed(flash, plain, [change('cut:a', { edges })], {});
      const frames = cams(now).flatMap((i) => Array.from({ length: Math.round(i.dur * 30) }, (_, k) =>
        Math.round((i.picture as { from: number }).from * 30) + (i.draw!.held ? 0 : k)));
      expect(frames).toEqual(Array.from({ length: 54 - head }, (_, k) => {
        const f = head + k;
        return f >= 10 && f < 13 ? 12 : f + 3;
      }));
    }
  });
  it('stands still over a flash of damage in its file', () => {
    const flash = { ...plan, pip, pieces: [{ ...piece(0, 0), cam_runs: [[0, 0, 10, false], [10, 9, 3, true], [13, 13, 47, false]] as [number, number, number, boolean][] }, plan.pieces[1]] };
    expect(cams(flash).map((i) => [Math.round(i.at * 30), Math.round(i.dur * 30), Math.round((i.picture as { from: number }).from * 30), !!i.draw!.held])).toEqual([
      [0, 10, 0, false], [10, 3, 9, true], [13, 47, 13, false], [60, 60, 300, false],
    ]);
  });
});

it.each([
  'change reject keep', 'change keep reject', 'reject change keep',
  'reject keep change', 'keep change reject', 'keep reject change',
])('counts, previews and saves the last caption choice after %s', (order) => {
  const cue = { ...pack.captions[0], id: 'caption:abcdef12' };
  const review = { ...pack, chapters: [], captions: [cue, pack.captions[1]] };
  const list = decisions(review);
  const s = new Session('take', order);
  function check(choice: string) {
    const action = choice === 'keep' ? 'approve' : choice;
    const pending = s.changes.filter(applies).length + openRejects(s.fb, list);
    const events = changed(plan, review, s.changes, s.fb.votes).captions!.events;
    const lines = events.map(e => e.spans.map(span => span.text).join('').trim());
    expect(pending).toBe(choice === 'keep' ? 0 : 1);
    expect(lines).toEqual(choice === 'reject' ? ['three'] : [choice === 'change' ? 'Welcome' : cue.text, 'three']);
    expect(s.fb.votes[cue.id]?.action).toBe(choice === 'change' ? undefined : action);
    expect(s.feedbackFile().decisions).toEqual([{
      id: cue.id, rev: cue.rev, action, ...(choice === 'change' ? { text: 'Welcome', note: 'Caption “Welcome”' } : {}),
    }]);
  }
  const steps = order.split(' ');
  for (const choice of steps) {
    s.edit((fb, changes) => choice === 'change'
      ? { fb, changes: withText(changes, cue, 'Welcome') }
      : { fb: vote(fb, cue, choice === 'keep' ? 'approve' : 'reject'), changes });
    check(choice);
  }
  s.undo();
  check(steps[1]);
  s.redo();
  check(steps[2]);
});

describe('a change on the planned edit', () => {
  const split = { sid: 1, src0: 11, src1: 21.8 };
  const interview = { ...pack, cuts: [
    { ...pack.cuts[0], n: 1, sids: [0] },
    { ...pack.cuts[1], n: 2, sids: [2, 1], sentences: [{ sid: 2, src0: 10, src1: 11 }, split] },
    { ...pack.cuts[2], n: 3, sids: [1], sentences: [split] },
  ] };

  it('previews a whole sentence across pieces and leaves the preceding sentence in the mixed piece', () => {
    for (const now of [changed(plan, interview, [], no('cut:c')), changed(plan, interview, [{ id: 'cut:c', label: '', action: 'reject' }], {})]) {
      expect(now.pieces.map((p) => [p.src0, p.src1])).toEqual([[0, 2], [10, 11]]);
      expect(now.frames).toBe(90);
      expect(now.layers).toEqual([]);
    }
  });

  it('never shows the original plan as the result of removing every sentence', () => {
    const now = changed(plan, interview, [], no('cut:a', 'cut:b'));
    expect(now.frames).toBe(0);
    expect(now.pieces).toEqual([]);
  });

  it('shows the same words and duration in the timeline before Live is ready', () => {
    const votes = no('cut:c');
    const scope = rejection(interview, [], votes);
    expect(scope.warning).toContain('the whole sentence from pieces 2, 3');
    const now = changed(plan, interview, [], votes);
    for (const live of [null, plan]) {
      const projected = projectWords(live, live && now, [], interview, null, null, [], scope)!;
      expect(projected.duration).toBe(3);
      expect(projected.pieces.map(p => p.sids)).toEqual([[0], [2]]);
    }
  });

  it('leaves only the surviving words in a caption across the join', () => {
    const words = [
      { ref: 'first', text: 'One.', src0: 10.5, src1: 11, sid: 2 },
      { ref: 'next', text: 'Two', src0: 11, src1: 11.5, sid: 1 },
    ];
    const cuts = interview.cuts.map(c => c.n === 2 ? { ...c, words } : c);
    const caption = { ...pack.captions[0], t0: 2.5, t1: 3.5, text: 'One. Two' };
    const captions = { ...letters, events: [said(caption.text, caption.t0, caption.t1)] };
    const now = changed({ ...plan, captions }, { ...interview, cuts, captions: [caption] }, [], no('cut:c'));
    expect(now.captions!.events[0].spans.map(s => s.text).join('')).toBe('One.');
  });

  it('does not put a removed word back on the timeline when the join rounds up a fraction of a frame', () => {
    const cuts = interview.cuts.map(c => ({ ...c, sentences: c.sentences?.map(s => s.sid === 1 ? { ...s, src0: 10.99 } : s) }));
    const review = { ...interview, cuts };
    const scope = rejection(review, [], no('cut:c'));
    const projected = projectWords(null, null, [], review, null, {
      schema: 'words', words: [[2.7, 2.98, 'stay'], [2.99, 3.1, 'gone']],
    }, [], scope)!;
    expect(projected.words?.words.map(w => w[2])).toEqual(['stay']);
  });

  it('counts a restoration, ignores stale votes and cannot keep only a copied opening', () => {
    const votes = no('cut:a', 'cut:b');
    const copy = { ...interview.cuts[0], cold_open: true };
    expect(rejection({ ...interview, cuts: [copy, ...interview.cuts.slice(1)] }, [], no('cut:b')).problem).toContain('empty');
    expect(rejection(interview, [change('cut:a', { sid: 0 })], no('cut:b')).problem).toContain('empty');
    const drag = change('cut:b', { edges: { src0: 11 } });
    expect(rejection(interview, [drag], no('cut:a', 'cut:c')).problem).toContain('empty');
    expect(rejection(interview, [], { ...votes, 'cut:b': { action: 'reject', rev: 'old' } }).problem).toBeUndefined();
    const restore = { ...votes, ...no('removed:x') };
    const scope = rejection(interview, [], restore);
    expect(scope.problem).toBeUndefined();
    expect(changed(plan, interview, [], restore).frames).toBe(30);
    expect(projectWords(null, null, [], interview, null, null, [], scope)?.duration).toBe(1);
  });

  it('refuses an unclear sentence list and repeated silent footage', () => {
    const mixed = { ...interview.cuts[1], sentences: undefined };
    expect(rejection({ ...pack, cuts: [mixed, interview.cuts[0]] }, [], no('cut:b')).problem).toContain('Refresh');
    // A review made by an older version has neither sentence times nor sentence ids on its words.
    const older = interview.cuts.map(({ sentences: _s, ...c }, i) => ({ ...c, sids: [i], words: c.words?.map(({ sid: _w, ...w }) => w) }));
    const first = rejection({ ...interview, cuts: older }, [], no(older[0].id));
    expect([first.problem, first.warning, [...first.cuts]]).toEqual([undefined, undefined, [[older[0].id, []]]]);
    expect(first.refs).toEqual(older[0].words?.map(w => w.ref) ?? []);
    const shared = older.map(c => ({ ...c, sids: [0] }));
    expect(rejection({ ...interview, cuts: [...shared.slice(0, 2), { ...older[2], sids: [1] }] }, [], no(shared[0].id)).warning).toContain('pieces 1, 2');
    const silent = { ...mixed, sids: [] };
    const twice = { ...pack, cuts: [silent, { ...silent, id: 'cut:d' }, interview.cuts[0]] };
    expect(rejection(twice, [], no('cut:b')).problem).toContain('more than once');
  });

  it('protects the last piece when all its words would go too', () => {
    const word = { ref: 'last', text: 'last', src0: 0.1, src1: 1.8, sid: 0 };
    const cuts = interview.cuts.map(c => c.n === 1 ? { ...c, words: [word] } : c);
    const last = change('cut:a', { words: { out: ['last'] } });
    expect(rejection({ ...interview, cuts }, [last], no('cut:b')).problem).toContain('empty');
  });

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

  it('keeps the camera in its original corner when just its size change remains', () => {
    const id = 'overlay:camoverlay:abcdef12';
    const box: [number, number, number, number] = [0.775, 0.775, 0.2, 0.2];
    const layer = { ...plan.layers[0], owner: 'camoverlay', box };
    const review = { ...pack, graphics: [], overlays: [{ ...layer, id }] } as unknown as ReviewPack;
    const sized = changed({ ...plan, layers: [layer] }, review, [change(id, { params: { size: 0.3 } })], {});
    const [x, y, w, h] = sized.layers[0].box;
    expect(w).toBe(0.3);
    expect(x + w).toBeCloseTo(0.975);
    expect(y + h).toBeCloseTo(0.975);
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

it('draws the Arabic line right to left with digits in their source order', () => {
  const stage = document.createElement('div');
  const text = 'السّاعة 12:34';
  const rtl = { ...letters, styles: { cap: { ...style, rtl: true } }, events: [said(text, 0, 2)] };
  const on = mountLetters(stage, rtl, 30, f => f);
  on.draw(1);
  expect(stage.querySelector('text')?.getAttribute('direction')).toBe('rtl');
  expect(stage.textContent).toBe(text);
  on.destroy();
});
