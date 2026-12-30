import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import Readiness from '../../src/components/Readiness.svelte';
import { app } from '../../src/lib/app.svelte';

afterEach(cleanup);

it('checks again while a paired computer looks up its graphics card', async () => {
  const request = vi.spyOn(app.client, 'readiness')
    .mockResolvedValueOnce({ summary: { state: 'checking', text: 'The available tasks are not known yet.' } })
    .mockResolvedValue({ summary: { state: 'ready', text: 'Ready to help.' } });
  vi.useFakeTimers();
  try {
    render(Readiness, { id: 'one', expanded: false });
    await vi.advanceTimersByTimeAsync(0);
    expect(screen.getByRole('status')).toHaveTextContent('not known yet');
    await vi.advanceTimersByTimeAsync(1500);
    expect(screen.getByRole('status')).toHaveTextContent('Ready to edit.');
  } finally { vi.useRealTimers(); request.mockRestore(); }
});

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
    .mockResolvedValue({ summary: { state: 'ready', text: 'Ready to help. It can smooth skin.' }, tasks: [{ id: 'skin', name: 'Smooth skin', state: 'ready', missing: [] }] });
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
const sound = { ...face, id: 'ced-base-onnx', name: 'Sound recognition' };

it.each([false, true])('leaves unchecked models out of the graphics download and its size (retry %s)', async retry => {
  const model = { ...face, size: 300e6 };
  const job = retry ? { state: 'failed', ids: [face.id, filters.id], done: 0, total: 2400e6 } : undefined;
  const request = vi.spyOn(app.client, 'readiness').mockResolvedValue({ ...lacking, parts: [model, filters, sound], job });
  render(Readiness, { id: 'local' });
  await fireEvent.click(await screen.findByLabelText(/Face landmarks/));
  const button = screen.getByRole('button', { name: retry ? /Try again/ : /Add graphics filters/ });
  expect(button).toHaveTextContent('2.1 GB');
  await fireEvent.click(button);
  expect(request).toHaveBeenLastCalledWith('local', [filters.id]);
  expect(screen.getByLabelText(/Face landmarks/)).not.toBeChecked();
  request.mockRestore();
});

it('retries the unfinished graphics filters even when unrelated parts are missing', async () => {
  const report = { ...lacking, parts: [...lacking.parts, sound] };
  const request = vi.spyOn(app.client, 'readiness').mockResolvedValueOnce(report)
    .mockResolvedValue({ ...report, parts: [filters, sound], job: { state: 'failed', ids: [filters.id], done: 4e6, total: 2104e6 } });
  render(Readiness, { id: 'local' });
  await fireEvent.click(await screen.findByRole('button', { name: /Add graphics filters/ }));
  expect(request).toHaveBeenLastCalledWith('local', [face.id, filters.id]);
  await fireEvent.click(await screen.findByRole('button', { name: /Try again/ }));
  expect(request).toHaveBeenLastCalledWith('local', [filters.id]);
  request.mockRestore();
});

