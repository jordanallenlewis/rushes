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

it('frames the speaker beside the sheet and puts the shot back after it leaves', () => {
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null);
  vi.spyOn(HTMLMediaElement.prototype, 'load').mockImplementation(() => undefined);
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => undefined);
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} unobserve() {} });
  const root = document.body.appendChild(document.createElement('div'));
  const player = createBoardPlayer(root);
  const panel = { source: [900, 450], size: [900, 450], frames: [{ paper: [0, 0, 600, 450], camera: [600, 0, 300, 450], crop: [225, 0, 300, 450] }] };
  const score = { w: 600, h: 450, fps: 25, frames: 1, palette: { paper: '#ffffff' }, panel };
  player.load({ width: 900, height: 450, fps: 25, sources: {}, shots: [{ at: 0, dur: 5, picture: { kind: 'still', url: 'picture.png' } }],
    scenes: [{ at: 2, dur: 1, score }] } as unknown as PlayBoard);
  player.seek(2);
  expect(parseFloat(root.querySelector('[data-scene]')!.parentElement!.style.width)).toBeCloseTo(200 / 3);
  const img = root.querySelector('img')!;
  expect(img.style.transform).toBe('scale(3, 1) translate(-25%, 0%)');
  player.seek(3);
  expect(img.style.transform).toBe('');
  player.destroy();
});
