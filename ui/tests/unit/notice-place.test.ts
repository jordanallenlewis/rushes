import { describe, expect, it } from 'vitest';
import { choose, gaps, type Box, type Strip } from '../../src/lib/noticePlace';

const strip = (left: number, right: number, more: Partial<Strip> = {}): Strip => ({ left, right, top: 52, bottom: 800, ...more });
const box = (left: number, top: number, right: number, bottom: number): Box => ({ left, top, right, bottom });

describe('where the cards stand', () => {
  it('is the corner while nothing is in the way', () => {
    expect(choose([strip(1000, 1360)], [box(0, 60, 900, 90)], [], 120, 8)).toEqual({ left: 1000, width: 360, top: 52, room: 748 });
  });
  it('leaves the room above and below a control, with the gap', () => {
    expect(gaps(strip(0, 360), [box(0, 200, 90, 240)], 8).map((g) => [g.top, g.room])).toEqual([[52, 140], [248, 552]]);
    // a corner is only the corner
    expect(gaps(strip(0, 360, { corner: true }), [box(0, 40, 90, 240)], 8)).toEqual([]);
  });
  it('goes on to the next strip, and holds the card in the highest gap when none is high enough', () => {
    const strips = [strip(1000, 1360), strip(600, 960)];
    expect(choose(strips, [box(1000, 52, 1360, 700)], [], 120, 8)?.left).toBe(600);
    expect(choose(strips, [box(600, 52, 1360, 700), box(600, 760, 1360, 800)], [], 120, 8)).toEqual({ left: 1000, width: 360, top: 708, room: 44 });
    expect(choose(strips, [box(600, 0, 1360, 900)], [], 120, 8)).toBeNull();
  });
  it('gives up what is only liked before what must stay free', () => {
    const rows = [box(0, 300, 360, 340), box(0, 400, 360, 440)];
    expect(choose([strip(0, 360)], [box(0, 52, 360, 292)], rows, 200, 8)?.top).toBe(448);
    expect(choose([strip(0, 360)], [box(0, 52, 360, 292), box(0, 560, 360, 800)], rows, 200, 8)?.top).toBe(300);
  });
  it('does not jump: cards stay where they stand until something comes there', () => {
    const now = { left: 0, width: 360, top: 300, room: 500 };
    expect(choose([strip(0, 360)], [], [], 100, 8, now)).toEqual({ ...now, room: 500 });
    expect(choose([strip(0, 360)], [box(0, 320, 90, 360)], [], 100, 8, now)?.top).toBe(52);
  });
});