it('keeps exclusions when reopening a failed download on Hardware', async () => {
  const report = { parts: [face, sound] };
  const request = vi.spyOn(app.client, 'readiness').mockResolvedValueOnce(report)
    .mockResolvedValue({ ...report, job: { state: 'failed', ids: [sound.id], done: 0, total: 4e6 } });
  const pairing = render(Readiness, { id: 'one' });
  await fireEvent.click(await screen.findByLabelText(/Face landmarks/));
  await fireEvent.click(screen.getByText(/Download what's missing/));
  expect(request).toHaveBeenLastCalledWith('one', [sound.id]);
  pairing.unmount();
  render(Readiness, { id: 'one' });
  await fireEvent.click(await screen.findByRole('button', { name: /Try again/ }));
  expect(request).toHaveBeenLastCalledWith('one', [sound.id]);
  expect(screen.getByLabelText(/Face landmarks/)).not.toBeChecked();
  request.mockRestore();
});

it('does not guess which parts to retry when the previous choice is missing', async () => {
  const request = vi.spyOn(app.client, 'readiness').mockResolvedValue({
    parts: [face, sound], job: { state: 'failed', done: 0, total: 4e6 }
  });
  render(Readiness, { id: 'one' });
  await screen.findByLabelText(/Face landmarks/);
  expect(screen.queryByRole('button', { name: /Try again/ })).toBeNull();
  expect(screen.getByText(/choose the parts again/i)).toBeVisible();
  request.mockRestore();
});

it('adds the graphics filters with everything skin smoothing needs, and can stop', async () => {
  const request = vi.spyOn(app.client, 'readiness').mockResolvedValueOnce(lacking)
    .mockResolvedValue({ ...lacking, job: { state: 'downloading', done: 1, total: 2 } });
  const change = vi.spyOn(app.client, 'changeParts').mockResolvedValue({ ...lacking, job: { state: 'failed', message: 'Download cancelled.', done: 0, total: 2 } });
  render(Readiness, { id: 'local' });
  expect(await screen.findByRole('link', { name: 'NVIDIA licence' })).toBeVisible();
  await fireEvent.click(screen.getByRole('button', { name: 'Add graphics filters (2.1 GB)' }));
  expect(request).toHaveBeenLastCalledWith('local', [face.id, 'pytorch']);
  await fireEvent.click(await screen.findByRole('button', { name: 'Cancel' }));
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

it('names a shared update once and keeps each affected step in Details', async () => {
  const parts = ['Smooth skin', 'Blur the background', 'Export video', 'Transcribe'].map(does => ({
    id: does, does, name: 'Rushes update', finish: true, download: false, licence: 'Apache-2.0', size: null
  }));
  const request = vi.spyOn(app.client, 'readiness').mockResolvedValue({ parts });
  render(Readiness, { id: 'one' });
  await screen.findByText('Details');
  expect(screen.getByRole('status').textContent?.match(/Rushes update/g)).toHaveLength(1);
  for (const part of parts) expect(screen.getByText(part.does.toLowerCase(), { exact: false })).toBeInTheDocument();
  request.mockRestore();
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

const summary = { state: 'partly' as const, text: 'Partly ready. It can export video. Parts are missing to separate a person.' };
const person = { id: 'birefnet', name: 'Person separation', does: 'Separates you from the background', size: 224e6, download: true, finish: true, licence: 'MIT' };

it('leads with usable tasks, including speech that fetches its own weights, and offers only useful installs', async () => {
  const speech = { ...person, id: 'speech', name: 'Speech model', download: false, weights: true };
  const task = { id: 'person', name: 'Separate a person', state: 'missing', missing: [person.id] };
  const request = vi.spyOn(app.client, 'readiness').mockResolvedValue({
    summary, parts: [person, speech, face, { ...filters, download: false }],
    tasks: [
      { id: 'encode', name: 'Export video', state: 'ready', missing: [] },
      { id: 'speech', name: 'Turn speech into text', state: 'missing', missing: [speech.id] },
      ...lacking.tasks, task,
    ],
  });
  const oninstall = vi.fn();
  render(Readiness, { id: 'one', expanded: false, oninstall });
  expect(await screen.findByText('Can export video and turn speech into text.')).toBeVisible();
  expect(screen.queryByText(/missing/i)).toBeNull();
  await fireEvent.click(screen.getByRole('button', { name: 'Install to separate a person…' }));
  expect(oninstall).toHaveBeenCalledOnce();
  expect(request).toHaveBeenCalledOnce(); // choices and licences come before a download
  request.mockRestore();
});

it('does not offer an install when a required part can only be added by the other owner', async () => {
  const request = vi.spyOn(app.client, 'readiness').mockResolvedValue({
    ...lacking, parts: [face, { ...filters, download: false }],
    summary: { state: 'not', text: 'Not ready yet.' },
  });
  render(Readiness, { id: 'one', expanded: false, oninstall: vi.fn() });
  expect(await screen.findByText('Setup needed.')).toBeVisible();
  expect(screen.queryByRole('button')).toBeNull();
  request.mockRestore();
});

it('says whether a computer is ready and with what, and names a part by what it does', async () => {
  const request = vi.spyOn(app.client, 'readiness').mockResolvedValue({ summary, parts: [person], tasks: [] });
  render(Readiness, { id: 'one' });
  expect(await screen.findByText(summary.text)).toBeVisible();
  expect(screen.getByLabelText(/Separates you from the background/)).toBeChecked();
  expect(screen.getByText('Person separation · 224.0 MB · MIT')).toBeVisible();
  request.mockRestore();
});

it('shows a paused download as waiting for space, goes on by itself, and offers another try after a failure', async () => {
  const message = 'Paused: the disk is full. Free 160 MB more on that computer, and it goes on by itself.';
  const report = { summary, parts: [person], tasks: [] };
  const request = vi.spyOn(app.client, 'readiness')
    .mockResolvedValueOnce({ ...report, job: { state: 'paused', message, done: 90e6, total: 224e6, need: 160e6 } })
    .mockResolvedValueOnce({ ...report, job: { state: 'downloading', done: 100e6, total: 224e6 } })
    .mockResolvedValue({ ...report, job: { state: 'failed', ids: [person.id], message: 'Download failed.', done: 100e6, total: 224e6 } });
  render(Readiness, { id: 'one' });
  expect(await screen.findByText(/Free 160 MB more on that computer.*What has arrived is kept/)).toBeVisible();
  expect(screen.getByRole('progressbar')).toHaveAttribute('value', '90000000');
  expect(screen.queryByRole('button', { name: /Download what's missing/ })).toBeNull();
  await screen.findByText(/Downloading 100.0 MB/, {}, { timeout: 4000 });
  const again = await screen.findByRole('button', { name: 'Try again (224.0 MB)' }, { timeout: 4000 });
  await fireEvent.click(again);
  expect(request).toHaveBeenLastCalledWith('one', ['birefnet']);
  request.mockRestore();
});

it('a paused download on this computer can be stopped', async () => {
  const request = vi.spyOn(app.client, 'readiness').mockResolvedValue({ summary, parts: [person], tasks: [], job: { state: 'paused', message: 'Paused.', done: 1, total: 2 } });
  const change = vi.spyOn(app.client, 'changeParts').mockResolvedValue({ summary, parts: [person], tasks: [] });
  render(Readiness, { id: 'local' });
  await fireEvent.click(await screen.findByRole('button', { name: 'Cancel' }));
  expect(change).toHaveBeenCalledWith({ stop: true });
  request.mockRestore(); change.mockRestore();
});

it('offers the update where this computer can update itself', async () => {
  const request = vi.spyOn(app.client, 'readiness').mockResolvedValue({ message: 'Update Rushes on this computer.', step: 'Choose Check for Updates.', can_update: true });
  const { unmount } = render(Readiness, { id: 'one' });
  expect(await screen.findByRole('link', { name: 'Check for updates' })).toHaveAttribute('href', '#/settings/updates');
  unmount();
  request.mockResolvedValue({ message: 'Update Rushes on the other device.', step: 'Choose Check for Updates there.', can_update: false });
  render(Readiness, { id: 'one' });
  expect(await screen.findByText(/on the other device/)).toBeVisible();
  expect(screen.queryByRole('link', { name: 'Check for updates' })).toBeNull();
  request.mockRestore();
});

it('pauses and resumes a local download without confusing a disk pause with a user choice', async () => {
  const job = { state: 'downloading', done: 5000, total: 10000 };
  const request = vi.spyOn(app.client, 'readiness').mockResolvedValue({ job });
  const change = vi.spyOn(app.client, 'changeParts')
    .mockResolvedValueOnce({ job: { ...job, state: 'paused', manual: true, message: 'Download paused.' } })
    .mockResolvedValueOnce({ job: { ...job, state: 'done' } });
  render(Readiness, { id: 'local' });
  await fireEvent.click(await screen.findByRole('button', { name: 'Pause' }));
  await fireEvent.click(await screen.findByRole('button', { name: 'Resume' }));
  expect(await screen.findByText(/Downloaded and checked/)).toBeVisible();
  expect(change.mock.calls).toEqual([[{ pause: true }], [{ pause: false }]]);
  request.mockRestore(); change.mockRestore();
});

it('leaving Hardware follows the current download in notices without starting over', async () => {
  const { notices } = await import('../../src/lib/notices.svelte');
  const { suggestions } = await import('../../src/lib/noticeSources.svelte');
  const get = vi.spyOn(app.client, 'readiness').mockResolvedValue({ job: { state: 'done', done: 12, total: 12 } });
  vi.useFakeTimers();
  try {
    const done = suggestions.download(null, { state: 'downloading', done: 6, total: 12, current: 'Face detection' });
    expect(notices.find('model')?.progress?.done).toBe(6);
    await vi.advanceTimersByTimeAsync(1200);
    await done;
    expect(get.mock.calls).toEqual([['local']]);
    expect(notices.find('model')?.tone).toBe('ok');
  } finally {
    notices.list = [];
    vi.useRealTimers();
    get.mockRestore();
  }
});

it('offers the speech model on this computer without a recording', async () => {
  const had = app.caps.start;
  app.caps.start = true;
  const part = { id: 'faster-whisper', name: 'English speech model', weights: true, download: false, size: 486e6, licence: 'MIT' };
  const get = vi.spyOn(app.client, 'readiness').mockResolvedValue({ parts: [part] });
  const speech = vi.spyOn(app.client, 'speech').mockResolvedValueOnce({ name: part.name, state: 'missing', size: part.size }).mockResolvedValue({ state: 'ready' });
  const start = vi.spyOn(app.client, 'fetchSpeech').mockResolvedValue({ state: 'downloading' });
  try {
    render(Readiness, { id: 'local' });
    expect(await screen.findByText(/English speech model, 463 MB/)).toBeVisible();
    await fireEvent.click(screen.getByRole('button', { name: 'Install' }));
    expect(start).toHaveBeenCalledWith('talking-head');
    expect(await screen.findByText('The speech model is ready.')).toBeVisible();
  } finally {
    app.caps.start = had;
    get.mockRestore(); speech.mockRestore(); start.mockRestore();
  }
});
