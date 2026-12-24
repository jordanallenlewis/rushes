import { expect, it } from 'vitest';
import { firstGood } from '../../src/lib/firstPicture';

const at = (...light: number[]) => light.map((l, i) => ({ t: i / 4, light: l }));
it('keeps a first frame that can be seen', () => {
  expect(firstGood(at(90, 100, 120))).toBeNull();
  expect(firstGood([])).toBeNull();
});
it('waits until a fade up from black is nearly done', () => {
  expect(firstGood(at(0, 30, 60, 95, 100, 100))).toBe(0.75);
});
it('takes the nearest to a picture in a dark video, and nothing in a black one', () => {
  expect(firstGood(at(0, 5, 12, 15, 15))).toBe(0.5);
  expect(firstGood(at(0, 0, 1, 0))).toBeNull();
});
