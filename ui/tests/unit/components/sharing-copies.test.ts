import { cleanup, fireEvent, render, screen, within } from '@testing-library/svelte';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { app } from '../../../src/lib/app.svelte';
import type { Sharing } from '../../../src/lib/types';
import Hardware from '../../../src/views/Hardware.svelte';

const copies = { bytes: 18.2e9, files: 14, limit: 20e9, about: 'Removing them never touches an original.' };
const OFF: Sharing = { on: false, address: null, code: null, code_s: null, about: 'About sharing.', error: null, pairs: [], paired: null };
const show = async (sharing: Sharing) => {
  vi.spyOn(app.client, 'workers').mockResolvedValue({ workers: [], sharing });
  render(Hardware);
  await screen.findByRole('switch', { name: 'Others may use this device' });
};

beforeEach(() => {
  app.caps.setup = app.caps.workers = app.caps.sharing = app.caps.open_folder = true;
  vi.spyOn(app.client, 'hardware').mockResolvedValue({
    cpu: { name: 'Processor', cores: 4, does_text: 'Always used' },
    gpus: [], gpu: { available: false, chosen: false, missing: null }, worker: null,
    reserve: 'run', reserved: { studio: false, run: null }, programs: { known: false, big: [] },
  });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it('shows what the copies take with sharing off, clears them once and says what was kept', async () => {
  const clear = vi.spyOn(app.client, 'clearCopies').mockResolvedValue({
    ...OFF, copies: { ...copies, bytes: 0, files: 0 }, cleared: { freed: 18.2e9, kept: 0, locked: 0, said: 'Freed 18.2 GB.' },
  });
  await show({ ...OFF, copies });
  const row = within(screen.getByTestId('sharing-copies'));
  expect(row.getByText(/18\.2 GB/)).toHaveTextContent('18.2 GB of at most 20.0 GB');
  expect(row.getByText(copies.about)).toBeVisible();
  const button = row.getByRole('button', { name: 'Clear copies' });
  button.focus();
  await fireEvent.click(button);
  expect(clear).toHaveBeenCalledTimes(1);
  expect(await row.findByText('Freed 18.2 GB.')).toBeVisible();
  expect(row.getByText(/None now/)).toBeVisible();
  expect(row.getByRole('button', { name: 'Clear copies' })).toHaveFocus(); // the keyboard stays where it was
});

it('shows no row without copies while sharing is off, nor for an older Rushes', async () => {
  await show({ ...OFF, copies: { ...copies, bytes: 0, files: 0 } });
  expect(screen.queryByTestId('sharing-copies')).toBeNull();
  cleanup();
  await show({ ...OFF, on: true, address: 'https://192.0.2.4:8792' });
  expect(screen.queryByTestId('sharing-copies')).toBeNull();
});

it('offers no button on another device', async () => {
  app.caps.open_folder = false;
  await show({ ...OFF, copies });
  expect(screen.getByTestId('sharing-copies')).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Clear copies' })).toBeNull();
});
