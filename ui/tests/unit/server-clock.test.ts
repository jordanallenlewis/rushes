import { expect, it } from 'vitest';
import { hearClock, serverNow } from '../../src/lib/serverClock';

const at = Date.parse('2026-05-01T10:00:00Z');
it('follows a clock that is off, and leaves one alone that is right', () => {
  const off = () => serverNow() - Date.now() / 1000;
  hearClock('Fri, 01 May 2026 10:00:00 GMT', at + 900);
  expect(off()).toBeCloseTo(0, 1);
  hearClock('Fri, 01 May 2026 10:00:00 GMT', at + 90_000);
  expect(off()).toBeCloseTo(-89.5, 0);
  hearClock('Fri, 01 May 2026 10:00:01 GMT', at + 90_400); // the rounding of the next answer moves nothing
  expect(off()).toBeCloseTo(-89.5, 0);
  hearClock(null);
  hearClock('soon');
  expect(off()).toBeCloseTo(-89.5, 0);
  hearClock('Fri, 01 May 2026 10:00:00 GMT', at + 300); // put right
  expect(off()).toBeCloseTo(0, 1);
});
