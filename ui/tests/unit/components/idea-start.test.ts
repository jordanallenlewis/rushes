import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { afterEach, expect, it, vi } from 'vitest';
import examples from '../../../../tests/data/storyboard-edits.json';
import IdeaStart from '../../../src/components/IdeaStart.svelte';
import { app } from '../../../src/lib/app.svelte';
import { autonomy } from '../../../src/lib/autonomy.svelte';
import * as player from '../../../src/lib/boardPlayer';
import { commands } from '../../../src/lib/commands.svelte';
import StoryboardView from '../../../src/views/StoryboardView.svelte';

vi.mock('../../../src/components/BoardStrip.svelte', () => ({ default: () => {} }));

const caps = app.caps;
afterEach(() => { cleanup(); app.caps = caps; autonomy.set('guided'); vi.restoreAllMocks(); });
const button = () => screen.getByRole('button', { name: 'Make a storyboard from it' });

it('sends the sentence and opens the storyboard of the project', async () => {
  const sent = vi.spyOn(app.client, 'ideaNew').mockResolvedValue({ making: { state: 'running' } } as never);
  const go = vi.spyOn(app, 'go').mockImplementation(() => {});
  render(IdeaStart, { take: 'boat' });
  expect(button()).toBeDisabled();
  await fireEvent.input(screen.getByRole('textbox'), { target: { value: '   ' } });
  expect(button()).toBeDisabled();
  await fireEvent.input(screen.getByRole('textbox'), { target: { value: ' A boat. ' } });
  await fireEvent.click(button());
  expect(sent).toHaveBeenCalledExactlyOnceWith('boat', 'A boat.', 'idea', 'guided');
  await waitFor(() => expect(go).toHaveBeenCalledWith({ view: 'storyboard', take: 'boat', profile: 'idea', section: undefined }));
});

it('keeps the sentence when the server refuses it', async () => {
  vi.spyOn(app.client, 'ideaNew').mockRejectedValue(new Error('This project holds recordings.'));
  const go = vi.spyOn(app, 'go').mockImplementation(() => {});
  const told = vi.spyOn(app, 'error').mockImplementation(() => {});
  render(IdeaStart, { take: 'boat' });
  await fireEvent.input(screen.getByRole('textbox'), { target: { value: 'A boat.' } });
  await fireEvent.click(button());
  await waitFor(() => expect(told).toHaveBeenCalled());
  expect(go).not.toHaveBeenCalled();
  expect(screen.getByRole('textbox')).toHaveValue('A boat.');
  expect(button()).toBeEnabled();
});

it.each(['hands-on', 'hands-off'] as const)('sends the selected level %s', async (level) => {
  const sent = vi.spyOn(app.client, 'ideaNew').mockResolvedValue({ making: { state: 'running' } } as never);
  vi.spyOn(app, 'go').mockImplementation(() => {});
  autonomy.set(level);
  render(IdeaStart, { take: 'boat' });
  await fireEvent.input(screen.getByRole('textbox'), { target: { value: 'A boat.' } });
  await fireEvent.click(screen.getByRole('button'));
  expect(sent).toHaveBeenCalledWith('boat', 'A boat.', 'idea', level);
});

it('lets the person read a ready script before making a storyboard', async () => {
  app.caps = { ...app.caps, idea: true };
  vi.spyOn(app.client, 'storyboard').mockResolvedValue({ state: 'none', making: null } as never);
  const script = (say: string) => ({ state: 'ready', ready: true, lines: [{ n: 100, line: 1, say, problems: [] }] });
  vi.spyOn(app.client, 'idea').mockResolvedValue(script('A boat.') as never);
  const change = vi.spyOn(app.client, 'ideaChange').mockResolvedValue({ script: script('Two boats.'), making: null } as never);
  render(StoryboardView, { take: 'boat', profile: 'idea' });
  expect(await screen.findByLabelText('Line 1')).toHaveValue('A boat.');
  await fireEvent.input(screen.getByLabelText('Line 1'), { target: { value: 'Two boats.' } });
  expect(screen.getByText(/Save line 1/)).toBeVisible();
  expect(screen.getByRole('button', { name: 'Make storyboard' })).toBeDisabled();
  expect(commands.run('board.make')).toBe(false);
  await fireEvent.click(screen.getByRole('button', { name: 'Say this instead' }));
  expect(change).toHaveBeenCalledWith('boat', 'idea', [{ do: 'say', line: 1, text: 'Two boats.' }], false);
  await waitFor(() => expect(screen.getByRole('button', { name: 'Make storyboard' })).toBeEnabled());
  expect(screen.getByLabelText('Line 1')).toHaveValue('Two boats.');
});

