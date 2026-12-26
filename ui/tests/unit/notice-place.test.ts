import { notices } from '../../src/lib/notices.svelte';
import Stack from '../../src/components/NoticeStack.svelte';
import { render, cleanup } from '@testing-library/svelte';
import { tick } from 'svelte';
import { describe, expect, it, vi } from 'vitest';
import { choose, gaps, spot, type Ask, type Box, type Field, type Strip } from '../../src/lib/noticePlace';

const strip = (left: number, right: number, more: Partial<Strip> = {}): Strip => ({ left, right, top: 52, bottom: 800, ...more });
const box = (left: number, top: number, right: number, bottom: number): Box => ({ left, top, right, bottom });

describe('where the cards stand', () => {
  it('is the corner while nothing is in the way', () => {
    expect(choose([strip(1000, 1360)], [box(0, 60, 900, 90)], 120, 8)).toEqual({ left: 1000, width: 360, top: 52, room: 748 });
  });
  it('leaves the room above and below a control, with the gap', () => {
    expect(gaps(strip(0, 360), [box(0, 200, 90, 240)], 8).map((g) => [g.top, g.room])).toEqual([[52, 140], [248, 552]]);
    // a corner is only the corner
    expect(gaps(strip(0, 360, { corner: true }), [box(0, 40, 90, 240)], 8)).toEqual([]);
  });
  it('goes on to the next strip, and gives no place rather than a wrong one', () => {
    const strips = [strip(1000, 1360), strip(600, 960)];
    expect(choose(strips, [box(1000, 52, 1360, 700)], 120, 8)?.left).toBe(600);
    expect(choose(strips, [box(600, 52, 1360, 700), box(600, 760, 1360, 800)], 120, 8)).toBeNull(); // 44 px are free: a card would lie on the rest
    expect(choose(strips, [box(600, 0, 1360, 900)], 120, 8)).toBeNull();
  });
  it('does not jump: cards stay where they stand until something comes there', () => {
    const now = { left: 0, width: 360, top: 300, room: 500 };
    expect(choose([strip(0, 360)], [], 100, 8, now)).toEqual({ ...now, room: 500 });
    expect(choose([strip(0, 360)], [box(0, 320, 90, 360)], 100, 8, now)?.top).toBe(52);
  });
});

describe('one line when there is no room for a card', () => {
  const full = box(0, 52, 1360, 800);
  const bar = strip(900, 1200, { top: 6, bottom: 38, gap: 0 });
  const title = strip(60, 260, { top: 6, bottom: 38, gap: 0 });
  const field = (more: Partial<Field> = {}): Field => ({ card: [strip(1000, 1360)], line: [strip(1000, 1360)], title: [title], hard: [], rows: [], ...more });
  const ask = (more: Partial<Ask> = {}): Ask => ({ card: 120, line: 32, gap: 8, slim: false, answer: false, now: null, ...more });
  it('is a whole card while there is room', () => {
    expect(spot(field(), ask())).toMatchObject({ slim: false, place: { top: 52 } });
    // one that is a line already does not grow under somebody's eyes
    expect(spot(field(), ask({ slim: true }))).toMatchObject({ slim: true });
  });
  it('is a line in the free part of the toolbar, else in a low gap of the page', () => {
    expect(spot(field({ line: [bar, strip(1000, 1360)], hard: [full] }), ask())).toMatchObject({ slim: true, place: { left: 900, top: 6 } });
    expect(spot(field({ hard: [box(0, 52, 1360, 700), box(0, 760, 1360, 800)] }), ask())).toMatchObject({ slim: true, place: { top: 708, room: 44 } });
  });
  it('lies on the rows of a list before it is given up, never on what is hard', () => {
    const rows = [box(1000, 52, 1360, 800)];
    expect(spot(field({ rows }), ask())).toMatchObject({ slim: false });
    expect(spot(field({ rows, hard: [box(1330, 52, 1360, 800)] }), ask())).toBeNull();
  });
  it('takes the place of the title only when it answers what was just done', () => {
    expect(spot(field({ hard: [full] }), ask())).toBeNull();
    expect(spot(field({ hard: [full] }), ask({ answer: true }))).toMatchObject({ slim: true, place: { left: 60 } });
  });
});

it('never places a card over clickable rows, even when there is nowhere else', async () => {
  vi.stubGlobal('matchMedia', () => ({ matches: false }));
  vi.spyOn(document.documentElement, 'clientWidth', 'get').mockReturnValue(390);
  vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockReturnValue(110);
  const row = document.createElement('button');
  row.className = 'orow';
  row.checkVisibility = () => true;
  row.getBoundingClientRect = () => new DOMRect(0, 0, 390, innerHeight);
  document.body.append(row);
  try {
    notices.post({ key: 'edit', weight: 'card', text: 'Saved' });
    const { container } = render(Stack);
    await tick();
    expect(container.querySelector('.notices')).toHaveClass('unplaced');
  } finally { cleanup(); row.remove(); vi.restoreAllMocks(); vi.unstubAllGlobals(); }
});
