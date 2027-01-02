import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { afterEach, expect, it, vi } from 'vitest';
import { ApiError } from '../../../src/lib/api';
import { app } from '../../../src/lib/app.svelte';
import { commands } from '../../../src/lib/commands.svelte';
import { proposeDirection } from '../../../src/lib/direct';
import { Session } from '../../../src/lib/session.svelte';
import { shell } from '../../../src/lib/shell.svelte';
import type { ReviewPack } from '../../../src/lib/types';
import ReviewView from '../../../src/views/ReviewView.svelte';

const original = app.caps;
const phone = shell.phone;
afterEach(() => { cleanup(); localStorage.clear(); app.caps = original; shell.phone = phone; vi.restoreAllMocks(); vi.unstubAllGlobals(); });

async function open(saved: number[] = [], graphics: ReviewPack['graphics'] = []) {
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
  const pack = { cuts, runtime: 3, source_duration: 3, out_fps: 30, chapters: [], captions: [], graphics, overlays: [], removed: [] } as unknown as ReviewPack;
  vi.spyOn(app.client, 'reviewPack').mockResolvedValue(pack);
  vi.spyOn(app.client, 'qa').mockResolvedValue({});
  const apply = vi.spyOn(app.client, 'applyFeedback').mockResolvedValue({
    applied: [], changes: [], conflicts: [], edits_changed: false, next: null, warnings: [],
  });
  const s = new Session('take', 'test');
  for (const i of saved) s.fb.votes[cuts[i].id] = { action: 'reject', rev: cuts[i].rev };
  vi.spyOn(app.client, 'saveFeedback').mockResolvedValue({ rev: 'saved' });
  vi.spyOn(s, 'saveFeedback');
  vi.spyOn(s, 'written').mockResolvedValue();
  render(ReviewView, { s, startRun: vi.fn() });
  const reject = await screen.findByLabelText('Reject Piece 1');
  return { s, reject, apply };
}

it.each(['timing', 'position'])('keeps one card change when editing %s first, then resets only its position', async (first) => {
  shell.phone = true;
  const card = { id: 'graphic:lower-third:abcdef12', rev: '1234abcd', kind: 'lower-third', out0: 0, out1: 1,
    params: {}, box: { x: 0.04, y: 0.86, w: 0.3, h: 0.1 } } as ReviewPack['graphics'][number];
  const { s } = await open([], [card]);
  const timing = { id: card.id, rev: card.rev, action: 'change' as const, hold: 1.5, time: 0.5 };
  vi.spyOn(app.client, 'parseDirection').mockResolvedValue({
    understood: true, via: 'rules', message: '', changes: [{ decision: timing, say: 'Move the card', stage: 'graphics', t: 0 }],
  });
  const retime = () => proposeDirection(s, 'Move the card', 0, card.id, true);
  await fireEvent.click(screen.getByText('Picture tools'));
  await fireEvent.click(screen.getByText('Arrange'));
  const grip = screen.getByLabelText(/^Place lower-third/);
  if (first === 'timing') await retime();
  await fireEvent.keyDown(grip, { key: 'ArrowRight' });
  if (first === 'position') await retime();
  expect(s.feedbackFile().decisions).toMatchObject([{ ...timing, place: 'bottom-center' }]);
  expect(screen.getByText('Apply 1 change')).toBeEnabled();
  await fireEvent.keyDown(grip, { key: 'ArrowLeft' });
  expect(s.feedbackFile().decisions).toMatchObject([timing]);
  expect(s.feedbackFile().decisions![0]).not.toHaveProperty('place');
  await fireEvent.click(screen.getByLabelText('Reject Lower third'));
  expect(screen.getByText('Apply 1 change')).toBeEnabled();
  expect(s.feedbackFile().decisions).toEqual([{ id: card.id, rev: card.rev, action: 'reject' }]);
  commands.run('review.undo');
  commands.run('review.undo');
  await waitFor(() => expect(grip).toHaveAccessibleName(/^Place lower-third: bottom center/));
  expect(s.feedbackFile().decisions).toMatchObject([{ ...timing, place: 'bottom-center' }]);
});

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
  expect(app.client.saveFeedback).not.toHaveBeenCalled();
  await fireEvent.click(reject);
  expect(s.feedbackFile().decisions).toEqual([]);
});

