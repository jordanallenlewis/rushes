import { readFileSync } from 'node:fs';
import { cleanup, fireEvent, render } from '@testing-library/svelte';
import BeatPictures from '../../src/components/BeatPictures.svelte';
import MakePicture from '../../src/components/MakePicture.svelte';
import { BoardSession } from '../../src/lib/boardSession.svelte';
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { about, checkedText, costText, groupsOf, jobShare, jobText, placeOf, timeText, useVersion, type MadeJob, type MadePicture, type Service } from '../../src/lib/madePictures';
import { pictured, resolve, type BoardAnswer, type BoardDoc, type Words } from '../../src/lib/storyboard';

const data = JSON.parse(readFileSync('../tests/data/storyboard-edits.json', 'utf8')) as { board: BoardDoc; words: Words };
const A = data.board.beats[0].id;
const v = (file: string, job = 'one', more: Partial<MadePicture> = {}) => ({ file, job, part: A, kind: 'clip', seconds: 4, request: 'Fog', like: null, ...more }) as MadePicture;
const service: Service = { id: 's', name: 'S', model: '', place: 'here', computer: 'this computer', local: true, ready: true, why: '', each_s: 40, most_s: 1800, cost: { kind: 'free' }, style: false };
const on = (seen?: unknown) => {
  const doc = seen ? pictured(data.board, { [`beats/${A}/seen`]: { seen } }) : data.board;
  return { beat: doc.beats[0], part: resolve(doc, data.words, {}).parts.find((p) => p.id === A)! };
};

describe('what it takes, in words', () => {
  it('says time, place and cost', () => {
    expect(timeText(service, 3)).toBe('About 2 min for 3');
    expect(timeText({ ...service, each_s: null }, 3)).toBe('Not timed yet, at most 30 min each');
    expect([about(3), about(40), about(5400)]).toEqual(['about 5 s', 'about 40 s', 'about 1.5 h']);
    expect(placeOf({ place: 'paired', computer: 'Studio PC' })).toBe('on Studio PC');
    expect(costText({ kind: 'priced', each: 0.04, currency: 'EUR' }, 3)).toBe('Costs 0.12 EUR');
    expect(costText({ kind: 'priced' }, 3)).toBe('The service has no price listed');
    expect(costText({ kind: 'free' }, 3)).toBe('Free');
    expect(costText({ kind: 'unknown' }, 3)).toBe('May cost money. Your style does not say how much');
    expect(checkedText({ model: '', letters: true, why: 'No AI model that sees pictures answered.' })).toBe('Checked for writing and jumps only. No AI model that sees pictures answered.');
    expect(checkedText({ model: '', letters: false, jumps: false, why: 'It was stopped before anything looked at it.' })).toBe('Not checked. It was stopped before anything looked at it.');
    expect(checkedText({ model: '', letters: true, jumps: false, why: 'The AI model could not look at it.' })).toBe('Checked for writing only. The AI model could not look at it.');
  });
  it('shows totals below one cent', () => {
    for (const each of [0.001, 0.0007, 0.00005, 0.0001, 0.002]) {
      for (const n of [1, 2, 3, 4]) {
        const [, amount, currency] = costText({ kind: 'priced', each, currency: 'USD' }, n).split(' ');
        expect(currency).toBe('USD');
        expect(Number(amount)).toBeCloseTo(each * n, 10);
      }
    }
  });
  it('says how far it is', () => {
    const j = { state: 'running', now: 2, versions: 3, share: 0.5, each_s: 60 } as MadeJob;
    expect(jobText(j)).toBe('Making 2 of 3, 50%, about 2 min left');
    expect(jobShare(j)).toBe(0.5);
    expect(jobText({ ...j, state: 'waiting', name: 'S' })).toBe('Waiting for its turn');
  });
});

