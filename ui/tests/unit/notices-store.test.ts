import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { Notices } from '../../src/lib/notices.svelte';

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
  const id = s.post({ key: 'm', weight: 'card', text: 'x', main: { label: 'Download', run: () => s.post({ key: 'm', weight: 'progress', text: 'going' }) } });
  s.answer(id);
  vi.advanceTimersByTime(500);
  expect(s.cards.map((n) => [n.id, n.text, n.leaving])).toEqual([[id, 'going', false]]);
});

it('progress that was hidden goes on in the list, and its end is said', () => {
  const id = s.post({ key: 'p', weight: 'progress', text: 'one' });
  s.dismiss(id);
  vi.advanceTimersByTime(500);
  s.post({ key: 'p', weight: 'progress', text: 'two' });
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

it('forgetting an account clears even a dismissed notice after the list is cleared', () => {
  const id = s.post({ key: 'account-signin', text: 'Signed in as paper-boat' });
  s.dismiss(id);
  expect(s.last).toContain('paper-boat');
  s.clear();
  s.forget('account-signin');
  vi.advanceTimersByTime(500);
  expect(s.last).toBeNull();
  expect(s.list).toEqual([]);
  expect(JSON.stringify(localStorage)).not.toContain('paper-boat');
});
