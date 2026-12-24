import { describe, expect, it } from 'vitest';
import { add, crowdedOut, fits, howFar, life, MAX_KEPT, ofBytes, places, shown, spoken, swiped, type Notice, type NoticeInput } from '../../src/lib/noticeModel';

let id = 0;
const said = (...all: NoticeInput[]): Notice[] => all.reduce<Notice[]>((l, n) => add(l, n, ++id, id), []);
const card = (key: string, more: Partial<NoticeInput> = {}): NoticeInput => ({ key, weight: 'card', title: key, text: key, ...more });

describe('the list', () => {
  it('has the newest first and counts the same thing said twice', () => {
    const l = said({ text: 'a' }, { text: 'b' }, { text: 'a' });
    expect(l.map((n) => [n.text, n.times])).toEqual([['a', 2], ['b', 1]]);
  });
  it('updates one with a key in its place, and takes its new weight', () => {
    const l = said(card('u'), { text: 'x' }, { key: 'u', weight: 'progress', text: 'going' });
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
  it('holds a patient one while something plays or asks', () => {
    const l = said(card('a', { patient: true }), card('b'));
    expect(shown(l.slice(1), 3, true)).toEqual([]);
    expect(shown(l.slice(1), 3, false)).toHaveLength(1);
    expect(shown(l, 3, false).map((n) => n.key)).toEqual(['b']); // nor beside another card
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
