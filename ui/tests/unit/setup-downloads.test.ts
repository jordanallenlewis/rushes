import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { app } from '../../src/lib/app.svelte';
import { managed } from '../../src/lib/managed.svelte';
import { keyOf, type Advice, type ModelOption, type ModelRow, type ModelWork } from '../../src/lib/localModels';
import { combined, downloads, SetupDownloads } from '../../src/lib/setupDownloads.svelte';
import Downloads from '../../src/components/setup/Downloads.svelte';

const local = { computer: 'local', where: 'Here', name: 'Small', model: 'small', revision: 'a', extra: 486e6, size: 486e6, disk: 486e6, licence: 'MIT' } as ModelOption;
const peer = { ...local, computer: 'other', where: 'Paired computer' };
const row = { job: 'speech', title: 'Turn speech into text', enabled: true, current: peer, options: [peer, local], origin: 'automatic' } as ModelRow;
const advice: Advice = { rows: [row], languages: [], tools: [], devices: [
  { id: 'local', name: 'Here', disk: 1e9, online: true }, { id: 'other', name: 'There', disk: 500e6, online: true },
] };
const task: ModelWork = { ...local, job: 'speech', id: 'unique', state: 'downloading', done: 100e6, active: true, download: 'one', intent: 'install', message: '' };

beforeEach(() => { app.caps.local_models = true; });
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  managed.parts = null;
  downloads.progress = { work: [] };
  downloads.advice = undefined;
  downloads.defer();
  app.caps.local_models = false;
});

it('one click includes only displayed local jobs, while a guided choice can ask its helper', () => {
  const queue = new SetupDownloads();
  queue.accept(advice);
  expect(queue.approval()).toEqual([{ job: 'speech', model: 'small', computer: 'local', revision: 'a', extra: 486e6, use: false }]);
  queue.picks = { speech: keyOf(peer) };
  expect(queue.approval()).toEqual([]);
  expect(queue.approval(true)[0].computer).toBe('other');
  queue.picks = { speech: keyOf({ ...peer, revision: 'unavailable' }) };
  expect(queue.approval(true)).toEqual([]);
  expect(queue.rows.blocked[0].why).toContain('changed');
  queue.skipped = ['speech'];
  expect(queue.approval(true)).toEqual([]);
  queue.picks = {};
  queue.skipped = [];
  queue.accept({ ...advice, rows: [{ ...row, origin: 'manual' }] });
  expect(queue.approval()).toEqual([]);
  expect(queue.rows.blocked).toHaveLength(1);
});

it('estimates unique remainders by device and includes a running desktop FFmpeg exactly once', () => {
  const queue = new SetupDownloads();
  managed.parts = { nvidia: 'unavailable', mb: 0, ffmpeg: true, extras: false, job: {
    part: 'ffmpeg', state: 'downloading', done: 1e6, total: 21e6, message: '', log: [],
  } };
  queue.accept({ ...advice, rows: [row, { ...row, job: 'duplicate' }] });
  expect(queue.size).toBe('506 MB');
  queue.picks = { duplicate: keyOf(peer) };
  expect(queue.size).toBe('992 MB');
  expect(queue.estimate).toBe('About 1 min');
  queue.progress = { work: [task, { ...task, id: 'another', job: 'duplicate' }] };
  expect(queue.bar).toMatchObject({ done: 101e6, total: 507e6 });
  const first = queue.bar.items[0];
  expect(combined([first, first, { ...first, id: 'unknown', size: 0 }])).toMatchObject({ total: 486e6, unknown: true });
});

it('does not send an installation request while offline or metered', async () => {
  const api = vi.spyOn(app.client, 'localModels');
  const queue = new SetupDownloads();
  queue.accept(advice);
  vi.stubGlobal('navigator', { onLine: false });
  await queue.start();
  expect(queue.problem).toContain('offline');
  vi.stubGlobal('navigator', { onLine: true, connection: { saveData: true } });
  await queue.start();
  expect(queue.problem).toContain('metered');
  expect(api).not.toHaveBeenCalled();
});

it('still tests local files offline and keeps pending work for an explicit retry', async () => {
  const queue = new SetupDownloads();
  const api = vi.spyOn(app.client, 'localModels').mockResolvedValue(advice);
  queue.accept(advice);
  const speech = queue.approval()[0];
  const installed = { ...speech, job: 'face', extra: 0 };
  vi.stubGlobal('navigator', { onLine: false });
  await queue.start([speech, installed]);
  expect(api).toHaveBeenCalledWith('talking-head', { intent: 'setup', picks: [installed] });
  expect(queue.problem).toContain('offline');
  queue.progress = { work: [{ ...task, ...installed, setup: true, state: 'passed', active: false }] };
  vi.stubGlobal('navigator', { onLine: true });
  await queue.retry();
  expect(api).toHaveBeenLastCalledWith('talking-head', { intent: 'setup', picks: [speech] });
});

