import { describe, expect, it } from 'vitest';
import { hashFor, parseHash } from '../../src/lib/app.svelte';
import { clock, deviceRows, gb, jobTime, lastJobs, otherApps, workerUrl } from '../../src/lib/hardware';
import { modelsRunOn, sectionOf, sectionShown, SETTINGS_SECTIONS } from '../../src/lib/settings';
import type { DeviceLive, Hardware, HardwareChoice, HardwareLive, PairedWorker } from '../../src/lib/types';

const hw = (more: Partial<Hardware> = {}): Hardware => ({
  gpus: [
    { id: 'nvidia-0', name: 'Example GPU 16', memory_gb: 16, backend: 'cuda', usable: true, why: '' },
    { id: 'intel-0', name: 'Intel GPU', memory_gb: null, backend: null, usable: false, why: 'No model runtime for it.' },
  ],
  gpu: { available: true, chosen: true, missing: null },
  cpu: { cores: 16 },
  worker: { address: 'http://gpu-box.example:8477', name: 'Example GPU 24', memory_gb: 24, state: 'ok', why: '', chosen: true },
  reserve: 'run',
  reserved: { studio: false, run: null },
  programs: { known: true, big: [{ pid: 1, name: 'example-game', mib: 4300 }] },
  ...more,
});
const none = { doing: null, since: null, used_mib: null, total_mib: null, util: null, temp_c: null };
const dev = (id: string, more: Partial<DeviceLive> = {}): DeviceLive => ({ ...none, id, state: 'ready', ...more });
const live = (devices: DeviceLive[], jobs: HardwareLive['jobs'] = {}): HardwareLive => ({ at: 0, devices, jobs });
const on: HardwareChoice = { gpu: true, worker: true, reserve: 'run' };
const row = (rows: ReturnType<typeof deviceRows>, id: string) => rows.find((r) => r.id === id)!;

const paired = (more: Partial<PairedWorker> = {}): PairedWorker => ({
  id: 'abc123', address: 'https://gpu-box.local:8792', name: 'Example GPU 12', source: 'paired', version: '0.4.0', state: 'ok',
  why: '', update: null, devices: [{ backend: 'cuda', memory_gb: 12, on: true }], ...more,
});

describe('paired workers as rows', () => {
  it('puts each device of each paired worker after the worker of the hardware choice, with its own switch', () => {
    const two = [paired(), paired({ id: 'def456', name: '', address: 'https://gpu-box-2.local:8792', devices: [{ backend: 'cuda', memory_gb: 8, on: false }, { backend: 'rocm', memory_gb: null, on: true }] })];
    const rows = deviceRows(hw(), null, on, null, two);
    expect(rows.map((r) => r.id)).toEqual(['nvidia-0', 'worker', 'paired-abc123-cuda', 'paired-def456-cuda', 'paired-def456-rocm', 'cpu', 'intel-0']);
    expect(row(rows, 'paired-abc123-cuda')).toMatchObject({ name: 'Example GPU 12', kind: 'Worker · CUDA', toggles: 'device', on: true, worker: 'abc123', backend: 'cuda', size: '12 GB', state: { text: 'Ready', tone: 'ready' } });
    expect(row(rows, 'paired-def456-cuda')).toMatchObject({ name: 'gpu-box-2.local:8792', on: false, state: { text: 'Off', tone: 'muted' } });
    expect(row(rows, 'paired-def456-rocm').size).toBe('');
  });

  it('says when a paired worker does not answer or runs another version, whatever its switch, and leaves out the environment one', () => {
    const rows = deviceRows(hw(), null, on, null, [
      paired({ state: 'missing', devices: [] }),
      paired({ id: 'up', state: 'update', update: 'the worker', devices: [{ backend: 'cuda', memory_gb: 12, on: false }] }),
      paired({ id: 'env', source: 'environment' }),
    ]);
    expect(row(rows, 'paired-abc123')).toMatchObject({ toggles: null, state: { text: 'Offline', tone: 'danger' } });
    expect(row(rows, 'paired-up-cuda').state).toEqual({ text: 'Update the worker', tone: 'danger' });
    expect(rows.some((r) => r.id.startsWith('paired-env'))).toBe(false);
  });
});

