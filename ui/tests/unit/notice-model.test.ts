import { describe, expect, it } from 'vitest';
import { add, crowdedOut, fits, floats, howFar, life, MAX_KEPT, ofBytes, places, shown, spoken, swiped, type Notice, type NoticeInput } from '../../src/lib/noticeModel';

let id = 0;
const said = (...all: NoticeInput[]): Notice[] => all.reduce<Notice[]>((l, n) => add(l, n, ++id, id), []);
const card = (key: string, more: Partial<NoticeInput> = {}): NoticeInput => ({ key, weight: 'card', title: key, text: key, ...more });

describe('the list', () => {
  it('has the newest first and counts the same thing said twice', () => {
    const l = said({ text: 'a' }, { text: 'b' }, { text: 'a' });
    expect(l.map((n) => [n.text, n.times])).toEqual([['a', 2], ['b', 1]]);
  });
  it('updates one with a key in its place, and takes its new weight', () => {
    const l = said(card('u'), { text: 'x' }, { key: 'u', weight: 'progress', urgent: true, text: 'going' });
    expect(l.map((n) => n.text)).toEqual(['x', 'going']);
    expect(l[1].weight).toBe('progress');
  });
  it('keeps a kind that is switched off in the list only, but never an error', () => {
    const l = add(add([], { text: 'a', topic: 'devices' }, 1, 1, ['devices']), { text: 'b', topic: 'devices', tone: 'error' }, 2, 2, ['devices']);
    expect(l.map((n) => [n.text, n.live, n.read])).toEqual([['b', true, false], ['a', false, true]]);
  });
  it('drops the oldest, never one that still waits', () => {
    let l = said(card('old'));
    for (let i = 0; i < MAX_KEPT + 5; i++) l = add(l, { text: `${i}`, quiet: true }, ++id, id);
    expect(l).toHaveLength(MAX_KEPT + 1);
    expect(l.at(-1)!.key).toBe('old');
  });
});

describe('the stack', () => {
  it('shows three at most; a confirmation without a place is not said late', () => {
    const l = said({ text: 'note' }, card('a'), card('b'), card('c'));
    expect(shown(l).map((n) => n.key)).toEqual(['c', 'b', 'a']);
    expect(crowdedOut(l).map((n) => n.text)).toEqual(['note']);
    expect(shown(l, 1).map((n) => n.key)).toEqual(['c']);
  });
  it('places them under each other and closes the gap of one that leaves', () => {
    const l = [{ id: 1, leaving: false }, { id: 2, leaving: true }, { id: 3, leaving: false }];
    expect(places(l, { 1: 50, 2: 80, 3: 60 }, 8)).toEqual({ 1: 0, 2: 58, 3: 58 });
    expect(fits(l, { 1: 50, 2: 80, 3: 60 }, 8, 118)).toBe(2);
    expect(fits(l, { 1: 50, 2: 80, 3: 60 }, 8, 117)).toBe(1);
    expect(fits(l, { 1: 500 }, 8, 10)).toBe(1);
  });
});

it('only a confirmation leaves by itself, later when there is something to press or an error to read', () => {
  const n = (x: Partial<Notice>) => life({ weight: 'note', tone: 'ok', main: undefined, fix: undefined, link: undefined, ...x });
  const main = { label: 'Undo', run: () => undefined };
  expect([n({}), n({ tone: 'error' }), n({ main }), n({ weight: 'card' }), n({ weight: 'progress' })]).toEqual([4000, 9000, 12000, null, null]);
});

it('a swipe closes by its distance or its speed, only to the right', () => {
  expect([swiped(100, 0), swiped(30, 0.6), swiped(30, 0.1), swiped(-200, -2)]).toEqual([true, true, false, false]);
});

it('words', () => {
  expect(ofBytes(120e6, 340e6)).toBe('120 of 340 MB');
  expect(ofBytes(1.2e9, 3e9)).toBe('1.2 of 3.0 GB');
  expect(ofBytes(5e6, 0)).toBe('5 MB');
  expect(howFar({ done: 5, total: 0, text: '' })).toBeNull();
  expect(spoken({ title: 'A', text: 'b.', fix: 'c', weight: 'card' })).toBe('A. b. c.');
});

describe('what may lie over a page', () => {
  it('is how something ended, what waits, and the answer to what was just done; never an offer', () => {
    const yes: NoticeInput[] = [
      { text: 'Saved' }, { text: 'Could not pause', tone: 'error' }, { topic: 'runs', tone: 'ok', text: 'Film is finished.' }, { topic: 'runs', weight: 'card', text: 'Film waits for you' },
      { topic: 'updates', tone: 'ok', text: 'Rushes 0.5.0 is installed.' }, { topic: 'updates', tone: 'error', weight: 'card', text: 'The update was not downloaded' }, { topic: 'updates', weight: 'progress', urgent: true, text: 'Rushes restarts in 8 s' },
    ];
    const no: NoticeInput[] = [
      { topic: 'models', weight: 'card', text: 'Cleaner cuts between words' }, { topic: 'updates', weight: 'card', text: 'Rushes 0.5.0 is ready' }, { topic: 'devices', text: 'Desk is back' }, { topic: 'storage', weight: 'card', text: 'Little space is left' },
      { topic: 'styles', text: 'newer' }, { weight: 'progress', text: 'Downloading' }, { text: 'seen here', quiet: true },
    ];
    expect(yes.map(floats)).toEqual(yes.map(() => true));
    expect(no.map(floats)).toEqual(no.map(() => false));
    for (const n of no) expect(shown(said(n))).toEqual([]);
  });
});

it('the mark comes with an offer, and not again with the same words or the next step of a download', () => {
  const offer: NoticeInput = { key: 'model', topic: 'models', weight: 'card', title: 'Cleaner cuts', text: 'x' };
  let l = said(offer);
  expect(l[0].read).toBe(false);
  l = l.map((n) => ({ ...n, read: true }));
  l = add(l, { ...offer, main: { label: 'other', run: () => undefined } }, 90, 90);
  expect([l[0].read, l[0].main?.label]).toEqual([true, 'other']);
  l = add(l, { key: 'model', weight: 'progress', title: 'Downloading', text: 'a' }, 91, 91).map((n) => ({ ...n, read: true }));
  expect(add(l, { key: 'model', weight: 'progress', title: 'Downloading', text: 'b' }, 92, 92)[0].read).toBe(true);
  expect(add(l, { key: 'model', weight: 'card', topic: 'app', tone: 'error', text: 'It stopped' }, 93, 93)[0].read).toBe(false);
});

it('one line of a card leaves after a while, the whole card waits', () => {
  expect([life({ weight: 'card', tone: 'info' }), life({ weight: 'card', tone: 'info' }, true), life({ weight: 'progress', tone: 'info' }, true)]).toEqual([null, 12000, null]);
});
