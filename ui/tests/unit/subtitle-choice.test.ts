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

it('keeps the whole choice made while Apply was running', async () => {
  const s = await look(false, 'off', true);
  await fireEvent.click(radio('On'));
  s.sent = s.changes;
  await fireEvent.click(radio('Only in Shorts'));
  await s.written({ applied: [], conflicts: [], warnings: [], edits_changed: true, next: null,
    changes: [{ path: 'profile.captions.mode', op: 'set', value: 'running', source: 'profile' }] });
  expect(s.feedbackFile().profile).toEqual({ 'captions.mode': 'running', 'captions.burn': false });
});
