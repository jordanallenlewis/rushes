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
