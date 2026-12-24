import { expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/svelte';
import Readiness from '../../src/components/Readiness.svelte';
import { app } from '../../src/lib/app.svelte';

it('sends only selected ids and explains owner approval', async () => {
  const parts = ['Face', 'Depth'].map((name, i) => ({ name, id: String(i), size: 1050000000, download: true, licence: 'MIT' }));
  const report = { parts, tasks: [] };
  const request = vi.spyOn(app.client, 'readiness').mockResolvedValueOnce(report)
    .mockResolvedValue({ ...report, job: { state: 'waiting', done: 0, total: 1 } });
  render(Readiness, { id: 'one' });
  await screen.findByText(/Download what's missing .*2.1 GB/);
  await fireEvent.click(screen.getByLabelText(/Depth/));
  await fireEvent.click(screen.getByText(/Download what's missing/));
  expect(request).toHaveBeenCalledWith('one', ['0']);
  await screen.findByText(/Waiting for approval/);
  request.mockRestore();
});

it('recovers progress after the worker goes offline', async () => {
  const request = vi.spyOn(app.client, 'readiness')
    .mockResolvedValueOnce({ job: { state: 'downloading', done: 12e6, total: 100e6 } })
    .mockResolvedValueOnce({ message: 'Computer offline. Reconnect and try again.' })
    .mockResolvedValue({ tasks: [{ id: 'skin', name: 'Smooth skin', state: 'ready', missing: [] }] });
  render(Readiness, { id: 'one' });
  expect(await screen.findByRole('progressbar')).toHaveAttribute('value', '12000000');
  await screen.findByText(/Computer offline/, {}, { timeout: 4000 });
  await fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  await screen.findByText(/Ready to help/);
  request.mockRestore();
});

it('keeps the selection after a disk refusal and lets the owner retry', async () => {
  const parts = [{ name: 'Depth', id: 'depth', size: 10e6, download: true, licence: 'MIT' }];
  const request = vi.spyOn(app.client, 'readiness').mockResolvedValueOnce({ parts })
    .mockRejectedValueOnce(new Error('Not enough disk space.')).mockResolvedValue({ parts });
  render(Readiness, { id: 'local' });
  await fireEvent.click(await screen.findByText(/Download what's missing/));
  await screen.findByText(/Not enough disk space/);
  await fireEvent.click(screen.getByText('Retry'));
  expect(screen.getByLabelText(/Depth/)).toBeChecked();
  request.mockRestore();
});
