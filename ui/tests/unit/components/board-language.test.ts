import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, expect, it, vi } from 'vitest';
import BoardLanguage from '../../../src/components/BoardLanguage.svelte';

afterEach(cleanup);
const es = { requested: 'auto', detected: 'es', confirmed: 'es', confidence: 0.95 };
const unclear = { ...es, detected: 'en', confirmed: '', confidence: 0.4 };

it('shows the detected language and corrects this recording', async () => {
  const onread = vi.fn();
  render(BoardLanguage, { langs: { 'sun.mov': es }, onread });
  expect(screen.getByText('Spanish, heard automatically')).toBeVisible();
  expect(screen.getByText(/We kept all your takes/)).toBeVisible();
  await fireEvent.click(screen.getByText('Change language'));
  await fireEvent.change(screen.getByLabelText('Spoken language'), { target: { value: 'pt' } });
  await fireEvent.click(screen.getByText('Read again'));
  expect(onread).toHaveBeenCalledWith({ file: 'sun.mov', code: 'pt' });
});

it('asks about a doubtful recording first and explains the limit only once', async () => {
  const onread = vi.fn();
  render(BoardLanguage, { langs: { 'sun.mov': es, 'sea.mov': unclear, 'sky.mov': { ...es, silent: true } }, onread });
  expect(screen.getByLabelText('Recording')).toHaveValue('sea.mov');
  expect(screen.queryByText(/sky.mov/)).toBeNull();
  expect(screen.getByText('Possibly English. Please confirm.')).toBeVisible();
  expect(screen.getAllByText(/Automatic retake/)).toHaveLength(1);
  await fireEvent.click(screen.getByText('Choose language'));
  expect(screen.getByText('Traditional Chinese')).toBeVisible();
  await fireEvent.change(screen.getByLabelText('Spoken language'), { target: { value: 'es' } });
  await fireEvent.click(screen.getByText('Read again'));
  expect(onread).toHaveBeenCalledWith({ file: 'sea.mov', code: 'es' });
});

it('never changes a fixed profile, and preserves its region', () => {
  render(BoardLanguage, { fixed: true, langs: { 'sun.mov': { ...es, requested: 'es-MX', confirmed: 'es-MX' } }, onread: vi.fn() });
  expect(screen.getByText('Mexican Spanish, set by the style')).toBeVisible();
  expect(screen.queryByRole('button')).toBeNull();
});

it('offers a correction on a saved project that used the old default', () => {
  render(BoardLanguage, { saved: 'en', langs: { 'sun.mov': { ...es, requested: 'en', confirmed: 'en', detected: '' } }, onread: vi.fn() });
  expect(screen.getByText('English, saved with this project')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Change language' })).toBeEnabled();
});
