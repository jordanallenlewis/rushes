import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { tick } from 'svelte';
import ManagedInstalls from '../../src/components/ManagedInstalls.svelte';
import { managed, type Install, type Parts } from '../../src/lib/managed.svelte';
import { notices } from '../../src/lib/notices.svelte';
import { updates } from '../../src/lib/updates.svelte';

vi.mock('../../src/lib/platform', async (original) => ({ ...await original<typeof import('../../src/lib/platform')>(), chrome: 'native' }));

const offer: Parts = { nvidia: 'offer', mb: 1500, ffmpeg: false, extras: false, job: null };
const job: Install = { part: 'nvidia', state: 'downloading', message: 'Downloading NVIDIA support.', done: 0, total: 0, log: ['Package one'] };
const button = (name: string) => screen.getByRole('button', { name });

afterEach(() => {
  cleanup();
  managed.parts = null;
  notices.list = [];
  vi.restoreAllMocks();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it('the running studio uses keyed actions and retains progress when Hardware is reopened', async () => {
  vi.useFakeTimers();
  const go = vi.spyOn(updates, 'go').mockImplementation(() => undefined);
  expect(managed.start()).toBeUndefined();
  vi.stubGlobal('__RUSHES_UPDATES__', 'test key');
  const stop = managed.start();
  const tell = (window as unknown as { __RUSHES_PARTS__: (parts: Parts) => void }).__RUSHES_PARTS__;
  tell(offer);
  const first = render(ManagedInstalls);
  expect(screen.getByRole('link', { name: /licence/ })).toHaveAttribute('href', 'https://docs.nvidia.com/cuda/eula/index.html');
  await fireEvent.click(button('Install'));
  await vi.advanceTimersByTimeAsync(500);
  expect(go).toHaveBeenCalledWith('/desktop/parts/nvidia?key=test%20key');
  tell({ ...offer, job });
  await tick();
  expect(screen.getByRole('progressbar')).not.toHaveAttribute('value');
  expect(screen.getByText('Package one')).not.toBeVisible();
  await fireEvent.click(button('Pause'));
  tell({ ...offer, job: { ...job, state: 'paused', message: 'Paused.' } });
  first.unmount();
  render(ManagedInstalls);
  await fireEvent.click(button('Resume'));
  tell({ ...offer, job });
  await tick();
  await fireEvent.click(button('Cancel'));
  await vi.advanceTimersByTimeAsync(1800);
  expect(go.mock.calls.map(([path]) => path.split('/').at(-1)?.split('?')[0])).toEqual(['hello', 'nvidia', 'pause', 'resume', 'cancel']);
  tell({ ...offer, job: { ...job, state: 'cancelled', message: 'Installation cancelled.' } });
  stop?.();
});

it('repeats a missed greeting and stops as soon as the desktop reports the job', async () => {
  vi.useFakeTimers();
  vi.stubGlobal('__RUSHES_UPDATES__', 'test key');
  const part = vi.spyOn(updates, 'part').mockImplementation(() => undefined);
  const stop = managed.start();
  await vi.advanceTimersByTimeAsync(3000);
  const tell = (window as unknown as { __RUSHES_PARTS__: (parts: Parts) => void }).__RUSHES_PARTS__;
  tell({ ...offer, ffmpeg: true, job: { ...job, part: 'ffmpeg' } });
  await vi.advanceTimersByTimeAsync(9000);
  expect(part.mock.calls).toEqual([['hello'], ['hello']]);
  stop?.();
});

it.each([
  [{ onLine: false }, 'hello-offline'],
  [{ onLine: true, connection: { saveData: true } }, 'hello-metered'],
  [{ onLine: true, connection: { metered: true } }, 'hello-metered'],
] as const)('reports connection limits to the desktop before installation (%j)', (network, greeting) => {
  vi.stubGlobal('__RUSHES_UPDATES__', 'test key');
  vi.stubGlobal('navigator', network);
  const part = vi.spyOn(updates, 'part').mockImplementation(() => undefined);
  const stop = managed.start();
  expect(part.mock.calls).toEqual([[greeting]]);
  stop?.();
});

it('explains the automatic FFmpeg transfer and keeps an install button after Cancel', async () => {
  const ask = vi.spyOn(managed, 'ask').mockImplementation(() => undefined);
  const download: Install = { ...job, part: 'ffmpeg', message: 'Downloading FFmpeg.', done: 12000000, total: 87000000, log: [] };
  managed.parts = { ...offer, ffmpeg: true, extras: true, job: download };
  render(ManagedInstalls);
  expect(screen.getByText(/needs FFmpeg to read and export video/)).toBeVisible();
  expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuetext', expect.stringContaining('12 of 87 MB'));
  expect(button('Pause')).toBeEnabled();
  expect(button('Install')).toBeDisabled();
  expect(button('Install extra tools')).toBeDisabled();
  managed.tell(managed.parts, false);
  expect(notices.find('managed')?.progress?.text).toContain('12 of 87 MB');
  await fireEvent.click(button('Cancel'));
  managed.parts = { ...managed.parts, job: { ...download, state: 'cancelled', message: 'The installation was cancelled.' } };
  await tick();
  expect(ask.mock.calls).toEqual([['cancel']]);
  await fireEvent.click(button('Install FFmpeg'));
  expect(ask.mock.calls).toEqual([['cancel'], ['ffmpeg']]);
});

it('offers a direct retry after a plain offline message in Hardware and the notice', async () => {
  const ask = vi.spyOn(managed, 'ask').mockImplementation(() => undefined);
  const message = 'Connect to the internet to download FFmpeg.';
  managed.parts = { ...offer, ffmpeg: true, job: { ...job, part: 'ffmpeg', state: 'failed', message, log: [] } };
  render(ManagedInstalls);
  expect(screen.getByRole('status').textContent?.trim()).toBe(message);
  expect(screen.queryByText('Details')).toBeNull();
  managed.tell(managed.parts, false);
  const notice = notices.find('managed');
  expect(notice?.text).toBe(message);
  expect(notice?.main?.label).toBe('Try again');
  expect(ask).not.toHaveBeenCalled();
  await fireEvent.click(button('Try again'));
  notice?.main?.run();
  expect(ask.mock.calls).toEqual([['ffmpeg'], ['ffmpeg']]);
});

it('shows checked byte counts, the idle wait, the error log, retry and a reversible result', async () => {
  const ask = vi.spyOn(managed, 'ask').mockImplementation(() => undefined);
  managed.parts = { ...offer, job: { ...job, part: 'ffmpeg', done: 3500, total: 7000 } };
  render(ManagedInstalls);
  expect(screen.getByRole('progressbar')).toHaveProperty('position', 0.5);
  managed.parts = { ...offer, job: { ...job, state: 'waiting', message: 'Waiting for an edit.' } };
  await tick();
  expect(screen.queryByText('Pause')).toBeNull();
  managed.parts = { ...offer, job: { ...job, state: 'failed', message: 'Editing can continue on the processor.' } };
  await tick();
  expect(screen.getByText('Package one')).toBeVisible();
  await fireEvent.click(button('Try again'));
  expect(ask).toHaveBeenCalledWith('nvidia');
  managed.parts = { ...offer, nvidia: 'installed', job: { ...job, state: 'done', message: 'NVIDIA support is ready.' } };
  await tick();
  expect(screen.getByText('Package one')).not.toBeVisible();
  await fireEvent.click(button('Use the processor'));
  expect(ask).toHaveBeenCalledWith('processor');
  managed.parts = { ...offer, nvidia: 'disabled' };
  await tick();
  await fireEvent.click(button('Use NVIDIA'));
  expect(ask).toHaveBeenLastCalledWith('nvidia');
});

it('offers optional tools with their licences and can stay on the processor', async () => {
  const ask = vi.spyOn(managed, 'ask').mockImplementation(() => undefined);
  managed.parts = { ...offer, ffmpeg: true, extras: true };
  render(ManagedInstalls);
  expect(screen.getByText(/Unlicense/)).toBeVisible();
  expect(screen.getByText(/GPL/)).toBeVisible();
  await fireEvent.click(button('Check size'));
  expect(ask).toHaveBeenCalledWith('ffmpeg-size');
  ask.mockClear();
  managed.parts = { ...offer, ffmpeg: true, ffmpeg_bytes: 87000000, extras: true };
  await tick();
  expect(screen.getByText(/GPL · 87 MB/)).toBeVisible();
  for (const name of ['Install FFmpeg', 'Install extra tools', 'Stay on the processor']) await fireEvent.click(button(name));
  expect(ask.mock.calls).toEqual([['ffmpeg'], ['extras'], ['processor']]);
  managed.tell({ ...offer, job }, false);
  expect(notices.find('managed')?.main?.label).toBe('View in Hardware');
  managed.tell({ ...offer, job: { ...job, state: 'done' } }, false);
  expect(notices.find('managed')?.tone).toBe('ok');
});

it('keeps the desktop updater informed when a metered connection changes', () => {
  vi.stubGlobal('__RUSHES_UPDATES__', 'test key');
  const connection = Object.assign(new EventTarget(), { metered: true });
  vi.stubGlobal('navigator', { onLine: true, connection });
  const part = vi.spyOn(updates, 'part').mockImplementation(() => undefined);
  const stop = managed.start();
  connection.metered = false;
  connection.dispatchEvent(new Event('change'));
  connection.dispatchEvent(new Event('change'));
  stop?.();
  connection.metered = true;
  connection.dispatchEvent(new Event('change'));
  expect(part.mock.calls).toEqual([['hello-metered'], ['hello']]);
});
