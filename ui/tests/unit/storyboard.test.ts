import { render } from '@testing-library/svelte';
import BeatPanel from '../../src/components/BeatPanel.svelte';
import BeatPictures from '../../src/components/BeatPictures.svelte';
import { Client } from '../../src/lib/api';
import { BoardSession } from '../../src/lib/boardSession.svelte';
import { describe, expect, it } from 'vitest';
import { boardDuration, soundPieces } from '../../src/lib/boardPlayer';
import { addUp, type Operation } from '../../src/lib/editLog';
import examples from '../../../tests/data/storyboard-edits.json';
import type { Score } from '../../src/lib/scenePlayer';
import * as sb from '../../src/lib/storyboard';

const data = examples as unknown as {
  board: sb.BoardDoc; words: sb.Words; captions: sb.BoardAnswer['captions']; cases: { name: string; entries: Record<string, unknown>; expected: sb.Resolved }[];
  edges: { name: string; unclean: Record<string, Partial<sb.Said>>; entries: Record<string, unknown>; expected: { note: sb.EdgeNote; text: string }[] }[];
};
const { board, words } = data;
const [A, B, C, D] = board.beats.map((b) => b.id);
it('removes the ordinary title card from the sketch after choosing Cinetic or the recording', () => {
  const doc = structuredClone(board);
  doc.beats[0].cards = [{ kind: 'title-card', text: 'Opening' }, { kind: 'callout', text: 'Eleven years' }];
  for (const decision of ['scene', 'use']) {
    const shown = sb.drawnTitle(doc, { [`beats/${A}/plugin`]: { id: 'graphics/cinetic', decision } });
    expect(shown.beats[0].cards).toEqual([{ kind: 'callout', text: 'Eleven years' }]);
  }
  expect(sb.drawnTitle(doc, {}).beats[0].cards).toHaveLength(2);
});
const files: Record<string, sb.FileInfo> = {
  'harbour.mov': { key: 'h', kind: 'video', duration: 40, width: 1920, height: 1080, fps: 30, voice: true, light: [true, false] },
  'low-water.mp4': { key: 'l', kind: 'video', duration: 9, width: 1920, height: 1080, fps: 30, voice: false, light: [true] },
};
const media: sb.Media = { light: (k, i) => `${k}/${i}`, voice: (k) => `${k}/voice`, still: (k, t) => `${k}/still?${t}` };
const play = (entries = {}) => {
  const now = sb.resolve(board, words, entries);
  return { now, got: sb.playBoard(board, now, { files, captions: data.captions }, media) };
};

describe('proposal + edits', () => {
  it.each(data.cases)('gives what the server gives: $name', ({ entries, expected }) => {
    expect(sb.resolve(board, words, entries)).toEqual(expected);
  });
  it.each(data.edges)('says at once where the video cannot start or end: $name', ({ unclean, entries, expected }) => {
    const said = Object.fromEntries(Object.entries(words).map(([id, w]) => [id, { ...w, ...unclean[id] }]));
    const notes = sb.resolve(board, said, entries).edges ?? [];
    expect(notes.map((note) => ({ note, text: sb.edgeText(note, said) }))).toEqual(expected);
  });
});

