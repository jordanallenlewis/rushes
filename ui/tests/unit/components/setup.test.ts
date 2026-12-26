import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, expect, it, vi } from 'vitest';
import Setup from '../../../src/views/Setup.svelte';
import { app } from '../../../src/lib/app.svelte';

afterEach(() => { cleanup(); vi.restoreAllMocks(); delete app.caps.workers; });

it('keeps keyboard focus in setup and announces search and check results', async () => {
  app.caps.workers = true;
  vi.spyOn(app.client, 'hardware').mockResolvedValue({
    gpus: [], gpu: { available: false, chosen: false, missing: null }, cpu: { cores: 4, name: 'CPU', does_text: 'Always used' },
    worker: null, reserve: 'run', reserved: { studio: false, run: null }, programs: { known: true, big: [] },
  });
  vi.spyOn(app.client, 'searchWorkers').mockResolvedValue({ workers: [], note: 'No devices found.' });
  vi.spyOn(app.client, 'aiServices').mockReturnValue(new Promise(() => {}));
  vi.spyOn(app.client, 'setupCheck').mockResolvedValue({
    ok: true, rows: [], estimate: { speed: 5, encoder: 'x' },
    edit: { state: 'ok', where: 'CPU', text: 'Sample cut', seconds: 60, cuts: 3 },
  });
  vi.spyOn(Element.prototype, 'getClientRects').mockReturnValue([{}] as unknown as DOMRectList); // jsdom draws nothing
  render(Setup);
  const sheet = screen.getByRole('dialog', { name: 'Set up Rushes' });
  expect(screen.getByRole('heading', { level: 2 })).toHaveFocus();
  expect(screen.getByRole('navigation', { name: 'Setup steps' }).querySelector('[aria-current=step]')).toHaveTextContent('Hardware');
  await fireEvent.click(await screen.findByRole('button', { name: 'Add device' }));
  expect(sheet.inert).toBe(true);
  const dialog = screen.getByRole('dialog', { name: 'Add device' });
  expect(screen.getByLabelText('Address')).toHaveFocus();
  await fireEvent.keyDown(dialog, { key: 'Tab', shiftKey: true });
  const find = screen.getByRole('button', { name: 'Find devices' });
  expect(find).toHaveFocus();
  await fireEvent.click(find);
  expect((await screen.findByText('No devices found.')).closest('[role=status]')).toBeTruthy();
  await fireEvent.keyDown(dialog, { key: 'Escape' });
  expect(sheet.inert).toBe(false);
  await fireEvent.click(screen.getByRole('button', { name: 'Continue' }));
  expect(await screen.findByRole('heading', { name: /Choose an AI/ })).toHaveFocus();
  await fireEvent.click(screen.getByRole('button', { name: 'Test these choices' }));
  await fireEvent.click(screen.getByRole('button', { name: 'Run the test' }));
  const result = await screen.findByText(/Sample cut/);
  const region = result.closest('[aria-live=polite]');
  expect(region).toHaveTextContent(/1 minute/);
  expect(region).toHaveTextContent(/2 minutes/);
  expect(screen.getByRole('button', { name: 'Continue' })).toHaveFocus();
  await fireEvent.click(screen.getByRole('button', { name: 'Continue' }));
  expect(await screen.findByRole('heading', { name: 'Add your footage' })).toHaveFocus();
});

it('chooses the paired worker in setup only after the code exchange', async () => {
  app.caps.workers = true;
  const hardware = {
    gpus: [], gpu: { available: false, chosen: false, missing: null }, cpu: { cores: 4, name: 'CPU', does_text: 'Always used' },
    worker: null, reserve: 'run' as const, reserved: { studio: false, run: null }, programs: { known: true, big: [] },
  };
  vi.spyOn(app.client, 'hardware').mockResolvedValue(hardware);
  const save = vi.spyOn(app.client, 'chooseHardware').mockResolvedValue(hardware);
  const address = 'https://192.0.2.2:8792';
  vi.spyOn(app.client, 'searchWorkers').mockResolvedValue({
    workers: [{ name: 'Rushes-abcd', gpu: 'Test GPU', memory_gb: 8, version: '1.2', address }], note: '',
  });
  const worker = { id: 'one', source: 'paired' as const, address, name: 'Test GPU', version: '1.2', state: 'ok' as const, why: '', update: null, devices: [] };
  const pair = vi.spyOn(app.client, 'pair').mockResolvedValue({ worker, workers: [worker] });
  render(Setup);
  await fireEvent.click(await screen.findByRole('button', { name: 'Add device' }));
  await fireEvent.click(screen.getByRole('button', { name: 'Find devices' }));
  await fireEvent.click(await screen.findByRole('button', { name: /Rushes-abcd/ }));
  expect(save).not.toHaveBeenCalled();
  await fireEvent.input(screen.getByLabelText(/Code shown/), { target: { value: '123456' } });
  await fireEvent.click(screen.getByRole('button', { name: 'Pair' }));
  expect((await screen.findByText(/Paired with/)).closest('[role=status]')).toBeTruthy();
  expect(pair).toHaveBeenCalledWith(address, '123456', false, undefined);
  expect(save).toHaveBeenCalledWith({ worker: true });
});