it('submits only the choices shown at the click, even before the preview finishes', async () => {
  const { s, apply } = await open();
  const move = (value: number) => s.edit(fb => ({ fb, changes: [
    { id: 'profile:captions.position', label: 'Move captions', profile: { 'captions.position': value } },
  ] }));
  move(0.7);
  const feedback = s.feedbackFile(), submitted = s.changes;
  commands.run('review.apply');
  move(0.8);
  await waitFor(() => expect(apply).toHaveBeenCalledOnce());
  expect(app.client.saveFeedback).toHaveBeenCalledWith('take', 'test', feedback, 'none');
  expect(apply).toHaveBeenCalledWith('take', 'test', { feedback, rev: 'saved' });
  expect(s.written).toHaveBeenCalledWith(expect.anything(), submitted);
  expect(s.feedbackFile().profile).toEqual({ 'captions.position': 0.8 });
  expect(s.fb.dirty).toBe(true);
});

it.each([false, true])('keeps both choices after a refused Apply (reload %s)', async reload => {
  shell.phone = true;
  const { s, apply } = await open();
  const feedback = { schema: 'rushes.feedback/1' as const, profile: { 'captions.position': 0.7 } };
  const read = vi.spyOn(app.client, 'feedback').mockResolvedValue({ ...feedback, rev: 'old' });
  await s.loadFeedback();
  app.caps = { ...app.caps, live_edit: true };
  const toast = vi.spyOn(app, 'toast').mockImplementation(() => {});
  apply.mockRejectedValue(new ApiError(409, { ok: false, data: { code: 'changed' },
    error: { kind: 'locked', message: 'Choices changed.', fix: 'Review them.' } } as never));
  await fireEvent.click(screen.getByText('Apply 1 change'));
  await waitFor(() => expect(s.review?.saving).toBe(false));
  expect(apply).toHaveBeenCalledWith('take', 'test', { during: true, feedback, rev: 'old' });
  expect(s.saveFeedback).not.toHaveBeenCalled();
  expect(app.client.saveFeedback).not.toHaveBeenCalled();
  expect(s.written).not.toHaveBeenCalled();
  expect(s.feedbackFile().profile).toEqual(feedback.profile);
  read.mockResolvedValue({ ...feedback, profile: { 'captions.position': 0.8 }, rev: 'new' });
  if (reload) {
    s.close();
    const again = new Session('take', 'test');
    await again.loadFeedback();
    expect(again.feedbackFile().profile).toEqual(feedback.profile);
    expect(again.fb.dirty).toBe(true);
    again.undo();
    expect(again.feedbackFile().profile).toEqual({ 'captions.position': 0.8 });
    return;
  }
  const action = toast.mock.calls.find(call => call[3]?.label === 'Load theirs')![3]!;
  action.run();
  await waitFor(() => expect(s.feedbackFile().profile).toEqual({ 'captions.position': 0.8 }));
  s.undo();
  expect(s.feedbackFile().profile).toEqual(feedback.profile);
  expect(s.fb.dirty).toBe(true);
});

it('lets a refused change be tried again while an older Apply is waiting', async () => {
  shell.phone = true;
  const older = { id: 'first', kind: 'review' as const, state: 'waiting' as const, say: '', result: null, why: null };
  const planned = vi.spyOn(app.client, 'planned').mockResolvedValue({ state: 'none', waiting: [older] });
  const { s, apply } = await open([2]);
  vi.spyOn(app.client, 'feedback').mockResolvedValue(s.feedbackFile()); // older server, no file revision
  await s.loadFeedback();
  app.caps = { ...app.caps, live_edit: true };
  vi.mocked(s.written).mockRestore();
  apply.mockResolvedValue({ applied: [], changes: [], conflicts: [], edits_changed: true, warnings: [], next: null, waiting: { id: 'second' } });
  planned.mockResolvedValue({ state: 'none', waiting: [older, { ...older, id: 'second', state: 'refused', why: 'Try again.' }] });
  await fireEvent.click(screen.getByText('Apply 1 change'));
  await waitFor(() => expect(apply).toHaveBeenCalledWith('take', 'test', { during: true }));
  await waitFor(() => expect(s.review?.saving).toBe(false));
  expect(screen.getByText('Apply 1 change')).toBeEnabled();
});
