import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import Readiness from '../../src/components/Readiness.svelte';
import { app } from '../../src/lib/app.svelte';

afterEach(cleanup);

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

const face = { id: 'mediapipe-face-landmarker', name: 'Face landmarks', size: 4e6, download: true, finish: true, licence: 'Apache-2.0' };
const filters = { id: 'pytorch', name: 'Graphics filters', size: 2100e6, download: true, finish: true, licence: "BSD-3-Clause, with NVIDIA libraries under NVIDIA's own licence", fix: '' };
const lacking = { parts: [face, filters], tasks: [{ id: 'skin/torch', name: 'Smooth skin', state: 'missing', missing: ['pytorch', face.id] }, { id: 'bokeh/torch', name: 'Blur the background', state: 'missing', missing: ['pytorch'] }] };

it('adds the graphics filters with everything skin smoothing needs, and can stop', async () => {
  const request = vi.spyOn(app.client, 'readiness').mockResolvedValueOnce(lacking)
    .mockResolvedValue({ ...lacking, job: { state: 'downloading', done: 1, total: 2 } });
  const change = vi.spyOn(app.client, 'changeParts').mockResolvedValue({ ...lacking, job: { state: 'failed', message: 'Download cancelled.', done: 0, total: 2 } });
  render(Readiness, { id: 'local' });
  expect(await screen.findByRole('link', { name: 'NVIDIA licence' })).toBeVisible();
  await fireEvent.click(screen.getByRole('button', { name: 'Add graphics filters (2.1 GB)' }));
  expect(request).toHaveBeenLastCalledWith('local', [face.id, 'pytorch']);
  await fireEvent.click(await screen.findByRole('button', { name: 'Stop' }));
  expect(change).toHaveBeenCalledWith({ stop: true });
  expect(await screen.findByText('Download cancelled.')).toBeVisible();
  request.mockRestore(); change.mockRestore();
});

it('asks once before it removes the graphics filters', async () => {
  const request = vi.spyOn(app.client, 'readiness').mockResolvedValue({ parts: [], tasks: [], added: [{ id: 'pytorch', name: 'Graphics filters', size: 2100e6 }] });
  const change = vi.spyOn(app.client, 'changeParts').mockResolvedValue({ parts: [], tasks: [] });
  render(Readiness, { id: 'local' });
  await fireEvent.click(await screen.findByRole('button', { name: 'Remove' }));
  expect(change).not.toHaveBeenCalled();
  await fireEvent.click(screen.getByRole('button', { name: 'Remove them' }));
  expect(change).toHaveBeenCalledWith({ remove: 'pytorch' });
  request.mockRestore(); change.mockRestore();
});

it('names only what can be finished, and how', async () => {
  const speech = { id: 'faster-whisper', name: 'English speech model', size: null, download: false, finish: false, licence: 'MIT', fix: 'The first transcription downloads it.' };
  const other = { ...filters, download: false, finish: false, size: null };
  const request = vi.spyOn(app.client, 'readiness').mockResolvedValue({ parts: [speech, other], tasks: [] });
  const { unmount } = render(Readiness, { id: 'local' });
  await screen.findByText('Details');
  expect(screen.queryByText(/Finish setup/)).toBeNull();
  unmount();
  request.mockResolvedValue({ parts: [speech, { ...other, finish: true, fix: 'Open Rushes there, then Hardware, and choose Add graphics filters.' }], tasks: [] });
  render(Readiness, { id: 'one' });
  expect(await screen.findByText(/Finish setup on the shared computer for Graphics filters. Open Rushes there/)).toBeVisible();
  request.mockRestore();
});
