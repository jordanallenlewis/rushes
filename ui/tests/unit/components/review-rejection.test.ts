import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { afterEach, expect, it, vi } from 'vitest';
import { app } from '../../../src/lib/app.svelte';
import { commands } from '../../../src/lib/commands.svelte';
import { Session } from '../../../src/lib/session.svelte';
import type { ReviewPack } from '../../../src/lib/types';
import ReviewView from '../../../src/views/ReviewView.svelte';

const original = app.caps;
afterEach(() => { cleanup(); app.caps = original; vi.restoreAllMocks(); vi.unstubAllGlobals(); });

async function open(saved: number[] = []) {
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {});
  app.caps = { ...original, feedback: true };
  const spoken = ['Hello', 'there.', 'More.'];
  const cuts = [0, 0, 1].map((sid, i) => ({
    id: 'cut:abcdef0' + i, rev: 'abcdf012', n: i + 1, rush: 'main', sids: [sid],
    src0: i, src1: i + 1, out0: i, out1: i + 1, f0: 30 * i, f1: 30 * (i + 1), frames: 30,
    text: spoken[i], sentences: [{ sid, src0: sid ? 2 : 0, src1: sid ? 3 : 2 }],
    words: [{ ref: 'word-' + i, text: spoken[i], src0: i, src1: i + 1, sid }],
  }));
  const pack = { cuts, runtime: 3, source_duration: 3, out_fps: 30, chapters: [], captions: [], graphics: [], overlays: [], removed: [] } as unknown as ReviewPack;
  vi.spyOn(app.client, 'reviewPack').mockResolvedValue(pack);
  vi.spyOn(app.client, 'qa').mockResolvedValue({});
  const apply = vi.spyOn(app.client, 'applyFeedback').mockResolvedValue({
    applied: [], changes: [], conflicts: [], edits_changed: false, next: null, warnings: [],
  });
  const s = new Session('take', 'test');
  for (const i of saved) s.fb.votes[cuts[i].id] = { action: 'reject', rev: cuts[i].rev };
  vi.spyOn(s, 'saveFeedback').mockResolvedValue(true);
  vi.spyOn(s, 'written').mockResolvedValue();
  render(ReviewView, { s, startRun: vi.fn() });
  const reject = await screen.findByLabelText('Reject Piece 1');
  return { s, reject, apply };
}

it('asks before a split sentence goes and can cancel without recording a rejection', async () => {
  const { s, reject, apply } = await open();
  commands.run('review.reject');
  expect(await screen.findByRole('alertdialog')).toHaveTextContent('the whole sentence (2 words) from pieces 1, 2. “Hello there.”');
  await fireEvent.click(screen.getByText('Cancel'));
  expect(s.feedbackFile().decisions).toEqual([]);
  await fireEvent.click(reject);
  await fireEvent.click(screen.getByText('Remove'));
  expect(s.feedbackFile().decisions).toMatchObject([{ id: 'cut:abcdef00', action: 'reject' }]);
  await fireEvent.click(screen.getByLabelText('Reject Piece 3'));
  expect(s.feedbackFile().decisions).toHaveLength(1);
  commands.run('review.apply');
  await waitFor(() => expect(apply).toHaveBeenCalledOnce());
});

it('checks saved votes again before Apply', async () => {
  const { s, reject, apply } = await open([0, 2]);
  commands.run('review.apply');
  expect(screen.getByText(/leave the edit empty/)).toBeVisible();
  await fireEvent.click(screen.getByLabelText('Reject Piece 3'));
  commands.run('review.apply');
  await fireEvent.click(await screen.findByText('Cancel'));
  expect(apply).not.toHaveBeenCalled();
  expect(s.saveFeedback).not.toHaveBeenCalled();
  await fireEvent.click(reject);
  expect(s.feedbackFile().decisions).toEqual([]);
});