describe('playing', () => {
  it('keeps joined lines together and waits for the confirmed script’s font', () => {
    const face = { key: '', pack: 'noto-ar', lang: 'ar', rtl: true };
    const play = () => sb.playBoard(board, sb.resolve(board, words, {}), {
      files, captions: { [A]: [[2, 4, 'موعدنا 12:34\nاليوم', []]] }, caption_fonts: { 'harbour.mov': face },
    }, { ...media, captionFont: k => 'face-' + k });
    expect(play().captions).toEqual([]);
    face.key = 'abc';
    expect(play().captions![0]).toMatchObject({ lines: ['موعدنا 12:34', 'اليوم'], starts: [], family: 'face-abc', lang: 'ar', rtl: true });
  });

  it('shows the same grade on the recording and its poster, leaving an insert alone', () => {
    const b = new BoardSession(new Client({ base: location.href }), 'take', 'profile');
    const colour = { curves: [[0, 0.7, 1], [0, 0.7, 1], [0, 0.7, 1]] };
    b.answer = {
      state: 'ready', board, words, captions: {}, log: { start: {}, operations: [] },
      files: { ...files, 'harbour.mov': { ...files['harbour.mov'], colour } },
    } as unknown as sb.BoardAnswer;
    const svg = b.colours.mount(document.body);
    const filter = svg.querySelector('filter')!;
    expect(filter.querySelector('feFuncR')?.getAttribute('tableValues')).toContain('0.7000');
    const shots = sb.playBoard(board, b.now!, b.answer, b.media).shots;
    expect(b.poster(A)?.filter).toBe(`url(#${filter.id})`);
    expect(shots[0].draw?.filter).toBe(b.poster(A)?.filter);
    b.answer = { ...b.answer, stamp: 'updated' };
    expect(shots[0].draw?.filter).toBe(b.poster(A)?.filter);
    expect(shots.find(s => s.picture.source === 'low-water.mp4')!.draw).toBeUndefined();
    svg.remove();
  });
  it('plays exactly the parts, sound and picture without a gap', () => {
    const { now, got } = play();
    expect(boardDuration(got)).toBeCloseTo(now.seconds, 2);
    for (const [i, s] of got.shots.entries()) if (i) expect(s.at).toBeCloseTo(got.shots[i - 1].at + got.shots[i - 1].dur, 2);
    expect(soundPieces(got).reduce((sum, p) => sum + p.dur, 0)).toBeCloseTo(now.seconds, 2);
  });
  it('shows a clip from its word on and goes back to the recording', () => {
    const { now, got } = play();
    const c = now.parts.find((p) => p.id === C)!;
    const shot = got.shots.find((s) => s.picture.source === 'low-water.mp4')!;
    expect(shot.at).toBeCloseTo(c.from + sb.inPart(c, 12.8), 2);
    expect(shot.voice?.source).toBe('harbour.mov');
    expect(got.shots.at(-1)!.picture.source).toBe('harbour.mov');
  });
  it('never flashes the speaker up between two clips, also over the start of a part', () => {
    const own = board.beats.find((b) => b.id === C)!;
    const start = words[C].words[0][1];
    const lay = (first: Partial<sb.Seen>, gap: number) => {
      const seen = { kind: 'clip' as const, file: 'low-water.mp4', from: 0, hold: 0.6, otherwise: { kind: 'speaker' as const }, ...first };
      const next = { kind: 'clip' as const, file: 'harbour.mov', from: 0, hold: 0.6, start: { word: 'x', t: start + 0.6 + gap } };
      const doc = { ...board, beats: board.beats.map((b) => (b === own ? { ...b, seen: { ...seen, more: [next] } } : b)) };
      const now = sb.resolve(doc, words, {});
      const from = now.parts.find((p) => p.id === C)!.from;
      const shots = sb.playBoard(doc, now, { files, captions: {} }, media).shots.filter((s) => s.at >= from - 0.001);
      return shots.filter((s) => !s.speaker).map((s) => [s.picture.source, +(s.at - from).toFixed(1), +(s.at + s.dur - from).toFixed(1)]);
    };
    const kinds = (rows: unknown[][]) => rows.map((r) => r[0]);
    const near = lay({}, 0.5);
    expect(near[0][0]).toBe('low-water.mp4');
    const until = near.filter((r) => r[0] === 'low-water.mp4').at(-1)![2] as number;
    expect(until).toBeGreaterThan(1); // it ran on instead of stopping after 0.6 s
    expect(kinds(near)).toContain('harbour.mov');
    const short = lay({ from: files['low-water.mp4'].duration - 0.6 }, 0.5); // its file ends: the next one starts early
    expect(short.filter((r) => r[0] === 'low-water.mp4').at(-1)![2]).toBeCloseTo(0.6, 1);
  });
  it('keeps the spoken year on the page and in playback when Shorter leaves half a second', () => {
    const map: sb.PictureFile = { file: 'map.mp4', kind: 'clip', seconds: 20, of: 'the style', fit: { run: [[0, 1880], [1, 2023]] } };
    const said: sb.Said = { ...words[A], times: [[2.4, 2, 5.5, 1950, 1950]] };
    const first: sb.Seen = { kind: 'clip', file: map.file, from: 7.8, hold: 2, placed: 'words', start: { word: 'boat', t: 2.4 } };
    const boat: sb.Seen = { kind: 'clip', file: 'low-water.mp4', from: 0, hold: 1, start: { word: 'for', t: 4.4 } };
    const b = sb.pictured(board, sb.lay(A, [first, boat])).beats[0], p = sb.resolve(board, words, {}).parts.find((part) => part.id === A)!;
    const less = sb.holdPicture(b, p, [map], 0, -0.5)!;
    const doc = sb.pictured(board, sb.lay(A, sb.inTime(b, p, said, [map], less, 0, 0)));
    const row = sb.laidOver(doc.beats[0], p)[0];
    const page = sb.partShown(row, [map], 30)!;
    const all = { ...files, [map.file]: { ...files['low-water.mp4'], duration: 20 } };
    const shots = sb.playBoard(doc, sb.resolve(doc, words, {}), { files: all, captions: {} }, media).shots;
    const shot = shots.find((s) => s.picture.source === map.file)!;
    expect(shot.picture.from! + shot.dur).toBeCloseTo(9.8, 2);
    expect(row.end - row.at).toBeCloseTo(shot.dur);
    expect(page.first).toBe(shot.picture.from);
    expect(page.years![1]).toBe(1950);
  });
  it.each([10, 24, 25, 30, 60])('asks for the centre of the last frame at %i fps', (fps) => {
    const seen: sb.Seen = { kind: 'clip', file: 'map.mp4', from: 6, hold: 4 };
    const map: sb.PictureFile = { file: 'map.mp4', kind: 'clip', seconds: 10, of: 'the style', fit: { run: [[0, 1900], [1, 1999]] } };
    const b = new BoardSession(new Client({ base: location.href }), 'take', 'profile');
    const doc = structuredClone(board);
    doc.beats[0].at.t1 = 6;
    doc.beats[0].seen = { ...seen, otherwise: { kind: 'speaker' } };
    b.answer = {
      state: 'ready', board: doc, words: {}, log: { start: {}, operations: [] }, pictures: [map],
      files: { ...files, [map.file]: { ...files['low-water.mp4'], duration: 10, fps: Math.min(30, fps), source_fps: fps } },
    } as unknown as sb.BoardAnswer;
    const view = render(BeatPictures, { b, id: A });
    const asked = (alt: string) => Number(new URL((view.getByAltText(alt) as HTMLImageElement).src).searchParams.get('at'));
    expect(asked('First picture, 1960')).toBe(6);
    expect(asked('Last picture, 1999')).toBe(10 - 0.5 / fps);
    view.unmount();
  });
  it('lays a missing shot over the speaker, who stays visible', () => {
    const { got } = play();
    expect(got.inserts).toHaveLength(1);
    expect(got.inserts![0]).toMatchObject({ picture: { kind: 'missing', say: 'the old iron ring in the harbour wall' }, box: expect.any(Array) });
  });
  it('plays a drawn scene where its words are, also after a part before it went', () => {
    const score = { w: 1920, h: 1080, fps: 30, frames: 60, palette: {}, camera: { x: [[0, 0]], y: [[0, 0]], z: [[0, 1]] }, shapes: {}, nodes: [] } as unknown as Score;
    const at = (entries = {}) => {
      const now = sb.resolve(board, words, entries);
      const got = sb.playBoard(board, now, { files, captions: {}, scenes: [{ part: C, at: 0.5, dur: 2, score }] }, media);
      return { from: now.parts.find((p) => p.id === C)!.from, scenes: got.scenes };
    };
    const before = at();
    expect(before.scenes).toEqual([{ at: before.from + 0.5, dur: 2, score }]);
    const cut = at({ [`beats/${A}/keep`]: { keep: false } });
    expect(cut.from).toBeLessThan(before.from);
    expect(cut.scenes![0].at).toBeCloseTo(cut.from + 0.5, 3);
    expect(at({ [`beats/${C}/keep`]: { keep: false } }).scenes).toEqual([]);
  });
  it('plays the film of a scene with made pictures instead of its drawing', () => {
    const now = sb.resolve(board, words, {});
    const from = now.parts.find((p) => p.id === C)!.from;
    const scene = { part: C, at: 0.5, dur: 2, score: {} as Score, film: { key: 'k', at: 0.8, dur: 1.5 } };
    const got = sb.playBoard(board, now, { files, captions: {}, scenes: [scene] }, media);
    expect(got.scenes).toEqual([]);
    const film = got.inserts!.find((i) => i.picture.kind === 'video')!;
    expect(film).toMatchObject({ at: from + 0.8, dur: 1.5, picture: { from: 0 } });
    expect(film.box).toBeUndefined();
    expect(got.sources[(film.picture as { source: string }).source].light).toEqual([media.light('k', 0)]);
  });
  it('says a new title on the title card, and else what the card will really say', () => {
    const carded = { ...board, beats: board.beats.map((b, i) => (i ? b : { ...b, cards: [{ kind: 'title-card' as const, text: 'Words the engine wrote' }] })) };
    const card = (entries = {}) => {
      const doc = sb.pictured(carded, entries), now = sb.resolve(doc, words, entries);
      return sb.playBoard(doc, now, { files, captions: data.captions }, media).cards?.find((c) => c.look === 'title')?.title;
    };
    expect(card()).toBe('Words the engine wrote');
    expect(card({ title: 'A new name' })).toBe('A new name');
  });
  it('drops captions of what is cut away', () => {
    const text = (e = {}) => play(e).got.captions!.map((c) => c.lines[0]).join(' ');
    expect(text()).toContain('eleven years');
    expect(text({ [`beats/${A}/keep`]: { keep: false } })).not.toContain('eleven years');
  });
});

