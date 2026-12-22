import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, expect, it, vi } from 'vitest';
import AddWorker from '../../../src/components/AddWorker.svelte';
import { app } from '../../../src/lib/app.svelte';

afterEach(() => { cleanup(); vi.restoreAllMocks(); delete app.caps.workers; });

it('only searches on request and selecting a result still requires a fresh code', async () => {
  app.caps.workers = true;
  const address = 'https://127.0.0.1:8792';
  const search = vi.spyOn(app.client, 'searchWorkers');
  const pair = vi.spyOn(app.client, 'pair');
  render(AddWorker, { onclose: vi.fn(), onadded: vi.fn() });
  expect(search).not.toHaveBeenCalled();
  const code = screen.getByLabelText(/Code shown/);
  await fireEvent.input(code, { target: { value: '123456' } });
  const find = screen.getByRole('button', { name: 'Find computers' });
  find.focus();
  let finish!: () => void;
  search.mockImplementationOnce(() => new Promise((resolve) => {
    finish = () => resolve({ workers: [{ name: 'Rushes-abcd', gpu: 'Test GPU', memory_gb: 8, version: '1.2', address }], note: '' });
  }));
  await fireEvent.click(find);
  expect(find).toHaveAttribute('aria-disabled', 'true');
  expect(find).toHaveFocus();
  await fireEvent.click(find);
  expect(search).toHaveBeenCalledOnce();
  finish();
  await fireEvent.click(await screen.findByRole('button', { name: /Rushes-abcd.*Test GPU.*8 GB.*1.2/ }));
  expect(screen.getByLabelText('Address')).toHaveValue(address);
  expect(code).toHaveFocus();
  expect(screen.getByRole('button', { name: 'Pair' })).toBeDisabled();
  expect(pair).not.toHaveBeenCalled();
});
