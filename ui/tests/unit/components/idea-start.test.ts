import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { afterEach, expect, it, vi } from 'vitest';
import IdeaStart from '../../../src/components/IdeaStart.svelte';
import { app } from '../../../src/lib/app.svelte';
import { autonomy } from '../../../src/lib/autonomy.svelte';
import StoryboardView from '../../../src/views/StoryboardView.svelte';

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
  vi.spyOn(app.client, 'idea').mockResolvedValue({ state: 'ready', ready: true, lines: [
    { n: 100, line: 1, say: 'A boat.', problems: [] },
  ] } as never);
  const change = vi.spyOn(app.client, 'ideaChange').mockResolvedValue({ making: null } as never);
  render(StoryboardView, { take: 'boat', profile: 'idea' });
  expect(await screen.findByLabelText('Line 1')).toHaveValue('A boat.');
  await fireEvent.input(screen.getByLabelText('Line 1'), { target: { value: 'Two boats.' } });
  await fireEvent.click(screen.getByRole('button', { name: 'Say this instead' }));
  expect(change).toHaveBeenCalledWith('boat', 'idea', [{ do: 'say', line: 1, text: 'Two boats.' }], false);
  await waitFor(() => expect(screen.getByRole('button', { name: 'Make storyboard' })).toBeEnabled());
});