describe('shortening and moving', () => {
  const [a] = board.beats;
  const p = { t0: a.at.t0, t1: a.at.t1 };
  it('steps from word to word and stops before nothing is left', () => {
    const next = sb.step(a, words[A], p, 'start', 1)!;
    expect(next).toBe(words[A].words[1][1]);
    expect(sb.step(a, words[A], p, 'start', -1)).toBeNull();
    let t1: number | null = p.t1;
    let last = t1;
    while ((t1 = sb.step(a, words[A], { t0: p.t0, t1: last }, 'end', -1)) !== null) last = t1;
    expect(last - p.t0).toBeGreaterThanOrEqual(sb.PART_MIN_S);
  });
  it('steps by half seconds where nobody speaks', () => {
    const silent = { ...a, heard: { text: '', trims: [] }, at: { file: 'x', t0: 1, t1: 3.2 } } as sb.Beat;
    expect(sb.step(silent, undefined, { t0: 1, t1: 3.2 }, 'end', -1)).toBe(3);
    expect(sb.step(silent, undefined, { t0: 1, t1: 3.2 }, 'start', 1)).toBe(1.5);
  });
  it('snaps a dragged edge to the nearest word', () => {
    expect(sb.snap(a, words[A], p, 'end', words[A].words[3][2] + 0.05)).toBe(words[A].words[3][2]);
  });
  it('moves a part to a place, whatever the ranks are', () => {
    for (const flat of [false, true]) {
      const start = flat ? Object.fromEntries([A, B, C, D].map((id) => [`order/${id}`, { rank: 5 }])) : {};
      for (let to = 0; to < 4; to++) {
        const { parts } = sb.resolve(board, words, start);
        const ranks = sb.place(parts, B, to);
        const next = sb.resolve(board, words, { ...start, ...Object.fromEntries(Object.entries(ranks).map(([k, rank]) => [`order/${k}`, { rank }])) });
        expect(next.parts.filter((p) => p.keep).findIndex((p) => p.id === B)).toBe(to);
      }
    }
  });
});

