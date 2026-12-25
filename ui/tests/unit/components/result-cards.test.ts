import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import ResultCards from '../../../src/components/ResultCards.svelte';
import { app } from '../../../src/lib/app.svelte';
import { openRequest, outputTarget } from '../../../src/lib/openRequest.svelte';
import type { Turn } from '../../../src/lib/types';

const turn: Turn = {
  n: 2,
  run: '20261221-101500-ab12',
  at: '2026-12-21T10:16:00Z',
  stages: ['graphics', 'render'],
  decisions: ['graphic:link-card:0123456789'],
  summary: 'Applied 1 change and re-ran from graphics. Rendered the main cut (1:02), 1 vertical cut and 1 thumbnail.',
  outputs: [
    { kind: 'main', label: 'Main cut', path: 'out/master.mp4', duration_s: 62.4, width: 1920, height: 1080, aspect: '16:9' },
    { kind: 'vertical', label: 'Vertical cut 1', path: 'out/short_1.mp4', duration_s: 28.5, width: 1080, height: 1920, aspect: '9:16' },
    { kind: 'thumbnail', label: 'Thumbnail 1', path: 'out/thumbnail_1.jpg', duration_s: null, width: 1280, height: 720, aspect: '16:9' },
  ],
};

describe('ResultCards', () => {
  afterEach(() => { cleanup(); vi.restoreAllMocks(); openRequest.output = null; openRequest.decision = null; });

  it('shows the summary and a card per output with its measured duration and aspect', () => {
    render(ResultCards, { turn, take: 't', profile: 'p' });
    expect(screen.getByTestId('turn-summary')).toHaveTextContent(turn.summary);
    expect(screen.getByRole('button', { name: /^Main cut .*open in the preview$/ })).toHaveTextContent('1:02 · 16:9');
    expect(screen.getByRole('button', { name: /^Vertical cut 1 .*open in the preview$/ })).toHaveTextContent('0:28 · 9:16');
    expect(screen.getByRole('button', { name: /^Thumbnail 1 .*open in the preview$/ })).toHaveTextContent('16:9');
    expect(screen.getAllByText('20261221-101500-ab12')).toHaveLength(3); // every card names its run
  });

  it('opens an output in the preview, and a decision on Review, with one click', async () => {
    const go = vi.spyOn(app, 'go').mockImplementation(() => {});
    render(ResultCards, { turn, take: 't', profile: 'p' });
    await fireEvent.click(screen.getByRole('button', { name: /^Vertical cut 1 .*open in the preview$/ }));
    expect(openRequest.output).toBe('out/short_1.mp4');
    expect(go).toHaveBeenLastCalledWith({ view: 'outputs' });
    await fireEvent.click(screen.getAllByRole('button', { name: 'graphic:link-card:0123456789' })[0]);
    expect(openRequest.decision).toBe('graphic:link-card:0123456789');
    expect(go).toHaveBeenLastCalledWith({ view: 'review' });
  });

  it('finds the Outputs row of a path, thumbnails sharing one row', () => {
    const rows = [
      { id: 'out/master.mp4', files: [{ path: 'out/master.mp4' }] },
      { id: 'thumbnails', files: [{ path: 'out/thumbnail_1.jpg' }, { path: 'out/thumbnail_2.jpg' }] },
    ];
    expect(outputTarget('out/master.mp4', rows)).toEqual({ id: 'out/master.mp4', sub: 0 });
    expect(outputTarget('out/thumbnail_2.jpg', rows)).toEqual({ id: 'thumbnails', sub: 1 });
    expect(outputTarget('out/short_9.mp4', rows)).toBeNull();
    expect(openRequest.take('output')).toBeNull();
  });
});