function openBoard(files = ['line-0100.mov']) {
  app.caps = { ...app.caps, idea: true, storyboard_approval: true };
  vi.spyOn(player, 'createBoardPlayer').mockReturnValue({ on: vi.fn(), load: vi.fn(), seek: vi.fn(), destroy: vi.fn() } as never);
  const beats = examples.board.beats.slice(0, files.length).map((beat, i) => ({ ...beat, at: { ...beat.at, file: files[i] } }));
  const board = { ...examples.board, beats };
  vi.spyOn(app.client, 'storyboard').mockResolvedValue({
    ...examples, board, state: 'ready', rev: 'abc', newest: 'abc', files: {}, log: { start: {}, operations: [] }, approval: { state: 'waiting' },
  } as never);
  vi.spyOn(app.client, 'storyboardEdit').mockImplementation(async (_t, _p, ops) => ({
    operations: ops.map(op => ({ ...op, schema: 'rushes.edit_log/1', by: 'person', at: new Date().toISOString() })), total: ops.length,
  }));
  vi.spyOn(app.client, 'idea').mockResolvedValue({ state: 'ready', lines: [
    { n: 100, line: 1, say: beats[0].heard.text, source: 'The log', problems: [] },
    { n: 200, line: 2, say: 'The tide was low.', problems: [] },
  ] } as never);
  render(StoryboardView, { take: 'boat', profile: 'idea' });
  return beats[0];
}

it('waits for unsaved words or sources before approving or remaking the storyboard', async () => {
  const beat = openBoard();
  const says = await screen.findByLabelText('Says');
  const approve = screen.getByRole('button', { name: 'Approve and build' });
  expect(approve).toBeEnabled();
  await fireEvent.input(says, { target: { value: 'The boat left on Monday.' } });
  expect(approve).toBeDisabled();
  expect(screen.getByText(/Save line 1/)).toBeVisible();
  expect(screen.getByRole('button', { name: 'Make again' })).toBeDisabled();
  expect(commands.run('board.approve')).toBe(false);
  await fireEvent.input(says, { target: { value: `  ${beat.heard.text} ` } });
  expect(approve).toBeEnabled();
  await fireEvent.input(screen.getByLabelText('Where it comes from'), { target: { value: '' } });
  expect(approve).toBeDisabled();
});

it.each(['Says', 'Where it comes from'])('keeps a draft of %s while its part is left out without blocking the film', async (label) => {
  openBoard(['line-0100.mov', 'line-0200.mov']);
  await fireEvent.input(await screen.findByLabelText(label), { target: { value: 'Monday morning' } });
  const approve = screen.getByRole('button', { name: 'Approve and build' });
  expect(approve).toBeDisabled();
  await fireEvent.click(screen.getByRole('button', { name: 'Remove' }));
  expect(screen.getByLabelText('Says')).toHaveValue('The tide was low.');
  expect(approve).toBeEnabled();
  expect(screen.getByRole('button', { name: 'Make again' })).toBeEnabled();
  expect(screen.queryByText(/Save line 1/)).toBeNull();
  await fireEvent.click(screen.getByRole('tab', { name: /Left out/ }));
  await fireEvent.click(screen.getByRole('button', { name: /Bring back: Eleven/ }));
  expect(screen.getByLabelText(label)).toHaveValue('Monday morning');
  expect(approve).toBeDisabled();
});

it('still waits for a draft when another part of its line stays in the film', async () => {
  openBoard(['line-0100.mov', 'line-0100.mov']);
  await fireEvent.input(await screen.findByLabelText('Says'), { target: { value: 'Monday morning' } });
  await fireEvent.click(screen.getByRole('button', { name: 'Remove' }));
  expect(screen.getByRole('button', { name: 'Approve and build' })).toBeDisabled();
  expect(screen.getByLabelText('Says')).toHaveValue('Monday morning');
});