describe('words', () => {
  it('explains the speech boundaries on a saved rules board, before the picture controls', () => {
    const first = { ...board.beats[0], title: '', why: '', heard: { text: 'The boat lay under the harbour', trims: [] },
      seen: { kind: 'scene' as const, shows: 'The picture has not been checked.' }, next: { join: 'none' } };
    const doc = { ...board, beats: [first, ...board.beats.slice(1)] };
    const b = new BoardSession(new Client({ base: location.href }), 'take', 'profile');
    b.answer = { state: 'ready', board: doc, words, captions: {}, log: { start: {}, operations: [] }, files } as unknown as sb.BoardAnswer;
    const view = render(BeatPanel, { b, id: A, onremove() {}, onback() {}, onmove() {}, onstep() {} });
    expect(view.getByText('Splitting before “Nobody knew who” keeps this part short without interrupting the voice.')).toBeTruthy();
    expect(view.getByText('Original footage')).toBeTruthy();
    expect([...view.container.querySelectorAll('dt')].slice(0, 3).map((dt) => dt.textContent)).toEqual(['Heard', 'Why', 'Seen']);
    view.unmount();
  });

  it('honours a written reason, actual cuts in the recording, and later decisions to remove or restore a part', () => {
    const [a, b, c, d] = board.beats;
    const parts = sb.resolve(board, words, {}).parts;
    const explain = (beat: sb.Beat, keep = beat.keep) => sb.whyOf(board, beat, { ...parts.find((p) => p.id === beat.id)!, keep });
    expect(explain(b)).toBe('The riddle that keeps you watching.');
    expect(explain({ ...a, from: 'rules', why: '', next: { join: 'cut', hide: true } })).toBe('Cutting after “for eleven years” skips 1.5 s of the same shot.');
    expect(explain({ ...c, why: '' })).toBe('The cut keeps the line together by skipping 0.1 s within it.');
    expect(explain({ ...d, why: '' })).toBe('Ending on “two old tractors” lets the speaker finish the sentence.');
    expect(explain({ ...a, why: '', heard: { text: '', trims: [] } })).toContain('3.5 s shot fits the running time');
    expect(explain(b, false)).toBe('You removed this part from the video.');
    expect(explain(board.left_out[0], true)).toBe('You brought this part back into the video.');
  });

  it('does not invent a speaker when returning to footage with no picture description', () => {
    const part = { ...board.beats[0], seen: undefined };
    const doc = sb.pictured({ ...board, beats: [part] }, sb.lay(part.id, []));
    expect(doc.beats[0].seen?.kind).toBe('scene');
    expect(sb.seenLines(doc.beats[0]).lines[0]).toBe('Original footage');
    expect(sb.seenLines({ ...part, seen: { kind: 'scene', shows: 'A boat.' } }).lines[0]).toBe('A boat');
  });

  it('says what is seen without file endings or keys', () => {
    expect(sb.seenLines(board.beats[1])).toEqual({ missing: true, lines: ['The old iron ring in the harbour wall', 'Until you have it: the speaker, on camera'] });
    expect(sb.seenLines(board.beats[2]).lines[0]).toBe('Your clip “low water”, from the word “water” on');
    expect(sb.seenLines(board.beats[0]).lines).toContain('Text on screen: “11 years”');
    expect(sb.nameOf(board.left_out[0])).toBe('So, hello and welcome.');
  });
  it('marks the words that are cut away', () => {
    const p = sb.resolve(board, words, { [`beats/${A}/end`]: { t1: 4.7 } }).parts.find((x) => x.id === A)!;
    const t = sb.tokens(board, board.beats[0], words[A], p);
    expect(t.map((x) => x.text).join(' ')).toBe(board.beats[0].heard.text);
    expect(t.filter((x) => x.out).map((x) => x.text)).toEqual(['eleven', 'years.']);
  });
  it('promises only what the board carries', () => {
    expect(sb.promiseOf(board, board.title)).toEqual({ titles: [], thumbnail: null });
    const more = { ...board, alternative_titles: ['One dry night', 'What the water hid'], thumbnail: { file: 'harbour.mov', time: 3, idea: 'the bare hull' } };
    expect(sb.promiseOf(more, 'One dry night').titles).toEqual([board.title, 'What the water hid']);
    expect(sb.promiseOf(more, board.title).thumbnail?.idea).toBe('the bare hull');
  });
});

