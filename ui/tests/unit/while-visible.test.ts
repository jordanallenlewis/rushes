import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { whileVisible } from '../../src/lib/whileVisible';

let hidden = false;
const see = (now: boolean) => { hidden = !now; document.dispatchEvent(new Event('visibilitychange')); };

beforeEach(() => {
  vi.useFakeTimers();
  hidden = false;
  vi.spyOn(document, 'hidden', 'get').mockImplementation(() => hidden);
});
afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); });

it('rests while the page is hidden and catches up once when it is seen again', () => {
  const run = vi.fn();
  const stop = whileVisible(run, 1000);
  vi.advanceTimersByTime(2000);
  expect(run).toHaveBeenCalledTimes(2);
  see(false);
  vi.advanceTimersByTime(60_000);
  expect(run).toHaveBeenCalledTimes(2);
  see(true);
  expect(run).toHaveBeenCalledTimes(3);
  stop();
  see(true);
  vi.advanceTimersByTime(5000);
  expect(run).toHaveBeenCalledTimes(3);
});
