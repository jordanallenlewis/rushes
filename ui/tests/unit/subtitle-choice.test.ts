import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { tick } from 'svelte';
import ShapePanel from '../../src/components/ShapePanel.svelte';
import { Session } from '../../src/lib/session.svelte';
import { app } from '../../src/lib/app.svelte';
import { changesFrom } from '../../src/lib/changes';

afterEach(cleanup);

async function look(upright: boolean, mode = 'running', burn = true, lock = '') {
  const s = new Session('waves', 'talking-head');
  s.edits.view = { captions: { mode, burn, upright, lock }, changes: [], versions: [], undo: null, redo: null, total: 0, written: true, waiting: null };
  render(ShapePanel, { s });
  await fireEvent.click(screen.getByRole('button', { name: 'Look' }));
  return s;
}
const radio = (name: string) => screen.getByRole('radio', { name });

it.each([true, false])('reads back the choice, changes both keys together and undoes it (upright %s)', async (upright) => {
  const s = await look(upright, 'off', false);
  expect(radio('Off')).toBeChecked();
  expect(!!screen.queryByRole('radio', { name: 'Only in Shorts' })).toBe(!upright);
  await fireEvent.click(radio('On'));
  expect(s.feedbackFile().profile).toEqual({ 'captions.mode': 'running', 'captions.burn': true });
  expect(radio('On')).toBeChecked();
  expect(s.changes[0].stage).toBe('broll');
  expect(changesFrom(s.feedbackFile()).map((c) => c.stage)).toEqual(['broll']);
  s.undo();
  await tick();
  expect(radio('Off')).toBeChecked();
  expect(s.feedbackFile().profile).toBeUndefined();
});

it.each([true, false])('Off writes just the mode (upright %s)', async (upright) => {
  const s = await look(upright);
  expect(radio('On')).toBeChecked();
  await fireEvent.click(radio('Off'));
  expect(s.feedbackFile().profile).toEqual({ 'captions.mode': 'off' });
});

it('keeps emphasis and unrelated edits when replacing a pending choice', async () => {
  const s = await look(false, 'emphasis', false);
  expect(radio('Only in Shorts')).toBeChecked();
  s.edit((fb) => ({ fb, changes: [{ id: 'band', label: 'Move captions', profile: { 'captions.position': 0.75 } }] }));
  await fireEvent.click(radio('Off'));
  await fireEvent.click(radio('On'));
  expect(s.feedbackFile().profile).toEqual({ 'captions.position': 0.75, 'captions.burn': true });
  await fireEvent.click(radio('Only in Shorts'));
  expect(s.feedbackFile().profile).toEqual({ 'captions.position': 0.75 });
});

it('shows the reason and disables every choice for a lock', async () => {
  const reason = 'Choose another style to change subtitles.';
  await look(false, 'running', true, reason);
  expect(screen.getByText(reason)).toBeVisible();
  for (const name of ['On', 'Only in Shorts', 'Off']) expect(radio(name)).toBeDisabled();
});

afterEach(() => vi.restoreAllMocks());

it.each([false, true])('clears the whole choice when burn was already saved (reload %s)', async (reload) => {
  const s = await look(false, 'off', true);
  vi.spyOn(app.client, 'saveFeedback').mockResolvedValue({} as never);
  await fireEvent.click(radio('On'));
  if (reload) s.changes = changesFrom(s.feedbackFile());
  s.sent = s.changes;
  await s.written({ applied: [], conflicts: [], warnings: ['An unrelated warning'], edits_changed: true, next: null,
    changes: [{ path: 'profile.captions.mode', op: 'set', value: 'running', source: 'profile' }] });
  expect(s.changes).toEqual([]);
});

it('disables the group through Apply and enables it with the new state', async () => {
  const s = await look(false);
  await fireEvent.click(radio('Off'));
  const group = screen.getByRole('group', { name: 'Subtitles' });
  s.review = { list: [], seek: vi.fn(), saving: true, src: '', off: 0 };
  await tick();
  expect(group).toHaveAttribute('disabled');
  s.live.waiting = [{ id: 'one', kind: 'review', say: '', state: 'waiting', why: null, result: null }];
  s.review = null;
  await tick();
  expect(group).toHaveAttribute('disabled');
  s.live.waiting = [];
  s.edits.view = { ...s.edits.view!, captions: { ...s.edits.view!.captions!, mode: 'off' } };
  s.changes = [];
  await tick();
  expect(group).toBeEnabled();
  expect(radio('Off')).toBeChecked();
});

it('describes a locked upright choice that has no button', async () => {
  await look(true, 'running', false, 'Choose another style to change subtitles.');
  expect(screen.getByText('Only Shorts have subtitles.')).toBeVisible();
  for (const input of screen.getAllByRole('radio')) expect(input).not.toBeChecked();
});

it('waits for the new edit after a run picks up Apply', async () => {
  const s = await look(false);
  const waiting = { id: 'one', kind: 'review' as const, say: '', state: 'waiting' as const, why: null, result: null };
  vi.spyOn(app.client, 'planned').mockResolvedValueOnce({ state: 'none', waiting: [waiting] })
    .mockResolvedValueOnce({ state: 'none', waiting: [{ ...waiting, state: 'applied', result: {} }] });
  await s.live.refresh();
  let finish!: () => void;
  const refreshed = new Promise<void>((resolve) => { finish = resolve; });
  vi.spyOn(s.edits, 'refresh').mockImplementation(async () => {
    await refreshed;
    s.edits.view = { ...s.edits.view!, captions: { ...s.edits.view!.captions!, mode: 'off' } };
  });
  const picked = s.live.refresh();
  await vi.waitFor(() => expect(s.edits.refresh).toHaveBeenCalled());
  expect(radio('On')).toBeDisabled();
  finish();
  await picked;
  await tick();
  expect(radio('Off')).toBeChecked();
  expect(radio('Off')).toBeEnabled();
});

it('keeps Off on the picture while Apply clears saved feedback', async () => {
  const s = await look(false);
  await fireEvent.click(radio('Off'));
  const keep = vi.spyOn(s.live, 'keep');
  vi.spyOn(app.client, 'saveFeedback').mockResolvedValue({});
  const writing = s.written({ applied: [], conflicts: [], warnings: [], edits_changed: true, next: null,
    changes: [{ path: 'profile.captions.mode', op: 'set', value: 'off', source: 'profile' }] });
  expect(keep).toHaveBeenCalledWith([expect.objectContaining({ profile: { 'captions.mode': 'off' } })]);
  await writing;
});