it('undo and redo walk through the edits in any mix', () => {
  let rows: Operation[] = [];
  const base = { schema: 'rushes.edit_log/1', by: 'person', at: '2026-01-01T10:00:00Z' } as const;
  const edit = (op: string) => (rows = [...rows, { ...base, op, say: op, set: [{ entry: 'title', to: op }] }]);
  const back = (op: string, target: string) => (rows = [...rows, { ...base, op, undo: target }]);
  const next = () => sb.nextSteps(rows, addUp({}, rows).undone);
  rows = [{ ...base, op: 'pin', set: [{ entry: 'storyboard/x', to: { rev: 'r' } }] }];
  expect(next()).toEqual({ undo: null, redo: null });
  edit('one'); edit('two');
  back('u1', next().undo!); back('u2', next().undo!);
  expect(next()).toEqual({ undo: null, redo: 'u2' });
  back('r1', next().redo!);
  expect(next()).toEqual({ undo: 'one', redo: 'u1' });
  back('r2', next().redo!);
  expect(addUp({}, rows).entries.title).toBe('two');
  expect(next()).toEqual({ undo: 'two', redo: null });
  back('u3', 'one'); // from the history, out of order
  expect(addUp({}, rows).entries.title).toBe('two');
  edit('three');
  expect(next()).toEqual({ undo: 'three', redo: null });
});