describe('versions', () => {
  it('stand together by request, the newest first', () => {
    const all = [v('a.mp4'), v('b.mp4', 'two'), v('c.mp4'), v('d.mp4', 'one', { part: 'other' })];
    expect(groupsOf(all, A).map((g) => g.rows.map((r) => r.file))).toEqual([['b.mp4'], ['a.mp4', 'c.mp4']]);
  });
  it('fits a first picture to a short part', () => {
    const { beat, part } = on();
    for (const kind of ['still', 'drawing', 'clip'] as const) {
      const picture = v('fog', 'one', { kind });
      for (const s of [0.5, 0.501, 0.55, 0.6, 0.75, 0.875, 0.999, 1]) {
        const t1 = part.t0 + s;
        const edit = useVersion(beat, { ...part, t1, spans: [[part.t0, t1]], s }, data.words[A], picture, [picture]);
        expect(edit?.rows).toMatchObject([{ file: 'fog', hold: s }]);
      }
    }
  });
  it('one goes on a free place, and another takes its place', () => {
    const all = [v('a.mp4'), v('b.mp4')];
    const free = on();
    const first = useVersion(free.beat, free.part, data.words[A], all[0], all)!;
    expect(first.instead).toBeNull();
    expect(first.rows).toMatchObject([{ file: 'a.mp4', kind: 'clip', shows: 'Fog' }]);
    const there = on(first.rows[0]);
    const second = useVersion(there.beat, there.part, data.words[A], all[1], all)!;
    expect(second.rows.map((r) => r.file)).toEqual(['b.mp4']);
    expect(second.instead).toBe('Fog');
    expect(second.rows[0].start).toEqual(first.rows[0].start);
    expect(useVersion(there.beat, there.part, data.words[A], all[0], all)).toBeNull(); // it is in the video
  });
});

describe('moving a picture', () => {
  afterEach(cleanup);
  it.each([
    [60, 0, 0, 0.47, false], [59.94, 0, 0, 0.474, false], [60, 0, 0, 0.48, true], [30, 0, 0, 0.47, true], [null, 0, 0, 0.47, false],
    [60, 0.2, 0.86, 1.34, false], [59.94, 0.2, 0.86, 1.34, false],
    [60, 0.2, 0.88, 1.36, true], [59.94, 0.2, 0.88, 1.36, true],
    [60, 0.18, 0.84, 1.31, true], [null, 0.18, 0.84, 1.31, false],
  ] as const)('checks the frames at %s fps from a first word at %s and pictures at %s and %s', async (fps, t0, fresh, coffee, fits) => {
    const beat = { ...data.board.beats[0], at: { file: 'coffee.mov', t0, t1: 3 } };
    const words: Words = { [A]: { before: null, after: null, words: [['Fresh', fresh, coffee], ['coffee', coffee, 1.8], ['in', 1.8, 2]] } };
    if (t0) words[A].words.unshift(['I', t0, 0.38], ['love', 0.38, fresh]);
    const seen = { kind: 'still', file: 'cup.png', hold: 3, ...(fresh && { start: { word: 'Fresh', t: fresh } }),
      more: [{ kind: 'still', file: 'beans.png', start: { word: 'in', t: 1.8 }, hold: 1 }] };
    const b = new BoardSession({} as never, 'take', 'profile');
    b.answer = { state: 'ready', board: pictured({ ...data.board, beats: [beat], left_out: [] }, { [`beats/${A}/seen`]: { seen } }),
      out_fps: fps, words, files: {}, log: { start: {}, operations: [] } } as unknown as BoardAnswer;
    b.edit = vi.fn();
    const { getByText } = render(BeatPictures, { b, id: A });
    await fireEvent.click(getByText('beans'));
    const earlier = getByText('Earlier');
    expect(earlier).toHaveProperty('disabled', !fits);
    if (!fits) expect(getByText(fps ? /too little time for the previous picture/ : /frame rate/)).toBeVisible();
    await fireEvent.click(earlier);
    expect(b.edit).toHaveBeenCalledTimes(fits ? 1 : 0);
  });
});

