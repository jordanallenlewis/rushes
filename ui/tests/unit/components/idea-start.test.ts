import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { afterEach, expect, it, vi } from 'vitest';
import IdeaStart from '../../../src/components/IdeaStart.svelte';
import { app } from '../../../src/lib/app.svelte';

afterEach(() => { cleanup(); vi.restoreAllMocks(); });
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
  expect(sent).toHaveBeenCalledExactlyOnceWith('boat', 'A boat.', 'idea');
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