it('why the approval waits is said in a sentence', () => {
  const odd = { id: 'a', n: 4, title: 'We measured it', what: 'unsupported' as const, why: 'no words are heard there' };
  const other = { id: 'b', n: 5, title: 'The end', what: 'changed' as const };
  expect(sb.whyAgain({ changes: [other] })).toBe('Changed since you approved it: “The end”. Only what depends on that is made again.');
  expect(sb.whyAgain({ changes: [odd] })).toBe('Part 4 (“We measured it”) does not fit the recording: no words are heard there. Change it, or approve it as it is.');
  expect(sb.whyAgain({ changes: [odd, { ...odd, id: 'c' }, other] })).toContain('1 more part has the same problem. Also changed: “The end”.');
  const item = { ...odd, what: 'item' as const }, question = 'Part 1: the card “Back” has no room beside the face. Continue without it?';
  const asks = { state: 'changed' as const, seen: '', at: null, by: null, question };
  expect(sb.whyAgain({ ...asks, changes: [item] })).toBe(question);
  expect(sb.approveLabel({ ...asks, changes: [item] })).toBe('Continue without it');
  expect(sb.approveLabel({ ...asks, changes: [item, item] })).toBe('Continue without them');
  expect(sb.whyAgain({ ...asks, changes: [other, item] })).toBe(`Changed since you approved it: “The end”. Only what depends on that is made again. ${question}`);
  expect(sb.approveLabel({ ...asks, changes: [other, item] })).toBe('Approve and build again');
});