describe('using a picture again', () => {
  beforeAll(() => { HTMLTextAreaElement.prototype.scrollIntoView = vi.fn(); });
  afterAll(() => { Reflect.deleteProperty(HTMLTextAreaElement.prototype, 'scrollIntoView'); });
  afterEach(cleanup);
  function show(newer: number, missing = false, { beat, part, words } = { ...on(), words: data.words }) {
    const photo = (file: string) => v(file, file, { kind: 'still', part: 'other', request: file });
    const pictures = [
      ...(missing ? [] : [photo('sea')]),
      v('fog', 'one', { kind: 'still', like: 'sea', doubts: [], looked: { model: 'eyes', letters: false, why: '' } }),
      ...Array.from({ length: newer }, (_, i) => photo(String(i))),
    ];
    const act = vi.fn();
    const plan = { kinds: { still: { services: [service], look: '' } } };
    const b = {
      beats: new Map([[A, beat]]), now: { parts: [part] }, answer: { words }, edit: vi.fn(), media: { still: () => 'photo' },
      made: { pictures, act, seen: vi.fn(), job: vi.fn() },
      client: { storyboardPictures: async () => ({ plan }), storyboardRequest: async () => ({}) },
    } as unknown as BoardSession;
    return { act, edit: b.edit, ...render(MakePicture, { b, id: A }) };
  }
  it.each(Array.from({ length: 20 }, (_, i) => i + 1))('uses a photo on a half-second word at %i s', async t0 => {
    const t1 = t0 + 0.5;
    const beat = { ...data.board.beats[0], at: { file: 'harbour.mov', t0, t1: t0 + 1.5 } };
    const words: Words = { [A]: { before: null, after: null, words: [['Coffee?', t0, t1], ['Yes,', t1, t0 + 1], ['please.', t0 + 1, t0 + 1.5]] } };
    const [part] = resolve({ ...data.board, beats: [beat], left_out: [] }, words, { [`beats/${A}/end`]: { t1 } }).parts;
    const { edit, getByText, queryByRole } = show(0, false, { beat, part, words });
    await fireEvent.click(getByText('Use it'));
    expect(edit).toHaveBeenCalledWith(expect.any(String), {
      [`beats/${A}/seen`]: { seen: expect.objectContaining({ file: 'fog', start: { word: 'Coffee', t: t0 }, hold: 0.5 }) },
    });
    expect(queryByRole('alert')).toBeNull();
  });
  it('explains when the picture cannot fit without changing the edit', async () => {
    const { beat, part } = on();
    const { edit, getByText, getByRole } = show(0, false, { beat, part: { ...part, s: 0.4 }, words: data.words });
    await fireEvent.click(getByText('Use it'));
    expect(edit).not.toHaveBeenCalled();
    expect(getByRole('alert')).toHaveTextContent('There is no room for this picture on this part.');
  });
  it.each(Array.from({ length: 20 }, (_, i) => i))('keeps the chosen look with %i other photos', async newer => {
    const { act, getByText, findByTitle } = show(newer);
    await fireEvent.click(getByText('Make others'));
    expect(await findByTitle('sea')).toHaveAttribute('aria-pressed', 'true');
    await fireEvent.click(getByText('Make 3 photos'));
    expect(act).toHaveBeenCalledWith(expect.objectContaining({ like: 'sea' }));
  });
  it('waits for a choice if the picture is gone', async () => {
    const { getByText, findByText, getByRole } = show(6, true);
    await fireEvent.click(getByText('Make others'));
    expect(await findByText('Make 3 photos')).toBeDisabled();
    expect(getByRole('alert')).toHaveTextContent('choose another look or select None');
    await fireEvent.click(getByText('None'));
    expect(getByText('Make 3 photos')).toBeEnabled();
  });
});
