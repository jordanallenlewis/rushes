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
  expect(changesFrom(s.feedbackFile()).map((c) => c.stage)).toEqual(['broll', 'broll']);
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
  const reason = 'captions.burn is locked in the profile (locks)';
  await look(false, 'running', true, reason);
  expect(screen.getByText(reason)).toBeVisible();
  for (const name of ['On', 'Only in Shorts', 'Off']) expect(radio(name)).toBeDisabled();
});

afterEach(() => vi.restoreAllMocks());

it('clears both keys after Apply when the burn value was already saved', async () => {
  const s = await look(false, 'off', true);
  vi.spyOn(app.client, 'saveFeedback').mockResolvedValue({} as never);
  await fireEvent.click(radio('On'));
  s.sent = s.changes;
  await s.written({ applied: [], conflicts: [], warnings: [], edits_changed: true, next: null,
    changes: [{ path: 'profile.captions.mode', op: 'set', value: 'running', source: 'profile' }] });
  expect(s.changes).toEqual([]);
});

it('a subtitle note alone can be applied, while a longer sentence stays a note', async () => {
  const s = await look(false);
  const parse = vi.spyOn(app.client, 'parseDirection').mockResolvedValueOnce({ understood: true, via: 'rules', message: 'Turn subtitles off',
    changes: [{ profile: { 'captions.mode': 'off' }, stage: 'captions', say: 'Turn subtitles off', t: null }] })
    .mockResolvedValue({ understood: false, via: null, message: '', changes: [] });
  for (const text of ['no subtitles', 'no subtitles here']) {
    await fireEvent.click(screen.getByRole('button', { name: 'Add note' }));
    await fireEvent.input(screen.getByLabelText('Note at the playhead'), { target: { value: text } });
    await fireEvent.click(screen.getByRole('button', { name: 'Add' }));
  }
  expect(parse).toHaveBeenCalledWith('waves', 'talking-head', { text: 'no subtitles' });
  expect(s.feedbackFile().profile).toEqual({ 'captions.mode': 'off' });
  expect(s.feedbackFile().notes).toEqual([{ t: 0, text: 'no subtitles here' }]);
});