describe('the pictures of a part', () => {
  const pic = (file: string, word: string, t: number, hold: number): sb.Seen => ({ kind: 'clip', file, from: 0, hold, start: { word, t } });
  const files: sb.PictureFile[] = [{ file: 'a.mp4', kind: 'clip', seconds: 1.2, of: 'this take' }, { file: 'map.png', kind: 'still', seconds: 0, of: 'the style' }];
  const id = board.beats[0].id;
  const at = (rows: sb.Seen[]) => {
    const doc = sb.pictured(board, sb.lay(id, rows));
    return { b: doc.beats[0], p: sb.resolve(doc, data.words, {}).parts.find((x) => x.id === id)! };
  };
  const starts = data.words[id].words.map((w: [string, number, number]) => w[1]);
  const three = [pic('a.mp4', 'one', starts[0], 0.6), pic('b.mp4', 'two', starts[3], 0.6), pic('c.mp4', 'three', starts[6], 0.6)];

  it('changes the second of three and leaves the others', () => {
    const { b, p } = at(three);
    const got = sb.swapPicture(b, p, 1, files[1]);
    expect(got.map((s) => s.file)).toEqual(['a.mp4', 'map.png', 'c.mp4']);
    expect(got[1]).toMatchObject({ kind: 'still', start: three[1].start });
    const { seen } = sb.lay(id, got)[`beats/${id}/seen`] as { seen: sb.Seen };
    expect(seen.more!.map((s) => s.file)).toEqual(['map.png', 'c.mp4']);
    expect(seen).not.toHaveProperty('otherwise');
  });
  it('moves one a word at a time, never over its neighbour', () => {
    const { b, p } = at([three[0], three[2]]);
    expect(sb.startPicture(b, p, data.words[id], 0, -1)).toBeNull();
    const back = sb.startPicture(b, p, data.words[id], 1, -1)!;
    expect(back[1].start!.t).toBe(starts[5]);
    expect(back[0]).toEqual(b.seen && expect.objectContaining({ file: 'a.mp4' }));
  });
  it('shows one longer only as far as the clip and the next picture go', () => {
    const { b, p } = at([three[0]]);
    expect(sb.holdPicture(b, p, files, 0, 0.5)![0].hold).toBe(1.1);
    expect(sb.holdPicture(b, p, files, 0, 5)![0].hold).toBe(1.2);
    expect(sb.holdPicture(b, p, files, 0, -5)![0].hold).toBe(0.5);
  });
  it('adds one where nothing is shown yet', () => {
    const { b, p } = at([pic('a.mp4', 'one', starts[0], 1)]);
    const got = sb.addPicture(b, p, data.words[id], files[1])!;
    expect(got).toHaveLength(2);
    expect(sb.inPart(p, got[1].start!.t)).toBeGreaterThanOrEqual(1);
    expect(sb.addPicture(at([pic('m.png', 'one', starts[0], 60)]).b, p, data.words[id], files[1])).toBeNull();
  });
  it('answers for each picture on its own where two inserts of the style show one file', () => {
    const say = (k: number) => data.words[id].words[k][0].toLowerCase().replace(/[^a-z']/g, '');
    const run: [number, number][] = [[0, 1900], [1, 2000]];
    const map: sb.PictureFile = { file: 'm.mp4', kind: 'clip', seconds: 20, of: 'the style', fit: { layout: 'screen' }, fits: [
      { insert: 'alone', phrases: [['nobody']], fit: { layout: 'screen' } }, { insert: 'both', phrases: [[say(3), say(4)]], fit: { layout: 'screen+cam', run, window: 'end' } }] };
    const { b, p } = at([pic('m.mp4', 'one', starts[0], 0.6), { ...pic('m.mp4', 'x', starts[3], 0.6), insert: 'both' }]);
    const shown = sb.laidOver(b, p);
    expect(shown.map((x) => sb.speakerStays(x.seen, [map]))).toEqual([false, true]);
    expect(shown.map((x) => sb.partShown(x, [map])!.years)).toEqual([null, [1900, 1903]]);
    // added by hand over the words of the second: it is that one, and starts where that one says
    const one = at([pic('a.mp4', 'one', starts[0], 1)]);
    const said = { ...data.words[id], words: data.words[id].words.filter((w: [string, number, number]) => w[1] <= starts[0] || w[1] >= starts[3]) };
    const rows = sb.addPicture(one.b, one.p, said, map)!;
    expect(rows[1].insert).toBe('both');
    const got = sb.inTime(one.b, one.p, said, [map], rows, 1);
    expect(got[1].from! + got[1].hold!).toBeCloseTo(20, 1);
    expect(sb.swapPicture(at([pic('a.mp4', 'x', starts[3], 1)]).b, one.p, 0, map, data.words[id])[0].insert).toBe('both');
  });
  it('taking the last one away shows what was filmed', () => {
    expect(sb.lay(id, [])).toEqual({ [`beats/${id}/seen`]: { seen: { kind: 'filmed' } } });
    expect(sb.pictured(sb.pictured(board, sb.lay(id, three)), sb.lay(id, [])).beats[0].seen).toEqual(board.beats[0].seen);
  });
});

it('cuts a name and a title by whole characters', () => {
  const b = { title: '', heard: { text: 'a'.repeat(33) + '😀 and more words' }, at: { file: 'x.mov', t0: 0 } } as unknown as sb.Beat;
  expect(sb.nameOf(b)).toBe('a'.repeat(33) + '😀…');
  expect(sb.upTo('😀😀😀', 2)).toBe('😀😀');
});
it('lists an offer until it is taken or left', () => {
  const to = { seen: { kind: 'clip', file: 'x.mp4', from: 0, hold: 1 } };
  const offer = (id: string, set: unknown[]) => ({ id, set }) as unknown as sb.Offer;
  const rows = [offer('a', [{ entry: 'beats/x/seen', to }]), offer('b', [])];
  const left = (entries: Record<string, unknown>) => sb.openOffers(rows, entries).map((o) => o.id);
  expect(left({})).toEqual(['a', 'b']);
  expect(left({ 'offers/b': { left: true } })).toEqual(['a']);
  expect(left({ 'beats/x/seen': structuredClone(to) })).toEqual(['b']);
  expect(left({ 'beats/x/seen': { seen: { kind: 'filmed' } } })).toEqual(['a', 'b']);
});

describe('a page on a part', () => {
  const id = data.board.beats[0].id;
  const base = data.board.beats[0];
  const b = { ...base, seen: { kind: 'speaker' as const } } as sb.Beat;
  const p = sb.resolve(data.board as sb.BoardDoc, data.words, {}).parts.find((x) => x.id === id)!;
  const shot: sb.PageShot = { file: 'page-a.png', address: 'https://www.example.org/x', title: 'Tides', day: '2026-01-01', look: 'dark', kind: 'page', from: { id: 'a', area: [], line: 1 }, sharp: true };
  const words = sb.wordsToStart(b, p, data.words[id]);
  it('starts on the chosen word and says what it is', () => {
    const [one] = sb.pageAt(b, p, shot, words[1])!;
    expect(one).toMatchObject({ kind: 'still', file: 'page-a.png', start: words[1], shows: 'The page “Tides” (example.org, 2026-01-01)' });
    expect(sb.pageShows({ ...shot, address: '' })).toContain('your screenshot');
    // as the server cuts it (`shows` in src/rushes/storyboard/pages.py): an emoji stays whole or goes
    const long = 'a'.repeat(79) + '😀' + 'b';
    expect(sb.pageShows({ ...shot, title: long })).toBe(`The page “${'a'.repeat(79)}😀” (example.org, 2026-01-01)`);
  });
  it('takes the place of the picture on that word, or of the one that is changed', () => {
    const first = { ...b, seen: { ...sb.pageAt(b, p, shot, words[0])![0], hold: 1.2, otherwise: { kind: 'speaker' as const } } } as sb.Beat;
    expect(sb.pageAt(first, p, { ...shot, file: 'page-b.png' }, words[0])!.map((s) => s.file)).toEqual(['page-b.png']);
    const moved = sb.pageAt(first, p, { ...shot, file: 'page-b.png' }, words[2], 0)!;
    expect(moved.map((s) => [s.file, s.hold])).toEqual([['page-b.png', 1.2]]);
  });
  it('is not offered on a word that has no second left', () => {
    expect(words.every((w) => p.s - sb.inPart(p, w.t) >= 1)).toBe(true);
    expect(sb.pageAt(b, p, shot, { word: 'x', t: p.t1 - 0.3 })).toBeNull();
  });
  it('keeps both pictures after moving them later and reframing the last half second', () => {
    const part: sb.Part = { ...p, t0: 0, t1: 8, s: 8, spans: [[0, 8]] };
    const said: sb.Said = { before: null, after: null, words: Array.from({ length: 16 }, (_, k) => [String(k), k / 2, k / 2 + 0.3]) };
    const first: sb.Seen = { kind: 'still', file: 'photo.png', hold: 0.5, start: { word: '13', t: 6.5 } };
    const page: sb.Seen = { ...first, file: shot.file, start: { word: '14', t: 7 } };
    const laid = (rows: sb.Seen[]) => sb.pictured(board, sb.lay(id, rows)).beats[0];
    let beat = { ...laid([first, page]), at: { ...b.at, t0: 0, t1: 8 }, heard: { text: '', trims: [] } } as sb.Beat;
    for (const i of [1, 0]) beat = { ...beat, seen: laid(sb.startPicture(beat, part, said, i, 1)!).seen };
    const old = sb.laidOver(beat, part)[1].seen;
    expect(old.start?.t).toBe(7.5);
    const choices = sb.wordsToStart(beat, part, said, old);
    expect(choices).toContainEqual(old.start);
    const saved = sb.pageAt(beat, part, { ...shot, file: 'new.png' }, old.start!, 1)!;
    expect(sb.laidOver(laid(saved), part).map((x) => [x.seen.file, x.at, x.end])).toEqual([
      ['photo.png', 7, 7.5], ['new.png', 7.5, 8],
    ]);
  });
  it('refuses to move a page onto another picture or replace a missing row', () => {
    const beat: sb.Beat = { ...b, seen: { kind: 'still', file: 'photo.png', start: words[0], more: [{ kind: 'still', file: shot.file, start: words[2] }] } };
    expect(sb.pageAt(beat, p, shot, words[0], 1)).toBeNull();
    expect(sb.pageAt(beat, p, shot, words[1], 2)).toBeNull();
  });
  it('keeps the exact start and length even without a matching word', () => {
    for (let k = 0; k < 20; k++) {
      const start = k ? { word: 'then', t: p.t0 + k / 19 } : undefined;
      const old: sb.Seen = { kind: 'still', file: shot.file, start, hold: 0.5 + k / 20 };
      const beat = { ...b, seen: old };
      const on = sb.wordsToStart(beat, p, undefined, old).find((w) => w.t === (start?.t ?? p.t0))!;
      const [changed] = sb.pageAt(beat, p, shot, on, 0)!;
      expect([changed.start, changed.hold]).toEqual([start, old.hold]);
    }
  });
  it('moves a part as the server does (tests/test_pages.py has the same numbers)', () => {
    const page = { width: 1280, height: 5000, frame: [1280, 720], zoom: 2.5 } as sb.WebPage;
    expect(sb.fitArea(page, 1205, 4905, 10)).toEqual([768, 4712, 512, 288]);
    expect(sb.fitArea(page, 2450, 0, 5000)).toEqual([0, 0, 1280, 720]);
  });
});
