import { expect, test, vi } from 'vitest';
import { digits, moment, paintScene, reachRing, type Score } from '../../src/lib/scenePlayer';
import globe from './globe-moments.json';
import data from './scene-moments.json';

const score = data.score as unknown as Score;
interface Wanted {
  id: string; x?: number; y?: number; s?: number; head?: number; u?: number;
  mix: [string, number][]; clip?: number[]; at?: number[]; points?: number[]; count?: number;
}
const near = (a: number, b: number) => expect(Math.abs(a - b)).toBeLessThan(0.02 + Math.abs(b) * 1e-4);

test('the browser works out the same places as the drawing in Python', () => {
  for (const { f, ops } of data.moments as unknown as { f: number; ops: Wanted[] }[]) {
    const got = moment(score, f);
    expect(got.map((o) => o.id)).toEqual(ops.map((o) => o.id));
    ops.forEach((want, i) => {
      const op = got[i];
      for (const key of ['x', 'y', 's', 'head', 'u'] as const) if (want[key] !== undefined) near(op[key], want[key]!);
      want.mix.forEach(([role, v], k) => { expect(op.mix[k][0]).toBe(role); near(op.mix[k][1], v); });
      want.clip?.forEach((v, k) => near(op.clip![k], v));
      want.points?.forEach((v, k) => near(op.points[k], v));
      if (want.at) {
        expect(op.at.length / 4).toBe(want.count);
        const step = Math.max(1, Math.floor(want.count! / 12));
        want.at.forEach((v, k) => near(op.at[Math.floor(k / 4) * step * 4 + (k % 4)], v));
      }
    });
  }
});

test('a number reads as in the video', () => {
  expect(digits({ decimals: 0, group: true, before: '$', after: '' }, 1234567.4)).toBe('$1,234,567');
  expect(digits({ decimals: 1, group: true, before: '', after: '%' }, 62.25)).toBe('62.3%');
  expect(digits({ decimals: 0, group: false, before: '', after: '' }, 2025)).toBe('2025');
  // the same rows as tests/test_scenes_play.py::test_signs
  const signed = (v: number) => digits({ decimals: 2, group: false, before: '', after: ' °C', sign: true }, v);
  expect([1.28, -0.17, 0, -0.001].map(signed)).toEqual(['+1.28 °C', '\u22120.17 °C', '0.00 °C', '0.00 °C']);
});

test('a half is rounded up, as in Python', () => {
  // the same rows as tests/test_scenes_play.py::ROUNDED
  const rows: [number, number, string][] = [
    [2.5, 0, '3'], [-2.5, 0, '\u22123'], [0.5, 0, '1'], [1.005, 2, '1.01'], [62.25, 1, '62.3'], [0.125, 2, '0.13'], [1e-7, 2, '0.00'],
    [2.9e-8, 9, '0.000000029'], [999.95, 1, '1000.0'], [-0.04, 1, '0.0'], [1e21, 0, '1000000000000000000000'], [12, 0, '12'],
    [0.05, 1, '0.1'], [8045311447, 0, '8045311447'],
  ];
  for (const [v, decimals, want] of rows) expect(digits({ decimals, group: false, before: '', after: '' }, v)).toBe(want);
  expect(digits({ decimals: 2, group: true, before: '$', after: '' }, -1234.5)).toBe('\u2212$1,234.50');
});

test('a canvas that cannot be painted on is left alone', () => {
  const canvas = { getContext: () => null } as unknown as HTMLCanvasElement;
  expect(() => paintScene(canvas, score, 10)).not.toThrow();
});

test('only dark chart columns light up, with the cap inside the growing outline on both sides of zero', () => {
  const gradient = () => ({ addColorStop: vi.fn() });
  const context = {
    setTransform() {}, scale() {}, save() {}, restore() {}, beginPath() {}, moveTo() {}, lineTo() {}, closePath() {},
    clip: vi.fn(), fill: vi.fn(), fillRect: vi.fn(), translate: vi.fn(),
    createLinearGradient: vi.fn(gradient), createRadialGradient: vi.fn(gradient),
  };
  const canvas = { width: 400, height: 360, getContext: () => context } as unknown as HTMLCanvasElement;
  const chart = {
    ...score, w: 400, h: 360, palette: { paper: '#03070d', ink: '#f4f8ff', column: '#a3ceff', cap: '#ffffff' },
    nodes: [[100, 40], [200, 320]].map(([x, tip]) => {
      const full = [x + 10, 180, x + 10, tip, x - 10, tip, x - 10, 180];
      return { ...score.nodes[0], id: String(x), kind: 'turn', pairs: [[full.map((v, i) => i % 2 ? 180 : v), full]],
        fill: 'column', line: 'ink', x: [[0, 0]], y: [[0, 0]], s: [[0, 1]], width: 0, mix: [], on: [0, 100], u: [[0, 0], [20, 1]] };
    }),
  } as Score;
  paintScene(canvas, chart, 10);
  expect(context.fillRect).toHaveBeenCalledWith(90, 110, 20, 4);
  expect(context.fillRect).toHaveBeenCalledWith(190, 250, 20, -4);
  expect(context.clip).toHaveBeenCalledTimes(2);
  expect(context.createLinearGradient).toHaveBeenCalledWith(90, 180, 90, 110);
  expect(context.createLinearGradient.mock.results[0].value.addColorStop).toHaveBeenCalledTimes(3);
  paintScene(canvas, chart, 20);
  expect(context.translate).toHaveBeenCalledWith(100, 40);
  expect(context.translate).toHaveBeenCalledWith(200, 320);
  expect(context.createRadialGradient).toHaveBeenCalledWith(0.78, 0.48, 0, 0.78, 0.48, 0.72);
  delete chart.palette.cap;
  paintScene(canvas, chart, 20);
  expect(context.fill).toHaveBeenCalledTimes(2);
  expect(context.createLinearGradient).toHaveBeenCalledTimes(4);
});

test('the globe turns, and its places come, leave and reach, as in Python', () => {
  const { node, moments, ring } = globe as unknown as { node: object; moments: { f: number; lon: number; lat: number; spots: number[] }[]; ring: { of: [number, number, number, number, number]; points: number[] } };
  for (const want of moments) {
    const [op] = moment({ ...score, nodes: [node] } as unknown as Score, want.f);
    near(op.lon, want.lon); near(op.lat, want.lat);
    expect(op.spots).toHaveLength(want.spots.length);
    want.spots.forEach((v, i) => near(op.spots[i], v));
  }
  const got = reachRing(...ring.of)!;
  ring.points.forEach((v, i) => expect(Math.abs(got[i] - v)).toBeLessThan(1e-3));
  expect(reachRing(180, 0, 500, 0, 0)).toBeNull();
});