describe('the devices as rows', () => {
  it('lists the GPU, the worker, the CPU and a GPU Rushes cannot use, each with its kind and its switch', () => {
    const rows = deviceRows(hw(), null, on);
    expect(rows.map((r) => [r.id, r.kind, r.toggles])).toEqual([['nvidia-0', 'Local GPU', 'gpu'], ['worker', 'Remote worker', 'worker'], ['cpu', 'CPU', null], ['intel-0', 'GPU', null]]);
    expect(row(rows, 'nvidia-0')).toMatchObject({ name: 'Example GPU 16', on: true, size: '16 GB', state: { text: 'Ready', tone: 'ready' }, memory: null, util: null, temp: null });
    expect(row(rows, 'cpu')).toMatchObject({ size: '16 cores', state: { text: 'Always used' } });
    expect(row(rows, 'intel-0').state.text).toBe('Not used for models');
  });

  it('turns a live sample into meters: memory used of the total, load and temperature', () => {
    const rows = deviceRows(hw(), live([dev('nvidia-0', { used_mib: 5017, total_mib: 16384, util: 30.4, temp_c: 52.2 }), dev('cpu', { util: 7 })]), on);
    expect(row(rows, 'nvidia-0')).toMatchObject({ memory: { text: '4.9 / 16 GB' }, util: { text: '30 %', pct: 30.4 }, temp: '52 °C' });
    expect(row(rows, 'nvidia-0').memory!.pct).toBeCloseTo(30.6, 1);
    expect(row(rows, 'cpu')).toMatchObject({ memory: null, util: { text: '7 %' }, temp: null });
    expect(row(rows, 'worker')).toMatchObject({ memory: null, util: null }); // no sample for it
  });

  it('says what a busy device is doing, and "Off" when its switch is off', () => {
    const sample = live([dev('nvidia-0', { state: 'busy', doing: 'Matting' }), dev('worker', { state: 'busy' })]);
    expect(row(deviceRows(hw(), sample, on), 'nvidia-0').state).toEqual({ text: 'Busy · Matting', tone: 'busy' });
    expect(row(deviceRows(hw(), sample, on), 'worker').state).toEqual({ text: 'Busy', tone: 'busy' });
    const off = deviceRows(hw(), sample, { gpu: false, worker: false, reserve: 'run' });
    expect(row(off, 'nvidia-0')).toMatchObject({ on: false, state: { text: 'Off', tone: 'muted' } });
    expect(row(off, 'worker').state.text).toBe('Off');
  });

  it('shows an offline worker with the time since, from the server or from when this page saw it', () => {
    const since = new Date(2026, 0, 5, 10, 42).getTime() / 1000;
    const told = deviceRows(hw(), live([dev('worker', { state: 'offline', since, used_mib: 100, total_mib: 200 })]), on);
    expect(row(told, 'worker')).toMatchObject({ state: { text: 'Offline since 10:42', tone: 'danger' }, memory: null });
    const missing = hw({ worker: { ...hw().worker!, state: 'missing', why: 'no answer in 2 s' } });
    expect(row(deviceRows(missing, null, on, since), 'worker').state.text).toBe('Offline since 10:42');
    expect(row(deviceRows(missing, null, on), 'worker').state).toEqual({ text: 'Offline', tone: 'danger' });
    // off or not: a worker that does not answer is said to be offline
    expect(row(deviceRows(missing, null, { ...on, worker: false }), 'worker').state.tone).toBe('danger');
  });

  it('names the other programs on the GPU in one short line', () => {
    expect(otherApps(hw())).toBe('example-game uses 4.2 GB');
    expect(otherApps(hw({ programs: { known: true, big: [{ pid: 1, name: 'a', mib: 2048 }, { pid: 2, name: 'b', mib: 3072 }] } }))).toBe('2 other apps use 5.0 GB');
    expect(otherApps(hw({ programs: { known: false, big: [] } }))).toBeNull();
    expect(row(deviceRows(hw(), null, on), 'nvidia-0').warning).toBe('example-game uses 4.2 GB');
    expect(row(deviceRows(hw(), null, on), 'worker').warning).toBeNull();
  });

  it('keeps a GPU that was chosen and is not found now, as a row that can be turned off', () => {
    const gone = hw({ gpus: [], gpu: { available: false, chosen: true, missing: 'The GPU chosen earlier is not found.' } });
    expect(deviceRows(gone, null, on)[0]).toMatchObject({ id: 'gpu', toggles: 'gpu', state: { text: 'Not found', tone: 'danger' }, warning: null });
    const noGpu = hw({ gpus: [], gpu: { available: false, chosen: false, missing: null }, worker: null });
    expect(deviceRows(noGpu, null, on).map((r) => r.id)).toEqual(['cpu']);
  });
});

