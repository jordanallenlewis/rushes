import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, expect, it, vi } from 'vitest';
import AddWorker from '../../../src/components/AddWorker.svelte';
import { app } from '../../../src/lib/app.svelte';

afterEach(() => { cleanup(); vi.restoreAllMocks(); delete app.caps.workers; delete app.caps.sharing; });

it('only searches on request and selecting a result still requires a fresh code', async () => {
  app.caps.workers = true;
  const address = 'https://127.0.0.1:8792';
  const search = vi.spyOn(app.client, 'searchWorkers');
  const pair = vi.spyOn(app.client, 'pair');
  render(AddWorker, { onclose: vi.fn(), onadded: vi.fn() });
  expect(search).not.toHaveBeenCalled();
  const code = screen.getByLabelText(/Code shown/);
  await fireEvent.input(code, { target: { value: '123456' } });
  const find = screen.getByRole('button', { name: 'Find devices' });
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

const off = { on: false, address: null, code: null, code_s: null, about: '', error: null };
const worker = { id: 'one', source: 'paired' as const, address: 'https://192.0.2.2:8792', name: 'Tower', version: '1.2', state: 'ok' as const, why: '', update: null, devices: [] };

async function pairWith(sharing: object, answer: object, click = false) {
  Object.assign(app.caps, { workers: true, sharing: true });
  vi.spyOn(app.client, 'sharing').mockResolvedValue({ ...off, ...sharing });
  const pair = vi.spyOn(app.client, 'pair').mockResolvedValue({ worker, workers: [worker], ...answer });
  render(AddWorker, { onclose: vi.fn(), onadded: vi.fn() });
  expect(screen.getByText(/Both devices may then use each other/)).toBeVisible(); // before anything is confirmed
  const share = await screen.findByRole('switch', { name: 'Others may use this device' });
  if (click) await fireEvent.click(share);
  const on = share.getAttribute('aria-checked') === 'true';
  await fireEvent.input(screen.getByLabelText('Address'), { target: { value: '192.0.2.2' } });
  await fireEvent.input(screen.getByLabelText(/Code shown/), { target: { value: '123456' } });
  await fireEvent.click(screen.getByRole('button', { name: 'Pair' }));
  expect(pair).toHaveBeenCalledWith('192.0.2.2', '123456', on);
  return { on, said: (await screen.findByTestId('pair-made')).textContent };
}

it('suggests this device’s switch once, and never again to an owner who switched it off', async () => {
  const both = { pair: { both: true, reached: true }, sharing: { ...off, on: true } };
  expect(await pairWith({}, both)).toMatchObject({ on: true, said: expect.stringContaining('You may use each other.') });
  cleanup();
  const quiet = { pair: { both: true, reached: null }, sharing: off };
  expect(await pairWith({ declined: true }, quiet)).toMatchObject({ on: false, said: expect.stringContaining('can start once') });
  cleanup();
  expect(await pairWith({}, quiet, true)).toMatchObject({ on: false }); // no for this device
});

it('says what is in the way of the second direction', async () => {
  const on = { ...off, on: true };
  expect((await pairWith({ on: true }, { pair: { both: true, reached: false }, sharing: on })).said).toContain('firewall');
  cleanup();
  expect((await pairWith({ on: true }, { pair: { both: false, reached: null }, sharing: on })).said).toContain('older Rushes');
});
