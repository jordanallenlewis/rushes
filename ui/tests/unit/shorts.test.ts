import { describe, expect, it } from 'vitest';
import { inside, passage, ranges, saidIn } from '../../src/lib/shorts';

const place = (id: number, at: number, opening = false) => ({ id, t0: at * 10, t1: at * 10 + 8, text: `Sentence ${id}.`, opening });
const places = [place(3, 0, true), place(0, 1), place(1, 2), place(2, 3), place(3, 4), place(4, 5)];

// the same cases as tests/test_shorts_choice.py: the page and the server say the same passage
describe('a passage of the finished video', () => {
  it('starts in the opening when only that comes before the last sentence', () => {
    expect(passage(places, 3, 1)).toEqual({ t0: 0, t1: 28, first: places[0], last: places[2] });
    expect(places.filter((p) => inside(p, passage(places, 3, 1))).map((p) => p.id)).toEqual([3, 0, 1]);
  });
  it('is the shorter one when a line plays twice', () => {
    expect(passage(places, 3, 4)).toEqual({ t0: 40, t1: 58, first: places[4], last: places[5] });
    expect(passage(places, 3, 3)).toEqual({ t0: 0, t1: 8, first: places[0], last: places[0] });
  });
  it('is none when it runs backwards or a sentence is not there', () => {
    expect(passage(places, 2, 0)).toBeNull();
    expect(passage(places, 2, 9)).toBeNull();
    expect(inside(places[0], null)).toBe(false);
  });
  it('is sent as its two sentences, and quoted short', () => {
    expect(ranges([{ from: 3, to: 1, t0: 0, t1: 28, text: 'x' }])).toEqual([{ from: 3, to: 1 }]);
    expect(saidIn({ from: 0, to: 0, text: 'one two three' }, 8)).toBe('one two…');
  });
});
