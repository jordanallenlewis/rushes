import { afterEach, beforeEach, expect, it, vi } from 'vitest';

beforeEach(() => { vi.useFakeTimers(); vi.resetModules(); localStorage.clear(); });
afterEach(() => void vi.useRealTimers());
const load = () => import('../../src/lib/typed');

it('is there at once on this page, after a rest in the browser, and gone when it is cleared', async () => {
  const { keepTyped, readTyped, typedKey, TYPED_MS } = await load();
  const key = typedKey('a', 'vlog', 'note');
  keepTyped(key, { text: 'Tighter', at: 0.26 });
  expect(readTyped(key)).toEqual({ text: 'Tighter', at: 0.26 });
  expect(localStorage.length).toBe(0);
  vi.advanceTimersByTime(TYPED_MS);
  expect(localStorage.length).toBe(1);
  vi.resetModules();
  const other = await load(); // a new tab
  expect(other.readTyped(key)).toEqual({ text: 'Tighter', at: 0.26 });
  expect(other.readTyped(typedKey('b', 'vlog', 'note'))).toBeNull();
  keepTyped(key, null);
  expect(localStorage.length).toBe(0);
  expect(readTyped(key)).toBeNull();
});
it('writes what waits when the page goes away, and lives without room in the browser', async () => {
  const { keepTyped, readTyped } = await load();
  keepTyped('k', 'half a sen');
  window.dispatchEvent(new Event('pagehide'));
  expect(localStorage.getItem('k')).toBe('"half a sen"');
  const full = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('full'); });
  keepTyped('k', 'half a sentence');
  vi.runAllTimers();
  expect(readTyped('k')).toBe('half a sentence');
  full.mockRestore();
});
