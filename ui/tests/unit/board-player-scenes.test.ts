import { afterEach, expect, it, vi } from 'vitest';
import { createBoardPlayer, type PlayBoard } from '../../src/lib/boardPlayer';

afterEach(() => { vi.restoreAllMocks(); document.body.innerHTML = ''; });

it('shows a drawn scene as the finished video does: no badge and no card on it', () => {
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null);
  vi.spyOn(HTMLMediaElement.prototype, 'load').mockImplementation(() => undefined);
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => undefined);
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} unobserve() {} });
  const root = document.body.appendChild(document.createElement('div'));
  const player = createBoardPlayer(root);
  const score = { w: 1920, h: 1080, fps: 30, frames: 60, palette: {}, camera: {}, shapes: {}, nodes: [] };
  const card = { at: 0, dur: 8, title: '11 years', look: 'callout', box: [0, 0.6, 1, 0.2] };
  player.load({ width: 1920, height: 1080, fps: 30, sources: {}, shots: [{ at: 0, dur: 10, picture: { kind: 'missing', say: '' } }], cards: [card], scenes: [{ at: 2, dur: 2, score }] } as unknown as PlayBoard);
  const badge = () => [...root.querySelectorAll('div')].find((e) => e.textContent?.startsWith('Sketch') && !e.children.length)!;
  const seen = (t: number) => { player.seek(t); return [badge().style.visibility !== 'hidden', root.textContent!.includes('11 years'), !!root.querySelector('[data-scene]')]; };
  expect(seen(1)).toEqual([true, true, false]);
  expect(seen(3)).toEqual([false, false, true]);
  expect(seen(5)).toEqual([true, true, false]);
  player.destroy();
});
