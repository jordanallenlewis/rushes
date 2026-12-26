import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { CONNECTION, Notices } from '../../src/lib/notices.svelte';

let s: Notices;
beforeEach(() => { vi.useFakeTimers(); document.cookie = 'rushes_notices_off=; max-age=0; path=/'; localStorage.clear(); s = new Notices(); });
afterEach(() => vi.useRealTimers());
const card = (key: string, later = vi.fn(), main = vi.fn()) => { const id = s.post({ key, weight: 'card', title: key, text: key, main: { label: 'Go', run: main }, later: { label: 'Later', run: later } }); return { id, later, main }; };

it('closing a card is its Later; it stays in the list with its action', () => {
  const c = card('a');
  expect(s.unread).toBe(1);
  s.dismiss(c.id);
  expect(c.later).toHaveBeenCalledOnce();
  expect(s.cards[0].leaving).toBe(true);
  vi.advanceTimersByTime(500);
  expect(s.cards).toEqual([]);
  expect(s.list[0].answered).toBe(false);
  s.answer(c.id);
  expect(c.main).toHaveBeenCalledOnce();
  s.answer(c.id);
  expect(c.main).toHaveBeenCalledOnce();
});

it('an answer that turns into progress keeps the card where it is', () => {
  const id = s.post({ key: 'm', weight: 'card', text: 'x', main: { label: 'Download', run: () => s.post({ key: 'm', weight: 'progress', urgent: true, text: 'going' }) } });
  s.answer(id);
  vi.advanceTimersByTime(500);
  expect(s.cards.map((n) => [n.id, n.text, n.leaving])).toEqual([[id, 'going', false]]);
});

it('progress that was hidden goes on in the list, and its end is said', () => {
  const id = s.post({ key: 'p', weight: 'progress', urgent: true, text: 'one' });
  s.dismiss(id);
  vi.advanceTimersByTime(500);
  s.post({ key: 'p', weight: 'progress', urgent: true, text: 'two' });
  expect(s.cards).toEqual([]);
  expect(s.list[0].text).toBe('two');
  s.clear();
  expect(s.list).toHaveLength(1);
  s.post({ key: 'p', tone: 'ok', text: 'done' });
  expect(s.cards[0].text).toBe('done');
});

it('what is no longer true leaves the screen and the list', () => {
  card('a');
  s.withdraw('a');
  expect(s.cards[0].leaving).toBe(true);
  vi.advanceTimersByTime(500);
  expect(s.list).toEqual([]);
});

it('the open list takes the cards away and marks all as read', () => {
  card('a');
  s.show();
  expect([s.cards.length, s.unread]).toEqual([0, 0]);
  card('b');
  expect(s.unread).toBe(0);
  s.show(false);
  expect(s.cards.map((n) => n.key)).toEqual(['b', 'a']);
});

it('remembers the kinds that are switched off', () => {
  s.setOff('devices', true);
  expect(new Notices().off).toEqual(['devices']);
  s.setOff('devices', false);
  expect(new Notices().off).toEqual([]);
});

it('what finds no place on a page is in the list with its mark, and is said below', () => {
  const c = card('a');
  s.putAside(c.id);
  expect([s.cards.length, s.unread, s.last]).toEqual([0, 1, 'a. a']);
  expect(c.later).not.toHaveBeenCalled();
  const saved = s.post({ tone: 'ok', text: 'Saved' });
  s.putAside(saved);
  expect([s.unread, s.last]).toEqual([1, 'Saved']); // a plain confirmation needs no mark
  s.putAside(s.post({ tone: 'error', text: 'Could not pause' }));
  expect(s.unread).toBe(2);
});

it('the lost connection is one notice, and goes when it is withdrawn', () => {
  for (let i = 0; i < 5; i++) { s.disconnected('Rushes did not answer.', 'Try again.'); vi.advanceTimersByTime(20_000); }
  expect(s.list.map((n) => [n.key, n.times])).toEqual([[CONNECTION, 1]]);
  s.withdraw(CONNECTION);
  vi.advanceTimersByTime(500);
  expect(s.list).toEqual([]);
  s.disconnected('Rushes did not answer.', 'Try again.');
  expect(s.cards).toHaveLength(1);
});

it('"Not now" takes an offer out of the list', () => {
  const later = vi.fn();
  const id = s.post({ key: 'm', topic: 'models', weight: 'card', text: 'x', later: { label: 'Not now', run: later } });
  expect([s.cards.length, s.unread]).toEqual([0, 1]);
  s.dismiss(id);
  expect(later).toHaveBeenCalledOnce();
  expect(s.list).toEqual([]);
});