it('explains missing runtimes once with an installation command and a way to recheck', async () => {
  const blocked = { ...row, current: null, options: [], reason: 'Check your tools.' };
  downloads.accept({ ...advice, rows: [blocked, { ...blocked, job: 'align' }], packages: {
    jobs: ['speech', 'align'], command: 'uv sync --inexact --extra serve --extra asr --extra align', location: 'your checkout',
  } });
  const api = vi.spyOn(app.client, 'localModels').mockResolvedValue(advice);
  render(Downloads, { speech: true });
  expect(screen.getByText(/uv sync/)).toBeVisible();
  expect(screen.queryByText('Check your tools.')).toBeNull();
  expect(screen.queryByText('No download needed')).toBeNull();
  await fireEvent.click(screen.getByRole('button', { name: 'Check again' }));
  expect(api).toHaveBeenCalledTimes(1);
  expect(await screen.findByText('486 MB to download')).toBeVisible();
});

it('rejoins the server batch after a reload and retries only unfinished jobs', async () => {
  const queue = new SetupDownloads();
  const done = { ...task, active: false, state: 'passed', setup: true };
  const stopped = { ...done, job: 'align', model: 'timing', revision: 'b', state: 'failed' };
  queue.accept({ ...advice, work: [done, stopped] });
  expect(queue.failures).toHaveLength(1);
  expect(queue.requested).toHaveLength(2);
  const api = vi.spyOn(app.client, 'localModels').mockResolvedValue(advice);
  await queue.retry();
  expect(api).toHaveBeenCalledWith('talking-head', { intent: 'setup', picks: [
    { job: 'align', model: 'timing', computer: 'local', revision: 'b', extra: 486e6, use: false },
  ] });
  expect(queue.requested).toHaveLength(2);
  queue.defer();
  queue.accept({ ...advice, work: [done, stopped] });
  expect(queue.requested).toHaveLength(0);
});

it('keeps selected job references and skips across a restart without storing authority to download', async () => {
  const previous = new SetupDownloads();
  previous.accept(advice);
  previous.picks = { speech: keyOf(peer) };
  previous.skipped = ['face'];
  const refs = previous.references(previous.approval(true));
  expect(refs).toEqual({ jobs: [{ job: 'speech', computer: 'other', model: 'small', revision: 'a', picked: true }], skipped: ['face'] });
  const fresh = new SetupDownloads();
  const api = vi.spyOn(app.client, 'localModels').mockResolvedValue(advice);
  fresh.restore({ ...refs, done: false, choices: { speech: { state: 'saved', revision: 1, source: 'person' } } });
  expect(fresh.picks).toEqual(previous.picks);
  expect(fresh.skipped).toEqual(['face']);
  expect(fresh.requested).toEqual([{ job: 'speech', computer: 'other', model: 'small', revision: 'a' }]);
  expect(api).not.toHaveBeenCalled();
  await fresh.retry();
  expect(api).toHaveBeenCalledExactlyOnceWith('talking-head', undefined);
  expect(fresh.approval()).toEqual([]);
  fresh.restore({ ...refs, done: false, choices: { speech: { state: 'deferred', revision: 2, source: 'person' } } });
  expect(fresh.requested).toEqual([]);
  expect(fresh.picks).toEqual({});
});

it('on reopening joins a partially resumed batch, pauses once per computer and keeps testing distinct', async () => {
  const progress = vi.spyOn(app.client, 'get').mockResolvedValue({ work: [
    { ...task, extra: 400e6 }, { ...task, job: 'align', revision: 'b', model: 'timing', done: 0 },
  ] });
  const act = vi.spyOn(app.client, 'localModels').mockResolvedValue(advice);
  render(Downloads);
  const bar = await screen.findByRole('progressbar', { name: 'All downloads' });
  expect(bar).toHaveAttribute('value', '14000000');
  expect(bar).toHaveAttribute('max', '886000000');
  progress.mockResolvedValue({ work: [{ ...task, state: 'paused', manual: true }] });
  await fireEvent.click(screen.getByRole('button', { name: 'Pause' }));
  await waitFor(() => expect(act).toHaveBeenCalledExactlyOnceWith('talking-head', { control: 'pause', id: 'unique' }));
  progress.mockResolvedValue({ work: [{ ...task, state: 'testing', done: task.size }] });
  await fireEvent.click(await screen.findByRole('button', { name: 'Resume' }));
  expect(await screen.findByText('Checking')).toBeVisible();
  expect(downloads.active).toBe(true);
});