describe('small texts', () => {
  it('formats sizes, times of day and durations', () => {
    expect(gb(4300)).toBe('4.2');
    expect(clock(new Date(2026, 0, 5, 9, 5).getTime() / 1000)).toBe('09:05');
    expect([41, 96, 3840].map(jobTime)).toEqual(['41 s', '1 min 36 s', '1 h 04 min']);
  });

  it('lists the last ten jobs of a device, the newest first', () => {
    const jobs = Array.from({ length: 12 }, (_, i) => ({ what: `job ${i}`, project: 'p', seconds: 1, ended: i }));
    const got = lastJobs(live([], { 'nvidia-0': jobs }), 'nvidia-0');
    expect(got).toHaveLength(10);
    expect(got[0].what).toBe('job 11');
    expect(lastJobs(null, 'nvidia-0')).toEqual([]);
    expect(lastJobs(live([]), 'worker')).toEqual([]);
  });

  it('reads an address with or without http://, and refuses what cannot be one', () => {
    expect(workerUrl(' gpu-box.example:8477 ')).toBe('http://gpu-box.example:8477');
    expect(workerUrl('https://gpu-box.example/')).toBe('https://gpu-box.example');
    expect(workerUrl('')).toBe('');
    expect(workerUrl('ftp://gpu-box.example')).toBe('');
    expect(workerUrl('not an address')).toBe('');
  });
});

describe('the parts of the settings', () => {
  it('opens the part the address names, and General for one that is not listed', () => {
    const all = { ai_services: true, setup: true };
    expect(SETTINGS_SECTIONS.map((x) => x.label)).toEqual(['General', 'Appearance', 'AI services', 'Models', 'Shortcuts', 'Advanced']);
    expect(sectionOf('shortcuts', all)).toBe('shortcuts');
    expect(sectionOf(undefined, all)).toBe('general');
    expect(sectionOf('nothing', all)).toBe('general');
    expect(sectionOf('ai', { ai_services: false, setup: true })).toBe('general');
    expect(sectionShown('models', { ai_services: true, setup: false })).toBe(false);
    expect(sectionShown('appearance', {})).toBe(true);
  });

  it('has an address per part, and one for the Hardware screen', () => {
    expect(parseHash('#/settings/appearance')).toMatchObject({ view: 'settings', section: 'appearance' });
    expect(parseHash('#/settings').section).toBeUndefined();
    expect(parseHash('#/ai')).toMatchObject({ view: 'settings', section: 'ai' });
    expect(hashFor({ view: 'settings', section: 'shortcuts' })).toBe('#/settings/shortcuts');
    expect(hashFor({ view: 'settings' })).toBe('#/settings');
    expect(parseHash('#/hardware')).toMatchObject({ view: 'hardware', take: null });
    expect(hashFor({ view: 'hardware' })).toBe('#/hardware');
  });

  it('says where the models run from the hardware choice', () => {
    expect(modelsRunOn(hw())).toBe('Example GPU 16 and Example GPU 24 (worker)');
    expect(modelsRunOn(hw({ gpu: { available: true, chosen: false, missing: null }, worker: null }))).toBe('CPU');
    expect(modelsRunOn(hw({ gpu: { available: false, chosen: true, missing: 'gone' } }))).toBe('Example GPU 24 (worker)');
  });
});
